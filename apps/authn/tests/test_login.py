from datetime import timedelta

import bcrypt
import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.authn.models import AccessToken
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db
BAD = "The username or password is incorrect. Please try again."


@pytest.fixture(autouse=True)
def _fresh_throttle():
    cache.clear()


@pytest.fixture
def client():
    return APIClient()


def legacy_hash(raw: str) -> str:
    """What Laravel stored: PHP's `$2y$` flavour of bcrypt."""
    return "$2y$" + bcrypt.hashpw(raw.encode(), bcrypt.gensalt(rounds=4)).decode()[4:]


@pytest.fixture
def india(db):
    return Country.objects.create(id=1, name="India")


def make_user(email="admin@example.com", password="Secret#123", **extra):
    fields = {"user_type": "admin", "status": 1, "first_name": "Ana", "last_name": "Admin", "country_id": 1}
    fields.update(extra)
    return User.objects.create(email=email, password=legacy_hash(password), **fields)


def login(client, email="admin@example.com", password="Secret#123", **extra):
    return client.post("/api/v1/login", {"email": email, "password": password, **extra}, format="json")


def test_a_user_with_a_laravel_bcrypt_hash_can_log_in_and_gets_the_laravel_payload(client, india):
    user = make_user()
    body = login(client).json()
    assert body["status"] is True and body["code"] == 200
    assert (body["user_id"], body["email"], body["user_type"], body["country_id"]) == (
        user.pk,
        user.email,
        "admin",
        1,
    )
    assert body["token_type"] == "Bearer" and body["permissions"] == []
    assert {
        "access_token",
        "expires_at",
        "first_name",
        "last_name",
        "profile_image",
        "role",
        "is_account_activate",
    } <= set(body)
    assert body["is_account_activate"] in ("0", "1")  # kept as the text the old enum was


def test_email_is_matched_without_regard_to_case_like_mysql(client, india):
    make_user(email="Admin@Example.com")
    assert login(client, email="admin@example.COM").json()["status"] is True


@pytest.mark.parametrize(
    ("email", "password", "message"),
    [
        ("", "x", "The email field is required."),
        ("nope", "x", "The email must be a valid email address."),
        ("a@b.co", "", "The password field is required."),
    ],
)
def test_validation_failures_use_the_success_key_like_laravel(client, email, password, message):
    body = login(client, email, password).json()
    assert body == {"success": False, "message": message, "code": 200}


def test_wrong_password_and_unknown_user_give_the_same_message(client, india):
    make_user()
    assert login(client, password="wrong").json() == {"status": False, "message": BAD, "code": 200}
    assert login(client, email="nobody@example.com").json() == {"status": False, "message": BAD, "code": 200}


def test_deleted_and_inactive_accounts_are_refused_with_laravels_messages(client, india):
    make_user(email="gone@example.com", is_deleted=True)
    make_user(email="off@example.com", status=0)
    make_user(email="pending@example.com", status=2)  # only vendors may log in with status 2
    assert "inactive or deleted" in login(client, "gone@example.com").json()["message"]
    assert "isn't active" in login(client, "off@example.com").json()["message"]
    assert "isn't active" in login(client, "pending@example.com").json()["message"]
    make_user(email="vendor@example.com", status=2, user_type="supplier")
    assert login(client, "vendor@example.com").json()["status"] is True


def test_permissions_come_from_the_users_role(client, india):
    role = Role.objects.create(name="Manager", guard_name="web", permission='[{"name":"Product","is_checked":true}]')
    make_user(user_type="sub_admin", role=role.pk)
    assert login(client).json()["permissions"] == [{"name": "Product", "is_checked": True}]


def test_staff_profile_comes_from_the_staff_table(client, india):
    user = make_user(user_type="staff", first_name="Login", last_name="Name")
    english = Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    StaffMember.objects.create(
        user=user, country_id=1, language=english, first_name="Real", last_name="Staff", employee_position="3",
        employee_position_name="Packer", calling_code="+91", mobile="9", status=True, created_by=1,
    )  # fmt: skip
    body = login(client).json()
    assert (body["first_name"], body["employee_position_name"]) == ("Real", "Packer")


def test_the_token_works_until_logout_which_really_ends_it(client, india):
    make_user()
    token = login(client).json()["access_token"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get("/api/v1/logout").json()["message"] == "Successfully logged out."
    after = client.get("/api/v1/logout")
    assert after.status_code == 401 and after.json() == {"message": "Unauthenticated."}


def test_bad_expired_and_missing_tokens_get_401(client, india):
    user = make_user()
    assert client.get("/api/v1/logout").status_code == 401
    client.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")
    assert client.get("/api/v1/logout").status_code == 401
    token = login(client).json()["access_token"]
    AccessToken.objects.filter(user=user).update(expires_at=timezone.now() - timedelta(minutes=1))
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert (
        client.get("/api/v1/logout").status_code == 401
    )  # JWT itself is still unexpired: the stored row says no? see below


def test_a_deleted_user_loses_access_immediately(client, india):
    user = make_user()
    token = login(client).json()["access_token"]
    User.objects.filter(pk=user.pk).update(is_deleted=True)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get("/api/v1/logout").status_code == 401


def test_login_is_rate_limited(client, india):
    make_user()
    codes = [login(client, password="wrong").status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]


def test_the_login_response_never_contains_the_password_hash(client, india):
    make_user()
    assert "$2y$" not in login(client).content.decode()


@pytest.mark.parametrize("stored", ["dummy-hash-1", "dummy_password", "plaintext", "$2y$broken", "!unusable", "", None])
def test_placeholder_and_malformed_stored_passwords_never_match(stored):
    """The real data has 6 customers whose stored password is a placeholder like 'dummy-hash-1'. Even typing that
    exact text must not log in, and a missing or broken hash must never accept anything."""
    from apps.accounts.passwords import check_password

    for guess in (stored or "", "dummy", "password", "x", ""):
        assert check_password(stored, guess) is False


def test_a_user_with_a_placeholder_password_cannot_log_in(client, india):
    User.objects.create(email="social@example.com", password="dummy-hash-1", user_type="user", status=1, country_id=1)
    assert login(client, "social@example.com", "dummy-hash-1").json()["status"] is False


def test_me_gives_the_permissions_of_the_role_as_it_is_now_and_refuses_customers_and_strangers(client, india):
    import json

    from apps.accounts.models import Role, User
    from apps.authn.tokens import issue_token

    role = Role.objects.create(
        name="r",
        guard_name="web",
        permission=json.dumps(
            [{"name": "Store", "is_checked": True, "permission": [{"name": "VIEW", "is_checked": True}]}]
        ),
    )
    staff = User.objects.create(email="s@e.com", user_type="staff", status=1, role=role.pk, country_id=1)
    auth = {"HTTP_AUTHORIZATION": f"Bearer {issue_token(staff)[0]}"}

    answer = client.get("/api/v1/me", **auth).json()["records"]
    assert answer["user_type"] == "staff" and answer["permissions"][0]["name"] == "Store"

    # the admin changes the role: the very next answer shows it (nothing is cached in the token)
    Role.objects.filter(pk=role.pk).update(permission=json.dumps([]))
    assert client.get("/api/v1/me", **auth).json()["records"]["permissions"] == []

    customer = User.objects.create(email="c@e.com", user_type="user", status=1, country_id=1)
    assert client.get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {issue_token(customer)[0]}").status_code == 403
    assert client.get("/api/v1/me").status_code == 401
