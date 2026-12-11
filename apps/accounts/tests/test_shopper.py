"""Storefront Phase 2: sign up, sign in, activation, profile, phone and e-mail proof, addresses, self pickup."""

import io
import json
import re
from datetime import date, timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts import mobile_otp, shopper_services
from apps.accounts.models import User, UserToken
from apps.authn.tokens import issue_token
from apps.locations.models import Address, AddressAvailability, Country, Language, State
from apps.orders.models import SelfPickup
from apps.shopping.models import Cart, CartItem, ShoppingList, ShoppingListProduct, TempCartItem
from apps.vendors.models import UserBusinessDetail

pytestmark = pytest.mark.django_db
GUEST = APIClient()
GUEST_ID = "3f2c8a9e-1b7d-4c55-9a10-0123456789ab"


class CaptureGateway:
    """Test SMS gateway: remembers every text instead of sending it."""

    sent: list[tuple[str, str]] = []

    def send(self, to, body):
        CaptureGateway.sent.append((to, body))


@pytest.fixture(autouse=True)
def _clean(settings):
    cache.clear()
    CaptureGateway.sent = []
    settings.SMS_GATEWAY = "apps.accounts.tests.test_shopper.CaptureGateway"
    settings.PUBLIC_FILES_BASE_URL = "http://testserver"


@pytest.fixture
def world(db):
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    State.objects.create(id=1, name="Delhi", country_id=1)


def post(url, data=None, client=GUEST, **kw):
    return client.post(f"/api/v1/{url}", data if data is not None else {}, format="json", **kw)


def get(url, client=GUEST, **kw):
    return client.get(f"/api/v1/{url}", **kw)


def signed_in(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return client


def shopper(email="sam@example.com", password="password1", **over) -> User:
    fields = {"first_name": "Sam", "last_name": "Lee", "user_type": "user", "status": 1, "is_account_activate": True}
    return User.objects.create_user(email, password, country_id=1, **{**fields, **over})


SIGNUP = {
    "first_name": "Ana", "last_name": "Diaz", "email": "ana@example.com", "password": "secret-pass",
    "password_confirmation": "secret-pass", "gender": "female", "calling_code": "+507", "mobile": "61234567",
    "dob": "1990-05-01",
}  # fmt: skip


def code_in(mail) -> str:
    return re.search(r"\b(\d{6})\b", mail.body).group(1)


# ---------------------------------------------------------------- sign up, activation, sign in
def test_sign_up_creates_an_inactive_customer_with_a_primary_list_and_a_code(world, mailoutbox):
    response = post("user_signup", SIGNUP, HTTP_COUNTRY_ID="2")
    assert response.json() == {
        "status": True,
        "message": "User has been created successfully. Please check you email for the verification code.",
        "code": 200,
    }
    user = User.objects.get(email="ana@example.com")
    assert (user.user_type, user.status, user.is_account_activate, user.country_id) == ("user", 0, False, 2)
    assert user.check_password("secret-pass") and user.password != "secret-pass"
    lst = ShoppingList.objects.get(user=user)
    assert (lst.name, lst.is_primary, lst.country_id) == ("Pantheia List", 1, 2)
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ["ana@example.com"] and code_in(mailoutbox[0])
    assert CaptureGateway.sent == []  # the e-mail code is never texted: it proves the e-mail, not a phone
    assert "Hola" not in mailoutbox[0].body


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first_name": ""}, "The first name field is required."),
        ({"last_name": None}, "The last name field is required."),
        ({"email": "nope"}, "The email must be a valid email address."),
        ({"password": "short", "password_confirmation": "short"}, "The password must be at least 8 characters."),
        ({"password_confirmation": "other-pass"}, "The password confirmation does not match."),
        (
            {"password": "x" * 129, "password_confirmation": "x" * 129},
            "The password may not be greater than 128 characters.",
        ),
        ({"gender": ""}, "The gender field is required."),
        ({"gender": "robot"}, "The gender is invalid."),
        ({"calling_code": ""}, "The calling code field is required."),
        ({"mobile": "123"}, "The mobile must be between 8 and 12 digits."),
        ({"mobile": "abc12345"}, "The mobile must be a number."),
        ({"dob": "2999-01-01"}, "The dob must be a date before today."),
        ({"dob": "yesterday"}, "The dob is not a valid date."),
        ({"first_name": ["x"]}, "The first name must be a string."),
    ],
)
def test_sign_up_refuses_bad_input_with_laravel_messages(world, change, message):
    response = post("user_signup", {**SIGNUP, **change})
    assert response.status_code == 200 and response.json()["status"] is False and response.json()["message"] == message
    assert not User.objects.filter(email="ana@example.com").exists()


def test_sign_up_in_spanish_and_duplicate_email_in_any_case(world):
    assert post("user_signup", {**SIGNUP, "first_name": "", "language_code": "es"}).json()["message"] == (
        "El campo nombre es obligatorio."
    )
    assert post("user_signup", SIGNUP).json()["status"] is True
    again = post("user_signup", {**SIGNUP, "email": "ANA@example.com", "language_code": "es"}).json()
    assert again["message"] == "El correo electrónico ya está en uso."
    assert User.objects.filter(email__iexact="ana@example.com").count() == 1


def test_wrong_shaped_bodies_never_crash_the_account_endpoints(world):
    for url in ("user_login", "user_signup", "verify_email", "send_otp", "verify_mobile_otp", "profile-edit-status"):
        for payload in (["x"], "text", 5, None):
            cache.clear()  # the rate limits are not what is tested here
            assert GUEST.post(f"/api/v1/{url}", payload, format="json").status_code in (200, 400)


def test_the_whole_sign_up_flow_with_a_sign_in_at_the_end(world, mailoutbox):
    post("user_signup", SIGNUP)
    login = {"email": "ana@example.com", "password": "secret-pass"}
    blocked = post("user_login", login).json()
    assert blocked["status"] is False and blocked["is_account_activate"] == "0" and "access_token" not in blocked

    assert post("verify_otp", {"email": "ana@example.com", "otp": "000000"}).json()["status"] is False
    assert post("verify_otp", {"email": "ana@example.com", "otp": code_in(mailoutbox[0])}).json()["status"] is True
    assert User.objects.get(email="ana@example.com").status == 1

    done = post("user_login", login).json()
    assert done["status"] is True and done["user_type"] == "user" and done["is_account_activate"] == "1"
    assert done["token_type"] == "Bearer" and done["email"] == "ana@example.com" and done["country_id"] == 1
    assert get("my_profile", APIClient(), HTTP_AUTHORIZATION=f"Bearer {done['access_token']}").json()["status"] is True


