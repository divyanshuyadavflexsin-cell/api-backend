import re

import pytest
from django.core import mail
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User, UserToken
from apps.authn.models import AccessToken
from apps.authn.tokens import issue_token
from apps.locations.models import Country

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh(db):
    cache.clear()
    Country.objects.get_or_create(id=1, defaults={"name": "India"})


@pytest.fixture
def person():
    u = User.objects.create(email="Ann@Example.com", user_type="admin", status=1, first_name="Ann", country_id=1)
    u.set_password("OldPassword1")
    u.save()
    return u


def post(path, body, **kw):
    return APIClient().post(f"/api/v1/{path}", body, format="json", **kw)


def asked_code(person) -> str:
    cache.delete(f"code-requested:{person.pk}")  # the one-code-a-minute rule is tested on its own
    assert post("forget_password", {"email": person.email}).json()["status"] is True
    return re.search(r"code is (\d{6})", mail.outbox[-1].body).group(1)


def verified(person) -> str:
    body = post("verify_otp", {"email": person.email, "otp": asked_code(person)}).json()
    assert body["status"] is True and body["user_id"] == person.pk
    return body["reset_token"]


def test_the_whole_flow_changes_the_password_and_signs_everyone_out(person):
    session = issue_token(person)[0]
    token = verified(person)
    done = post(
        "reset_password",
        {"user_id": person.pk, "reset_token": token, "password": "NewPassword1", "confirm_password": "NewPassword1"},
    )
    assert done.json() == {"status": True, "message": "Password changed successfully, Please Login.", "code": 200}
    person.refresh_from_db()
    assert person.check_password("NewPassword1") and not person.check_password("OldPassword1")
    assert not AccessToken.objects.filter(user=person, revoked_at__isnull=True).exists()  # old sessions are dead
    assert APIClient(HTTP_AUTHORIZATION=f"Bearer {session}").get("/api/v1/roles").status_code == 401
    assert not UserToken.objects.filter(user=person).exists()
    assert post("login", {"email": person.email, "password": "NewPassword1"}).json()["status"] is True
    assert mail.outbox[-1].subject == "Your password has been changed!"


def test_a_password_cannot_be_reset_without_the_verified_code(person):
    """Laravel only asked for a user id, so anyone could set the admin's password."""
    body = {"user_id": person.pk, "password": "Hacked12345", "confirm_password": "Hacked12345"}
    assert post("reset_password", body).json()["message"] == "The reset token field is required."
    assert post("reset_password", {**body, "reset_token": "guess"}).json()["message"] == "Something does not match."
    asked_code(person)  # a code was asked for but never verified
    assert post("reset_password", {**body, "reset_token": "guess"}).json()["message"] == "Something does not match."
    person.refresh_from_db()
    assert person.check_password("OldPassword1")


def test_the_reset_token_works_once_and_only_for_its_user(person):
    other = User.objects.create(email="b@example.com", user_type="admin", status=1, country_id=1)
    token = verified(person)
    body = {"reset_token": token, "password": "NewPassword1", "confirm_password": "NewPassword1"}
    assert post("reset_password", {**body, "user_id": other.pk}).json()["message"] == "Something does not match."
    assert post("reset_password", {**body, "user_id": person.pk}).json()["status"] is True
    again = post(
        "reset_password", {**body, "user_id": person.pk, "password": "Third12345", "confirm_password": "Third12345"}
    )
    assert again.json()["message"] == "Something does not match."


def test_five_wrong_codes_burn_the_code(person):
    code = asked_code(person)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(4):
        assert post("verify_otp", {"email": person.email, "otp": wrong}).json()["message"] == "Your otp does not match."
    assert (
        post("verify_otp", {"email": person.email, "otp": wrong}).json()["message"]
        == "Too many wrong codes. Please ask for a new code."
    )
    assert (
        post("verify_otp", {"email": person.email, "otp": code}).json()["message"] == "Your otp does not match."
    )  # even the right one is dead (and the words are the same as for an unknown address)


def test_a_code_expires_and_a_new_one_replaces_the_old(person):
    first = asked_code(person)
    second = asked_code(person)
    if first != second:
        assert post("verify_otp", {"email": person.email, "otp": first}).json()["message"] == "Your otp does not match."
    UserToken.objects.filter(user=person).update(valid_to="2000-01-01T00:00:00Z")
    assert post("verify_otp", {"email": person.email, "otp": second}).json()["message"] == "Your OTP has expired."


def test_only_a_hash_is_stored(person):
    code = asked_code(person)
    assert UserToken.objects.get(user=person).token != code and len(UserToken.objects.get(user=person).token) == 64


def test_forget_password_messages_and_language(person):
    assert post("forget_password", {}).json()["message"] == "The email field is required."
    assert post("forget_password", {"email": "nope"}).json()["message"] == "The email must be a valid email address."
    assert (
        post("forget_password", {"email": "nobody@example.com"}).json()["message"]
        == "This email is not registered with us."
    )
    post("forget_password", {"email": "ann@example.com", "language_code": "es"})  # the email is found in any case
    assert mail.outbox[-1].subject == "¡Vamos a restablecer tu contraseña!" and mail.outbox[-1].to == [person.email]


def test_new_password_rules(person):
    token = verified(person)
    base = {"user_id": person.pk, "reset_token": token}
    assert (
        post("reset_password", {**base, "password": "short", "confirm_password": "short"}).json()["message"]
        == "The password must be at least 8 characters."
    )
    assert (
        post("reset_password", {**base, "password": "LongEnough1", "confirm_password": "Different12"}).json()["message"]
        == "The confirm password and password must match."
    )
    assert (
        post("reset_password", {**base, "password": "", "confirm_password": ""}).json()["message"]
        == "The password field is required."
    )
    person.refresh_from_db()
    assert person.check_password("OldPassword1")


def test_asking_for_codes_is_rate_limited(person):
    codes = [post("forget_password", {"email": person.email}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes


def test_change_password_keeps_this_session_and_ends_the_others(person):
    mine, other = issue_token(person)[0], issue_token(person)[0]
    client = APIClient(HTTP_AUTHORIZATION=f"Bearer {mine}")
    body = {"current_password": "OldPassword1", "password": "NewPassword1", "password_confirmation": "NewPassword1"}
    assert (
        client.post("/api/v1/change_password", {**body, "current_password": "wrong"}, format="json").json()["message"]
        == "Your current password does not match."
    )
    assert (
        client.post("/api/v1/change_password", {**body, "password_confirmation": "x"}, format="json").json()["message"]
        == "The password confirmation and password must match."
    )
    assert client.post("/api/v1/change_password", body, format="json").json()["status"] is True
    assert client.get("/api/v1/roles").status_code == 200  # still signed in here
    assert APIClient(HTTP_AUTHORIZATION=f"Bearer {other}").get("/api/v1/roles").status_code == 401
    person.refresh_from_db()
    assert person.check_password("NewPassword1")
    assert APIClient().post("/api/v1/change_password", body, format="json").status_code == 401