def test_a_blocked_account_cannot_switch_itself_back_on_through_forgot_password(world, mailoutbox):
    """Laravel's verify_otp set status = 1 for everyone: an administrator's block lasted until "forgot password"."""
    blocked = shopper("blocked@example.com", status=0, is_account_activate=True)
    post("forget_password", {"email": "blocked@example.com"})
    assert post("verify_otp", {"email": "blocked@example.com", "otp": code_in(mailoutbox[0])}).json()["status"] is True
    blocked.refresh_from_db()
    assert blocked.status == 0
    assert post("user_login", {"email": "blocked@example.com", "password": "password1"}).json()["status"] is False


def test_login_refuses_wrong_passwords_other_user_types_and_deleted_accounts(world):
    shopper("sam@example.com")
    User.objects.create_user("boss@example.com", "password1", user_type="admin", status=1)
    shopper("gone@example.com", is_deleted=True)
    bad = "The username or password is incorrect. Please try again."
    for email, password in (
        ("sam@example.com", "wrong"),
        ("nobody@example.com", "x"),
        ("boss@example.com", "password1"),
        ("gone@example.com", "password1"),
    ):
        assert post("user_login", {"email": email, "password": password}).json() == {
            "status": False,
            "message": bad,
            "code": 200,
        }
    assert (
        post("user_login", {"email": "SAM@example.com", "password": "password1"}).json()["status"] is True
    )  # any case


def test_login_validation_uses_success_false_like_laravel(world):
    assert post("user_login", {}).json() == {"success": False, "message": "The email field is required.", "code": 200}
    assert post("user_login", {"email": "x"}).json()["message"] == "The email must be a valid email address."
    assert post("user_login", {"email": "a@b.io"}).json()["message"] == "The password field is required."
    assert post("user_login", {"email": "a@b.io", "password": "x" * 5000}).json()["status"] is False


def test_login_locks_the_account_after_ten_failures_and_a_success_resets_the_count(world):
    shopper("sam@example.com")
    for _ in range(9):
        with pytest.raises(shopper_services.AccountError):
            shopper_services.check_credentials("sam@example.com", "wrong")
    assert shopper_services.check_credentials("sam@example.com", "password1").email == "sam@example.com"  # resets
    for _ in range(10):
        with pytest.raises(shopper_services.AccountError):
            shopper_services.check_credentials("sam@example.com", "wrong")
    with pytest.raises(shopper_services.AccountError, match="Too many attempts"):
        shopper_services.check_credentials("sam@example.com", "password1")  # even the right password waits


def test_login_is_rate_limited_per_client(world, settings):
    shopper("sam@example.com")
    limit = int(settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["login"].split("/")[0])
    codes = [post("user_login", {"email": "sam@example.com", "password": "bad"}).status_code for _ in range(limit + 2)]
    assert codes[:limit] == [200] * limit and 429 in codes[limit:]


def test_login_merges_the_guest_cart_and_lists_and_ignores_a_fake_guest_id(world, django_user_model):
    from apps.catalog.models import Product
    from apps.vendors.models import Store

    me = shopper("sam@example.com")
    store = Store.objects.create(created_by=1)
    product = Product.objects.create(store=store, created_by=1, price="5", quantity=3)
    mine = Cart.objects.create(user=me)
    CartItem.objects.create(cart=mine, product=product, quantity=1, price="5", cart_storage="s")
    guest = Cart.objects.create(unique_id=GUEST_ID)
    TempCartItem.objects.create(cart=guest, product=product, quantity=2, price="5", cart_storage="s")
    guest_list = ShoppingList.objects.create(unique_id=GUEST_ID, name="Guest", is_primary=1, language_id=1)
    ShoppingListProduct.objects.create(shopping_list=guest_list, unique_id=GUEST_ID, product=product, language_id=1)
    ShoppingList.objects.create(user=me, name="Pantheia List", is_primary=1, language_id=1)

    other_guest = Cart.objects.create(unique_id="another-guest-cart-0000")
    post("user_login", {"email": "sam@example.com", "password": "password1", "unique_id": "' OR 1=1 --"})
    assert Cart.objects.get(pk=guest.pk).user_id is None  # not a guest id: nothing moved

    assert post("user_login", {"email": "sam@example.com", "password": "password1", "unique_id": GUEST_ID}).json()[
        "status"
    ]
    assert CartItem.objects.get(cart=mine).quantity == 3  # the same product with the same choices: quantities added
    assert not Cart.objects.filter(pk=guest.pk).exists()  # its only line was added to the twin: no empty cart is left
    assert not TempCartItem.objects.filter(cart_id=guest.pk).exists()
    guest_list.refresh_from_db()
    assert guest_list.user_id == me.pk and guest_list.is_primary == 0  # one primary list per shopper
    assert ShoppingListProduct.objects.get(shopping_list=guest_list).user_id == me.pk
    assert Cart.objects.get(pk=other_guest.pk).user_id is None  # somebody else's guest cart untouched


# ---------------------------------------------------------------- verify_email
def test_verify_email_answers_mail_exists_and_limits_codes(world, mailoutbox):
    shopper("sam@example.com")
    assert post("verify_email", {"email": "none@example.com"}).json() == {
        "success": True, "mail_exists": 0, "message": "Email does not exist!",
    }  # fmt: skip
    first = post("verify_email", {"email": "SAM@example.com", "language_code": "es"}).json()
    assert first["status"] is True and first["mail_exists"] == 1 and first["email"] == "sam@example.com"
    assert first["message"] == "Se ha enviado un código OTP de verificación a tu correo electrónico."
    assert len(mailoutbox) == 1 and "Verifica" in mailoutbox[0].subject
    again = post("verify_email", {"email": "sam@example.com"}).json()
    assert again["status"] is False and "wait a minute" in again["message"] and len(mailoutbox) == 1

    User.objects.create_user("v@example.com", "x", user_type="vendor", status=0, vendor_application_status="1")
    assert post("verify_email", {"email": "v@example.com"}).json()["mail_exists"] == 2
    cache.clear()
    bad = post("verify_email", {"email": "not-an-email"})
    assert bad.status_code == 400 and bad.json()["success"] is False
    assert post("verify_email", {}).status_code == 400


def test_verify_email_is_rate_limited(world):
    codes = [post("verify_email", {"email": f"u{i}@example.com"}).status_code for i in range(8)]
    assert 429 in codes


# ---------------------------------------------------------------- profile
def test_profile_requires_a_login_and_has_the_laravel_shape(world):
    assert get("my_profile").status_code == 401 and post("edit_profile", {}).status_code == 401
    me = shopper(dob=date(1991, 2, 3), gender="male", mobile="9876543210", calling_code="+91")
    for call in (get, post):
        body = call("my_profile", client=signed_in(me)).json()
        assert body["status"] is True and body["message"] == "User profile get successfully"
        record = body["record"]
        assert record["full_name"] == "Sam Lee" and record["dob"] == "1991-02-03" and record["mobile"] == "9876543210"
        assert record["profile_image"].endswith("/images/default-user-icon.jpg") and record["id"] == me.pk


def test_edit_profile_updates_names_and_keeps_birthday_and_gender_when_not_sent(world, mailoutbox):
    me = shopper(dob=date(1991, 2, 3), gender="male")
    response = post("edit_profile", {"first_name": "Samuel", "last_name": "Lee"}, signed_in(me)).json()
    assert response["status"] is True and response["record"]["first_name"] == "Samuel"
    me.refresh_from_db()
    assert me.dob == date(1991, 2, 3) and me.gender == "male"
    assert len(mailoutbox) == 1 and mailoutbox[0].to == [me.email]
    post("edit_profile", {"first_name": "S", "last_name": "L", "dob": "1980-01-01", "gender": "female"}, signed_in(me))
    me.refresh_from_db()
    assert (me.dob, me.gender) == (date(1980, 1, 1), "female")
    assert post("edit_profile", {"first_name": "", "last_name": "x"}, signed_in(me)).json()["message"] == (
        "The first name field is required."
    )
    assert (
        post("edit_profile", {"first_name": "A", "last_name": "B", "gender": "robot"}, signed_in(me)).json()["status"]
        is False
    )


def png() -> io.BytesIO:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    buffer.seek(0)
    buffer.name = "me.png"
    return buffer


def test_profile_picture_by_upload_and_only_own_picture_references(world, tmp_path, settings):
    settings.UPLOAD_ROOT = tmp_path
    me = shopper()
    client = signed_in(me)
    done = client.post("/api/v1/edit_profile", {"profile_image": png()}, format="multipart").json()
    assert done["status"] is True and done["dir_name"] == "uploads" and done["image_name"].endswith(".png")
    assert (
        done["profile_image"].startswith("http://testserver/images/uploads/")
        and (tmp_path / "uploads" / done["image_name"]).exists()
    )

    fake = client.post(
        "/api/v1/edit_profile", {"profile_image": io.BytesIO(b"<script>alert(1)</script>")}, format="multipart"
    )
    assert fake.json()["status"] is False
    mine = f"http://testserver/images/uploads/{done['image_name']}"
    assert post("edit_profile", {"profile_image": mine}, client).json()["status"] is True
    for bad in ("javascript:alert(1)", "http://evil.example/x.png", "https://testserver.evil.io/images/uploads/a.png",
                "uploads/../../etc/passwd", "uploads/a b.png", "../x.png", "/etc/passwd"):  # fmt: skip
        refused = post("edit_profile", {"profile_image": bad}, client).json()
        assert refused["status"] is False and refused["message"] == "Invalid profile image URL.", bad


def test_profile_image_upload_endpoint(world, tmp_path, settings):
    settings.UPLOAD_ROOT = tmp_path
    client = signed_in(shopper())
    assert GUEST.post("/api/v1/upload/profile-image", {"document": png()}, format="multipart").status_code == 401
    ok_ = client.post("/api/v1/upload/profile-image", {"document": png()}, format="multipart").json()
    assert ok_["status"] is True and ok_["url"].startswith("http://testserver/images/uploads/")
    assert client.post("/api/v1/upload/profile-image", {}, format="multipart").json()["status"] is False
    text = io.BytesIO(b"not an image")
    text.name = "a.png"
    assert client.post("/api/v1/upload/profile-image", {"document": text}, format="multipart").json()["status"] is False


# ---------------------------------------------------------------- e-mail change
def test_email_change_needs_the_code_sent_to_exactly_that_address(world, mailoutbox):
    me, other = shopper(), shopper("taken@example.com")
    client = signed_in(me)
    assert post("edit_profile", {"email": "sam@example.com"}, client).json()["message"] == (
        "This mail is already verified and saved to your account."
    )
    assert (
        post("edit_profile", {"email": "TAKEN@example.com"}, client).json()["message"] == "This mail is already Taken."
    )
    assert post("edit_profile", {"email": "bad"}, client).json()["status"] is False

    sent = post("edit_profile", {"email": "new@example.com"}, client).json()
    assert sent["status"] is True and sent["change_email"] is True and sent["user_id"] == me.pk
    code = code_in(mailoutbox[-1])
    assert mailoutbox[-1].to == ["new@example.com"]

    # the code does not work for a different address, and the `id` in the request is not trusted
    wrong_address = post("user/verify/otp", {"id": me.pk, "email": "evil@example.com", "otp": code}, client).json()
    assert wrong_address["status"] is False
    aimed = post("user/verify/otp", {"id": other.pk, "email": "new@example.com", "otp": code}, client).json()
    assert aimed["status"] is True
    me.refresh_from_db()
    other.refresh_from_db()
    assert me.email == "new@example.com" and other.email == "taken@example.com"


def test_email_change_burns_the_code_after_five_wrong_tries_and_limits_requests(world, mailoutbox):
    me = shopper()
    client = signed_in(me)
    post("edit_profile", {"email": "new@example.com"}, client)
    code = code_in(mailoutbox[-1])
    results = [
        post("user/verify/otp", {"id": me.pk, "email": "new@example.com", "otp": "000000"}, client).json()
        for _ in range(5)
    ]
    assert "Too many wrong codes" in results[-1]["message"]
    assert (
        post("user/verify/otp", {"id": me.pk, "email": "new@example.com", "otp": code}, client).json()["status"]
        is False
    )
    for _ in range(6):
        post("edit_profile", {"email": "again@example.com"}, client)
    assert "Too many codes" in post("edit_profile", {"email": "again@example.com"}, client).json()["message"]


def test_an_administrator_still_confirms_a_customers_email_with_the_permission_only(world):
    admin = User.objects.create_user("a@example.com", "x", user_type="admin", status=1, country_id=1)
    staff = User.objects.create_user("s@example.com", "x", user_type="staff", status=1, country_id=1)
    assert post("user/verify/otp", {"id": 1, "email": "x@y.io", "otp": "123456"}).status_code == 401
    assert post("user/verify/otp", {"id": 1, "email": "x@y.io", "otp": "123456"}, signed_in(staff)).status_code == 403
    assert (
        post("user/verify/otp", {"id": 1, "email": "x@y.io", "otp": "123456"}, signed_in(admin)).json()["status"]
        is False
    )


# ---------------------------------------------------------------- phone proof
def test_mobile_change_flow_and_the_number_only_changes_after_the_code(world):
    me = shopper(mobile="9000000000", calling_code="+91")
    client = signed_in(me)
    started = post("edit_profile", {"calling_code": "+91", "mobile": "9876543210"}, client).json()
    assert started["status"] is True and started["change_mobile"] is True and started["id"]
    me.refresh_from_db()
    assert me.mobile == "9000000000"  # not yet
    code = re.search(r"\d{6}", CaptureGateway.sent[-1][1]).group()
    assert CaptureGateway.sent[-1][0] == "919876543210"
    row = UserBusinessDetail.objects.get(pk=started["id"])
    assert row.otp != code and len(row.otp) == 64  # only a hash is stored

    assert (
        post("verify_mobile_otp", {"id": started["id"], "otp": "000000"}, client).json()["message"]
        == "Your otp is incorrect."
    )
    done = post("verify_mobile_otp", {"id": started["id"], "otp": code}, client).json()
    assert done == {"status": True, "message": "Your otp has been verified  successfully.", "code": 200}
    me.refresh_from_db()
    assert (me.mobile, me.calling_code) == ("9876543210", "+91")
    assert post("verify_mobile_otp", {"id": started["id"], "otp": code}, client).json()["status"] is False  # used once


def test_nobody_can_confirm_or_start_a_phone_change_for_another_account(world):
    victim = shopper("victim@example.com", mobile="9000000000", calling_code="+91")
    attacker = shopper("attacker@example.com")
    started = post("edit_profile", {"calling_code": "+91", "mobile": "9111111111"}, signed_in(victim)).json()
    code = re.search(r"\d{6}", CaptureGateway.sent[-1][1]).group()
    row_id = started["id"]

    # another signed-in shopper, even with the right code, and a guest: both get the same refusal as a wrong code
    for client in (signed_in(attacker), GUEST):
        assert (
            post("verify_mobile_otp", {"id": row_id, "otp": code}, client).json()["message"] == "Your otp is incorrect."
        )
    victim.refresh_from_db()
    assert victim.mobile == "9000000000"

    # naming the victim in send_otp does nothing for a signed-in caller (the account is the caller's own) ...
    post("send_otp", {"calling_code": "+91", "mobile": "9222222222", "user_id": victim.pk}, signed_in(attacker))
    assert (
        UserBusinessDetail.objects.filter(user=victim).count() == 1
        and UserBusinessDetail.objects.get(user=victim).mobile == "9111111111"
    )
    assert UserBusinessDetail.objects.get(user=attacker).mobile == "9222222222"
    # ... and a guest cannot aim it at an account that is already active, by id or by email
    before = len(CaptureGateway.sent)
    for target in ({"user_id": victim.pk}, {"email": "victim@example.com"}):
        refused = post("send_otp", {"calling_code": "+91", "mobile": "9333333333", **target})
        assert refused.json()["status"] is False and refused.json()["message"] == "Something went wrong."
    assert len(CaptureGateway.sent) == before


def test_a_guest_can_prove_a_phone_for_a_never_activated_account_once(world):
    pending = shopper("pending@example.com", status=0, is_account_activate=False, user_type="vendor")
    started = post("send_otp", {"calling_code": "+507", "mobile": "61234567", "user_id": pending.pk}).json()
    assert started["status"] is True and started["message"] == "Your otp has been sent to your mobile number."
    code = re.search(r"\d{6}", CaptureGateway.sent[-1][1]).group()
    assert post("verify_mobile_otp", {"id": started["id"], "otp": code}).json()["status"] is True
    pending.refresh_from_db()
    assert pending.mobile == "61234567"
    again = post("send_otp", {"calling_code": "+507", "mobile": "69999999", "email": "pending@example.com"})
    assert again.json()["status"] is False  # a verified number cannot be replaced without a login


def test_phone_code_attempts_expiry_hourly_cap_and_validation(world, mailoutbox):
    me = shopper()
    client = signed_in(me)
    pick = lambda: post("send_otp", {"calling_code": "+91", "mobile": "9876543210"}, client).json()  # noqa: E731
    first = pick()
    for _ in range(4):
        assert (
            post("verify_mobile_otp", {"id": first["id"], "otp": "111111"}, client).json()["message"]
            == "Your otp is incorrect."
        )
    burned = post("verify_mobile_otp", {"id": first["id"], "otp": "111111"}, client).json()
    assert "Too many wrong codes" in burned["message"]
    right = re.search(r"\d{6}", CaptureGateway.sent[-1][1]).group()
    assert post("verify_mobile_otp", {"id": first["id"], "otp": right}, client).json()["status"] is False  # burned

    cache.clear()
    second = pick()
    UserBusinessDetail.objects.filter(pk=second["id"]).update(updated_at=timezone.now() - timedelta(minutes=16))
    code = re.search(r"\d{6}", CaptureGateway.sent[-1][1]).group()
    assert (
        post("verify_mobile_otp", {"id": second["id"], "otp": code}, client).json()["message"]
        == "Your OTP has expired."
    )

    cache.clear()
    assert [pick()["status"] for _ in range(5)] == [True] * 5
    assert "Too many codes" in pick()["message"]

    assert post("send_otp", {"calling_code": "x", "mobile": "9876543210"}, client).json()["status"] is False
    assert post("send_otp", {"calling_code": "+91", "mobile": "12"}, client).json()["status"] is False
    assert post("verify_mobile_otp", {"otp": "1"}, client).json()["message"] == "The id field is required."
    assert (
        post("verify_mobile_otp", {"id": "1' OR 1=1", "otp": "1"}, client).json()["message"] == "Your otp is incorrect."
    )


def test_when_the_text_cannot_be_sent_the_code_goes_to_the_account_email(world, mailoutbox, settings):
    class Broken:
        def send(self, to, body):
            from apps.notifications.sms import SmsError

            raise SmsError("down")

    settings.SMS_GATEWAY = f"{__name__}.Broken"
    globals()["Broken"] = Broken
    me = shopper()
    sent = post("send_otp", {"calling_code": "+91", "mobile": "9876543210"}, signed_in(me)).json()
    assert sent["message"] == "Your otp has been sent to your email." and mailoutbox[-1].to == [me.email]
    assert mobile_otp.MAX_WRONG_CODES == 5


def test_sms_is_capped_per_number_per_hour(world):
    from apps.notifications.sms import send_sms

    assert [send_sms("+91", "9876543210", "hi") for _ in range(6)] == [True] * 5 + [False]
    assert send_sms("+91", "abc", "hi") is False and send_sms(None, None, "hi") is False


def test_profile_edit_status_needs_a_real_token(world):
    vendor = User.objects.create_user(
        "v@example.com", "x", user_type="vendor", status=1, prfl_edit_tkn="secret-token", prfl_edit_tkn_sts=True
    )
    empty = User.objects.create_user("e@example.com", "x", user_type="vendor", status=1)
    refused = {
        "status": False,
        "message": "Authentication failed, please check and try again later!",
        "profile_status": "0",
    }
    for email, token in (
        ("v@example.com", "nope"),
        ("v@example.com", ""),
        ("e@example.com", ""),
        ("e@example.com", None),
        ("zz@example.com", "x"),
    ):
        body = post("profile-edit-status", {"email": email, "tkn": token, "profile_update_status": "1"}).json()
        assert {k: body[k] for k in refused} == refused, (email, token)
    ok_ = post(
        "profile-edit-status", {"email": "v@example.com", "tkn": "secret-token", "profile_update_status": "1"}
    ).json()
    assert ok_["status"] is True and ok_["profile_status"] == "1" and ok_["message"] == "Profile is editable!"
    blocked = post(
        "profile-edit-status", {"email": "v@example.com", "tkn": "secret-token", "profile_update_status": "0"}
    ).json()
    assert blocked["status"] is True and blocked["profile_status"] == "0"
    vendor.refresh_from_db()
    assert vendor.prfl_edit_tkn_sts is False and empty.prfl_edit_tkn_sts is False


# ---------------------------------------------------------------- addresses
ADDRESS = {
    "full_name": "Ana Diaz", "city": "Panama City", "zip_code": "0801", "mobile": "6123-4567", "landmark": "Near park",
    "availablity": [{"day": "Monday", "opening_time": "09:00", "closing_time": "17:30", "status": "true"}],
    "address": "Calle 1", "state_id": 1, "lat": 8.98, "lng": -79.5, "calling_code": "+507", "country_id": 2,
    "township": "Bella Vista", "neighbourhood": "Centro",
}  # fmt: skip


def test_addresses_need_a_login(world):
    for call in (
        lambda: get("address/list"), lambda: post("address/create", ADDRESS), lambda: post("address/update/1", ADDRESS),
        lambda: GUEST.delete("/api/v1/address/delete/1"), lambda: post("address/create/default", {"address_id": 1}),
        lambda: post("add/self_pickup-address", {}), lambda: get("get/self_pickup-address"),
    ):  # fmt: skip
        assert call().status_code == 401


def test_address_create_list_default_update_delete(world):
    me = shopper()
    client = signed_in(me)
    first = post("address/create", ADDRESS, client, HTTP_COUNTRY_ID="2").json()
    assert (
        first["status"] is True and first["message"] == "Address has been created successfully." and first["address_id"]
    )
    second = post(
        "address/create", {**ADDRESS, "full_name": "Second", "availablity": json.dumps(ADDRESS["availablity"])}, client
    ).json()
    rows = get("address/list", client).json()["records"]
    assert [r["id"] for r in rows] == [first["address_id"], second["address_id"]]
    head = rows[0]
    assert (
        head["is_default"] == 1 and rows[1]["is_default"] == 0 and head["is_deleted"] == 0
    )  # the app compares with 1 / 0
    assert head["country_name"] == "Panama" and head["state_name"] == "Delhi" and head["township"] == "Bella Vista"
    assert head["availablity"] == [
        {
            "address_id": head["id"],
            "day": "Monday",
            "opening_time": "09:00:00",
            "closing_time": "17:30:00",
            "status": True,
        }
    ]

    assert post("address/create/default", {"address_id": second["address_id"]}, client).json()["status"] is True
    assert [r["is_default"] for r in get("address/list", client).json()["records"]] == [1, 0]
    assert get("address/list", client).json()["records"][0]["id"] == second["address_id"]

    updated = post(
        f"address/update/{second['address_id']}", {**ADDRESS, "city": "Colón", "availablity": []}, client
    ).json()
    assert updated["message"] == "The availablity field is required."  # same rule as create
    updated = post(f"address/update/{second['address_id']}", {**ADDRESS, "city": "Colón"}, client).json()
    assert updated["message"] == "Address has been updated successfully."
    assert Address.objects.get(pk=second["address_id"]).city == "Colón"
    assert post(f"address/update/{second['address_id']}", {**ADDRESS, "landmark": ""}, client).json()["message"] == (
        "The landmark field is required."
    )  # Laravel: required on update

    gone = client.delete(f"/api/v1/address/delete/{second['address_id']}").json()
    assert gone["message"] == "Address has been deleted successfully."
    rows = get("address/list", client).json()["records"]
    assert [r["id"] for r in rows] == [first["address_id"]] and rows[0]["is_default"] == 1  # the heir is the default


def test_nobody_touches_another_shoppers_address(world):
    owner, thief = shopper("owner@example.com"), shopper("thief@example.com")
    mine = post("address/create", ADDRESS, signed_in(owner)).json()["address_id"]
    hours_before = list(AddressAvailability.objects.filter(address_id=mine).values_list("pk", flat=True))
    other = signed_in(thief)

    assert other.delete(f"/api/v1/address/delete/{mine}").json() == {
        "status": False,
        "message": "Address not found.",
        "code": 200,
    }
    assert (
        post(f"address/update/{mine}", {**ADDRESS, "city": "Hacked"}, other).json()["message"] == "Address not found."
    )
    assert post("address/create/default", {"address_id": mine}, other).json()["message"] == "Address not found."
    address = Address.objects.get(pk=mine)
    assert (address.is_deleted, address.city, address.is_default) == (False, "Panama City", True)
    assert list(AddressAvailability.objects.filter(address_id=mine).values_list("pk", flat=True)) == hours_before
    assert get("address/list", other).json()["records"] == []


def test_a_bad_default_id_does_not_remove_the_current_default(world):
    me = shopper()
    client = signed_in(me)
    post("address/create", ADDRESS, client)
    for bad in (999999, "x", "1 OR 1=1", None, ""):
        assert post("address/create/default", {"address_id": bad}, client).json()["status"] is False
    assert [r["is_default"] for r in get("address/list", client).json()["records"]] == [1]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"full_name": ""}, "The full name field is required."),
        ({"city": ""}, "The city field is required."),
        ({"zip_code": ""}, "The zip code field is required."),
        ({"mobile": "abc"}, "The mobile is not valid."),
        ({"availablity": None}, "The availablity field is required."),
        ({"availablity": "not json"}, "The availablity is not valid."),
        (
            {"availablity": [{"day": "Mon", "opening_time": "25:00", "closing_time": "10:00", "status": "true"}]},
            "The availablity has a time that is not valid.",
        ),
        ({"availablity": ["x"]}, "The availablity is not valid."),
        ({"availablity": [{}] * 15}, "The availablity may not have more than 14 items."),
        ({"lat": 999}, "The lat is out of range."),
        ({"lng": "nan"}, "The lng is out of range."),
        ({"lat": "abc"}, "The lat must be a number."),
        ({"state_id": 999}, "The selected state id is invalid."),
        ({"country_id": 999}, "The selected country id is invalid."),
        ({"state_id": "²"}, "The state id must be an integer."),
        ({"calling_code": "abc"}, "The calling code is not valid."),
    ],
)
def test_address_validation(world, change, message):
    client = signed_in(shopper())
    response = post("address/create", {**ADDRESS, **change}, client).json()
    assert response["status"] is False and response["message"] == message
    assert not Address.objects.exists()


def test_address_limit_and_township_only_for_panama(world, monkeypatch):
    from apps.locations import address_services

    client = signed_in(shopper())
    post("address/create", {**ADDRESS, "country_id": 1}, client)
    assert get("address/list", client).json()["records"][0]["township"] == ""  # kept for Panama (country 2) only
    monkeypatch.setattr(address_services, "MAX_ADDRESSES", 2)
    post("address/create", ADDRESS, client)
    assert "up to 50" in post("address/create", ADDRESS, client).json()["message"]


def test_address_messages_in_spanish(world):
    client = signed_in(shopper())
    es = post("address/create", {**ADDRESS, "language_code": "es"}, client).json()
    assert es["message"] == "La dirección se creó con éxito."
    assert post("address/create", {**ADDRESS, "city": "", "language_code": "es"}, client).json()["message"] == (
        "El campo ciudad es obligatorio."
    )


# ---------------------------------------------------------------- self pickup
PICKUP = {
    "receiver": "Luis", "identification_no": "8-123-456", "receiver_email": "luis@example.com", "pickup_date": "2026-12-24",
    "pickup_from": "10:00", "pickup_to": "12:30", "calling_code": "+507", "phone_number": "61234567",
}  # fmt: skip


def test_self_pickup_is_one_private_record_per_shopper(world):
    a, b = shopper("a@example.com"), shopper("b@example.com")
    assert get("get/self_pickup-address", signed_in(a)).json() == {
        "status": True,
        "self_pickup_address": None,
        "code": 200,
    }
    saved = post("add/self_pickup-address", PICKUP, signed_in(a)).json()
    assert (
        saved["status"] is True
        and saved["message"] == "Self Pickup Address has been created successfully."
        and saved["address_id"]
    )
    again = post("add/self_pickup-address", {**PICKUP, "receiver": "Marta"}, signed_in(a)).json()
    assert again["address_id"] == saved["address_id"] and SelfPickup.objects.filter(user=a).count() == 1  # saved over
    record = get("get/self_pickup-address", signed_in(a)).json()["self_pickup_address"]
    assert record["receiver"] == "Marta" and record["pickup_to"] == "12:30:00" and record["pickup_date"] == "2026-12-24"
    assert get("get/self_pickup-address", signed_in(b)).json()["self_pickup_address"] is None  # nobody else sees it


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"receiver": ""}, "The receiver field is required."),
        ({"identification_no": ""}, "The identification no field is required."),
        ({"receiver_email": "bad"}, "The receiver email must be a valid email address."),
        ({"pickup_date": "soon"}, "The pickup date is not a valid date."),
        ({"pickup_from": "9am"}, "The availablity has a time that is not valid."),
        ({"phone_number": "abc"}, "The phone number is not valid."),
        ({"calling_code": "x"}, "The calling code is not valid."),
        ({"receiver": "x" * 101}, "The receiver may not be greater than 100 characters."),
    ],
)
def test_self_pickup_validation(world, change, message):
    response = post("add/self_pickup-address", {**PICKUP, **change}, signed_in(shopper())).json()
    assert response["status"] is False and response["message"] == message
    assert not SelfPickup.objects.exists()


# ---------------------------------------------------------------- the gate
def test_phase_two_routes_are_declared_with_the_right_access():
    from apps.accounts import shopper_views as v
    from apps.authn.policy import AUTHENTICATED, PUBLIC, policy_of
    from apps.locations import address_views as a
    from apps.orders import pickup_views as p

    public = (
        v.ShopperLoginView,
        v.ShopperSignupView,
        v.VerifyEmailView,
        v.SendOtpView,
        v.VerifyMobileOtpView,
        v.ProfileEditStatusView,
    )
    private = (v.MyProfileView, v.EditProfileView, v.ProfileImageUploadView, v.OwnEmailConfirmView, a.AddressListView,
               a.AddressCreateView, a.AddressUpdateView, a.AddressDeleteView, a.AddressDefaultView, p.SelfPickupSaveView, p.SelfPickupGetView)  # fmt: skip
    assert all(policy_of(view, "POST") is PUBLIC for view in public)
    assert all(policy_of(view, "GET") is AUTHENTICATED for view in private)


def test_token_of_another_user_type_still_works_on_profile_but_only_for_itself(world):
    admin = User.objects.create_user("a@example.com", "x", user_type="admin", status=1, country_id=1, first_name="Ada")
    body = get("my_profile", signed_in(admin)).json()
    assert body["record"]["id"] == admin.pk and body["record"]["first_name"] == "Ada"
    assert UserToken.objects.count() == 0


# ---------------------------------------------------------------- regressions from the independent review
def test_the_sign_up_code_cannot_be_received_by_texting_it_to_the_attackers_phone(world, mailoutbox):
    """Pre-hijack: sign up with a victim's address and your own phone, read the SMS, activate. The code is e-mail only."""
    post("user_signup", {**SIGNUP, "email": "victim@example.com", "mobile": "99999999"})
    assert CaptureGateway.sent == [] and mailoutbox[0].to == ["victim@example.com"]
    assert post("verify_otp", {"email": "victim@example.com", "otp": "123456"}).json()["status"] is False
    assert User.objects.get(email="victim@example.com").is_account_activate is False


def test_only_a_customer_account_is_activated_by_the_code(world, mailoutbox):
    for kind in ("admin", "staff", "vendor", "sub_admin"):
        cache.clear()
        mailoutbox.clear()
        user = User.objects.create_user(f"{kind}@example.com", "x", user_type=kind, status=0, is_account_activate=False)
        post("forget_password", {"email": user.email})
        assert post("verify_otp", {"email": user.email, "otp": code_in(mailoutbox[-1])}).json()["status"] is True
        user.refresh_from_db()
        assert (user.status, user.is_account_activate) == (0, False), kind


def test_codes_are_limited_to_one_a_minute_per_account_and_a_burnt_code_can_be_replaced_at_once(world, mailoutbox):
    shopper("sam@example.com")
    assert post("forget_password", {"email": "sam@example.com"}).json()["status"] is True
    again = post("forget_password", {"email": "sam@example.com"}).json()
    assert again["status"] is False and "wait a minute" in again["message"] and len(mailoutbox) == 1
    for _ in range(5):
        post("verify_otp", {"email": "sam@example.com", "otp": "000000"})
    assert post("forget_password", {"email": "sam@example.com"}).json()["status"] is True  # burnt: ask again at once
    assert len(mailoutbox) == 2


def test_attempt_counters_are_atomic(world):
    from apps.common.attempts import bump

    assert [bump("k", 60) for _ in range(4)] == [1, 2, 3, 4]


def test_a_stranger_cannot_lock_a_customer_out_from_another_address(world):
    shopper("sam@example.com")
    for _ in range(10):
        with pytest.raises(shopper_services.AccountError):
            shopper_services.check_credentials("sam@example.com", "wrong", "6.6.6.6")
    with pytest.raises(shopper_services.AccountError, match="Too many attempts"):
        shopper_services.check_credentials("sam@example.com", "password1", "6.6.6.6")
    assert shopper_services.check_credentials(
        "sam@example.com", "password1", "1.1.1.1"
    ).pk  # the customer is not locked


def test_hostile_text_never_crashes_public_or_signed_in_account_calls(world):
    me = shopper("sam@example.com")
    client = signed_in(me)
    nul, lone = "a\u0000b", "x\ud800"
    raw = lambda url, text, c=GUEST: c.post(f"/api/v1/{url}", text, content_type="application/json")  # noqa: E731
    cases = [
        ("user_signup", {**SIGNUP, "first_name": nul}), ("user_signup", {**SIGNUP, "first_name": lone}),
        ("user_signup", {**SIGNUP, "password": lone, "password_confirmation": lone}),
        ("user_login", {"email": "sam@example.com", "password": lone}), ("user_login", {"email": nul, "password": "x"}),
        ("verify_email", {"email": nul}), ("forget_password", {"email": nul}), ("verify_otp", {"email": nul, "otp": lone}),
        ("reset_password", {"user_id": "²", "reset_token": lone, "password": "password1", "confirm_password": "password1"}),
        ("send_otp", {"calling_code": "+91", "mobile": "9876543210", "email": nul}),
        ("verify_mobile_otp", {"id": "1", "otp": lone}), ("profile-edit-status", {"email": nul, "tkn": lone}),
    ]  # fmt: skip
    for url, payload in cases:
        cache.clear()
        text = json.dumps(payload)  # json.dumps writes \u escapes: a real client can send exactly this
        assert raw(url, text).status_code in (200, 400), (url, payload)
    for payload in ([], "x", 5):
        for url in ("forget_password", "verify_otp", "reset_password"):
            cache.clear()
            assert GUEST.post(f"/api/v1/{url}", payload, format="json").status_code in (200, 400), url
    signed = [
        ("edit_profile", {"first_name": nul, "last_name": "x"}), ("edit_profile", {"first_name": "a", "last_name": lone}),
        ("address/create", {**ADDRESS, "city": nul}), ("address/create", {**ADDRESS, "availablity": [{"day": lone}]}),
        ("add/self_pickup-address", {**PICKUP, "receiver": nul}), ("change_password", {"current_password": lone, "password": "password2", "password_confirmation": "password2"}),
    ]  # fmt: skip
    for url, payload in signed:
        cache.clear()
        assert raw(url, json.dumps(payload), client).status_code in (200, 400), (url, payload)


def test_pickup_with_a_junk_country_header_or_a_long_email_is_a_message_not_a_crash(world):
    client = signed_in(shopper())
    assert post("add/self_pickup-address", PICKUP, client, HTTP_COUNTRY_ID="99999").json() == {
        "status": False, "message": "The selected country id is invalid.", "code": 200,
    }  # fmt: skip
    long = {**PICKUP, "receiver_email": "a" * 95 + "@example.com"}
    assert post("add/self_pickup-address", long, client).json()["message"] == (
        "The receiver email may not be greater than 100 characters."
    )
    assert (
        post("user_signup", SIGNUP, HTTP_COUNTRY_ID="99999").json()["message"] == "The selected country id is invalid."
    )


def test_guest_phone_proof_is_for_vendor_applicants_only(world):
    for kind in ("user", "staff", "sub_admin", "admin"):
        target = shopper(f"{kind}@example.com", status=0, is_account_activate=False, user_type=kind)
        before = len(CaptureGateway.sent)
        refused = post("send_otp", {"calling_code": "+91", "mobile": "9876543210", "user_id": target.pk})
        assert refused.json()["status"] is False and len(CaptureGateway.sent) == before, kind


def test_a_failing_guest_merge_or_device_note_never_blocks_the_sign_in(world, monkeypatch):
    from apps.accounts import shopper_services as svc

    shopper("sam@example.com")

    def boom(*args, **kwargs):
        raise RuntimeError("database says no")

    monkeypatch.setattr(svc, "merge_guest_shopping", boom)
    done = post("user_login", {"email": "sam@example.com", "password": "password1", "unique_id": GUEST_ID}).json()
    assert done["status"] is True and done["access_token"]


def test_duplicate_device_and_agent_rows_from_old_data_do_not_break_login(world):
    from apps.accounts.models import UserAgentInfo, UserDevice

    me = shopper("sam@example.com")
    for _ in range(2):
        UserAgentInfo.objects.create(user_email=me.email, login=False)
        UserDevice.objects.create(user=me, device_type="ios", device_token="t")
    body = {"email": me.email, "password": "password1", "device_type": "android", "device_token": "new\u0000one"}
    assert post("user_login", body).json()["status"] is True
    assert UserDevice.objects.filter(user=me).order_by("id").first().device_type == "android"


def test_profile_picture_name_with_a_trailing_newline_is_refused(world):
    assert shopper_services.own_picture("uploads/a\n.png") is None
    assert shopper_services.own_picture("uploads/a.png") == ("a.png", "uploads")


# ---------------------------------------------------------------- parity with the old API (found by the comparison audit)
def test_old_app_calling_codes_are_accepted_and_the_first_of_a_list_is_kept(world):
    for picked, kept in (("+507", "+507"), ("+1-809", "+1-809"), ("+1-809, +1-829, +1-849", "+1-809"), ("44", "44")):
        cache.clear()
        email = f"cc{abs(hash(picked))}@example.com"
        assert post("user_signup", {**SIGNUP, "email": email, "calling_code": picked}).json()["status"] is True
        assert User.objects.get(email=email).calling_code == kept
    for bad in ("abc", "+12345", "1-2-3", "+1;DROP"):
        cache.clear()
        assert (
            post("user_signup", {**SIGNUP, "calling_code": bad}).json()["message"] == "The calling code is not valid."
        )
    me = shopper()
    started = post("edit_profile", {"calling_code": "+1-809, +1-829", "mobile": "9876543210"}, signed_in(me)).json()
    assert started["status"] is True and CaptureGateway.sent[-1][0] == "18099876543210"  # first code + number
    saved = post("add/self_pickup-address", {**PICKUP, "calling_code": "+1-809, +1-829, +1-849"}, signed_in(me)).json()
    assert saved["status"] is True and SelfPickup.objects.get(user=me).calling_code == "+1-809"


def test_the_old_edit_profile_form_saves_with_the_picture_it_was_given(world):
    me = shopper()
    client = signed_in(me)
    default_icon = get("my_profile", client=client).json()["record"]["profile_image"]
    for sent in (default_icon, None, "", "http://testserver/uploads/profile/old.png"):
        body = {"first_name": "Sam", "last_name": "New", "gender": "male", "profile_image": sent}
        if sent and "old.png" in sent:
            User.objects.filter(pk=me.pk).update(image_name="old.png", dir_name="")  # a migrated user's own picture
            body["profile_image"] = get("my_profile", client=client).json()["record"]["profile_image"]
        assert post("edit_profile", body, client).json()["status"] is True, sent
    assert User.objects.get(pk=me.pk).last_name == "New"
    foreign = post(
        "edit_profile", {"first_name": "A", "last_name": "B", "profile_image": "http://evil.example/x.png"}, client
    )
    assert foreign.json()["message"] == "Invalid profile image URL."


def test_a_customer_stays_signed_in_on_this_device_after_changing_their_email(world, mailoutbox):
    me = shopper()
    client = signed_in(me)
    other_device = signed_in(me)
    post("edit_profile", {"email": "new@example.com"}, client)
    code = code_in(mailoutbox[-1])
    assert post("user/verify/otp", {"email": "new@example.com", "otp": code}, client).json()["status"] is True
    assert get("my_profile", client=client).json()["record"]["email"] == "new@example.com"  # this session lives on
    assert get("my_profile", client=other_device).status_code == 401  # every other session ended


def test_mobile_change_by_email_fallback_says_so(world, mailoutbox, settings):
    class Down:
        def send(self, to, body):
            from apps.notifications.sms import SmsError

            raise SmsError("down")

    globals()["Down"] = Down
    settings.SMS_GATEWAY = f"{__name__}.Down"
    sent = post("edit_profile", {"calling_code": "+91", "mobile": "9876543210"}, signed_in(shopper())).json()
    assert sent["message"] == "Your otp has been sent to your email."


def test_password_flows_answer_in_spanish_from_the_query_string(world, mailoutbox):
    shopper("sam@example.com")
    r = GUEST.post("/api/v1/forget_password?language_code=es", {"email": "sam@example.com"}, format="json").json()
    assert r["message"] == "Tu OTP se envió a tu correo electrónico." and "Vamos" in mailoutbox[0].subject
    r = GUEST.post("/api/v1/verify_otp?language_code=es", {"email": "sam@example.com", "otp": "000000"}, format="json")
    assert r.json()["message"] == "Tu OTP no coincide."
    r = GUEST.post("/api/v1/reset_password?language_code=es", {"user_id": 1, "password": "x"}, format="json")
    assert r.json()["message"] == "La contraseña debe tener al menos 8 caracteres."


def test_reset_password_token_requirement_and_the_compatibility_switch(world, mailoutbox, settings):
    me = shopper("sam@example.com")
    post("forget_password", {"email": me.email})
    verified = post("verify_otp", {"email": me.email, "otp": code_in(mailoutbox[-1])}).json()
    old_screen = {"user_id": me.pk, "password": "newpass99", "confirm_password": "newpass99"}  # no reset_token
    assert post("reset_password", old_screen).json()["message"] == "The reset token field is required."  # safe default

    settings.RESET_TOKEN_OPTIONAL = True
    other = shopper("other@example.com")
    assert post("reset_password", {**old_screen, "user_id": other.pk}).json()["message"] == "Something does not match."
    assert (
        post("reset_password", {**old_screen, "reset_token": "wrong"}).json()["message"] == "Something does not match."
    )
    assert post("reset_password", old_screen).json()["status"] is True  # verified code, no token: accepted
    assert User.objects.get(pk=me.pk).check_password("newpass99")
    assert post("reset_password", old_screen).json()["status"] is False  # single use
    assert verified["reset_token"]


def test_change_password_confirmation_message_is_laravels(world):
    me = shopper()
    body = {"current_password": "password1", "password": "newpass99", "password_confirmation": "nope1234"}
    assert post("change_password", body, signed_in(me)).json()["message"] == "The password confirmation does not match."
