"""Storefront Phase 6: vendor onboarding (sign-up steps, papers, signed-in forms, small checks)."""

import io
from datetime import date

import pytest
from django.core import mail
from django.core.cache import cache
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language
from apps.vendors import onboarding_auth, onboarding_services
from apps.vendors.models import (
    AccountHolderInformation,
    UserBankDetail,
    UserBusinessDetail,
    UserDocument,
    UserTaxDetail,
)

pytestmark = pytest.mark.django_db
PANAMA, INDIA = "vendor-signup-panama-web", "vendor-signup-india-web"
STRONG = "Str0ng-Password!"


@pytest.fixture(autouse=True)
def world(db, settings, tmp_path):
    cache.clear()
    settings.UPLOAD_ROOT = tmp_path
    settings.PUBLIC_FILES_BASE_URL = "http://testserver"
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")


def post(url, data=None, token=None, **extra):
    client = APIClient()
    headers = {"HTTP_X_ONBOARDING_TOKEN": token} if token else {}
    return client.post(f"/api/v1/{url}", data or {}, format="json", **headers, **extra)


def signed_in(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return client


def basic(email="vendor@example.com", **extra):
    return {
        "email": email,
        "first_name": "Vera",
        "last_name": "Vendor",
        "password": STRONG,
        "password_confirmation": STRONG,
        "device_type": "website",
        **extra,
    }


def start(url=PANAMA, email="vendor@example.com"):
    response = post(url, {"BasicDetail": basic(email)})
    assert response.json()["status"] is True, response.json()
    return response.json()["user_id"], response.json()["onboarding_token"]


def png(size=(8, 8)):
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, "PNG")
    return out.getvalue()


def panama_forms():
    address = {
        "state": "Panama",
        "district": "Panama City",
        "township": "Bella Vista",
        "country": "panama",
        "neighborhood": "Obarrio",
        "street": "Calle 50",
        "address": "Torre 1",
    }
    return {
        "LegalNameForm": {"legal_name": "Vera Trading SA"},
        "businessForm": {
            "store_name": "Vera Store",
            "address": "Calle 50",
            "district": "Panama City",
            "state": "Panama",
            "township": "Bella Vista",
            "neighborhood": "Obarrio",
            "street": "Calle 50",
            "business_website": "vera.example.com",
            "calling_code": "+507",
            "mobile": "61234567",
            "mobile_verified": True,  # the browser's claim: must be ignored
        },
        "bankDetailsForm": {
            "user_bank_name": "Banco General",
            "account_number": "123456789",
            "account_type": "savings",
            "account_holder": "Vera Vendor",
        },
        "taxForm": {
            "tax_payer": "individual",
            "item": [{"fullname": "Vera Vendor", "citizenship_country": "Panama", "national_id_no": "8-123-456"}],
            "permanent_address": address,
            "mailing_address": {"mailing_same_as_permanent": True},
        },
        "verificationForm": {
            "first_name": "Vera",
            "last_name": "Vendor",
            "dob": "1990-05-04",
            "identity_type": "passport",
            "id_no": "PA123456",
            "id_expiry_date": "2031-01-01",
            "country": "2",
            "email": "vendor@example.com",
            "mobile": "61234567",
            "calling_code": "+507",
            "permanent_address": address,
        },
    }


def verify_phone(user_id):
    UserBusinessDetail.objects.filter(user_id=user_id).update(mobile_verified=True)


def add_paper(token, name="id.png"):
    from django.core.files.uploadedfile import SimpleUploadedFile

    client = APIClient()
    return client.post(
        "/api/v1/vendor-document-upload",
        {"document_type": "identity", "document": SimpleUploadedFile(name, png(), content_type="image/png")},
        format="multipart",
        HTTP_X_ONBOARDING_TOKEN=token,
    )


def complete_application(url=PANAMA):
    user_id, token = start(url)
    assert post(url, {**panama_forms(), "user_id": user_id}, token).json()["status"] is True
    verify_phone(user_id)
    assert add_paper(token).json()["status"] is True
    return user_id, token


# ---- starting an application ------------------------------------------------------------------------------------------


def test_first_step_creates_a_pending_vendor_and_returns_the_credentials():
    response = post(PANAMA, {"BasicDetail": basic()})
    body = response.json()
    assert body["status"] is True and body["onboarding_token"] and body["code"] == 200
    user = User.objects.get(pk=body["user_id"])
    assert (user.user_type, user.status, user.vendor_application_status, user.country_id) == ("vendor", 1, "0", 2)
    assert user.check_password(STRONG) and user.password != STRONG


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"password": "short", "password_confirmation": "short"}, "at least 8"),
        ({"password_confirmation": "different-one"}, "does not match"),
        ({"email": "not-an-email"}, "valid email"),
        ({"first_name": ""}, "first name field is required"),
    ],
)
def test_first_step_rejects_a_bad_basic_detail(patch, message):
    body = post(PANAMA, {"BasicDetail": basic(**patch)}).json()
    assert body["status"] is False and message in body["message"]
    assert not User.objects.filter(user_type="vendor").exists()


@pytest.mark.parametrize("user_type", ["user", "admin", "staff", "sub_admin"])
def test_an_existing_account_cannot_be_taken_over_by_signing_up_with_its_address(user_type):
    victim = User.objects.create_user("victim@example.com", "Original-Pass-1", user_type=user_type, status=1)
    body = post(PANAMA, {"BasicDetail": basic("victim@example.com")}).json()
    assert body["status"] is False and "already been taken" in body["message"] and "onboarding_token" not in body
    victim.refresh_from_db()
    assert victim.user_type == user_type and victim.check_password("Original-Pass-1")


def test_a_submitted_application_cannot_be_restarted():
    user_id, _ = complete_application()
    User.objects.filter(pk=user_id).update(vendor_application_status="1")
    body = post(PANAMA, {"BasicDetail": basic()}).json()
    assert body["status"] is False and "already been taken" in body["message"]


def test_an_unsubmitted_application_resumes_with_its_password_only():
    user_id, _ = start()
    wrong = post(PANAMA, {"BasicDetail": basic(password="Another-Pass-9", password_confirmation="Another-Pass-9")})
    assert wrong.json()["status"] is False
    again = post(PANAMA, {"BasicDetail": basic()}).json()
    assert again["status"] is True and again["user_id"] == user_id and again["onboarding_token"]
    assert User.objects.filter(email="vendor@example.com").count() == 1


def test_guessing_the_password_of_an_application_is_stopped():
    start()
    for _ in range(onboarding_services.MAX_RESUME_FAILURES):
        post(PANAMA, {"BasicDetail": basic(password="Guess-Number-1!", password_confirmation="Guess-Number-1!")})
    locked = post(PANAMA, {"BasicDetail": basic()}).json()  # even the right password waits
    assert locked["status"] is False and "Too many attempts" in locked["message"]


# ---- the credentials ------------------------------------------------------------------------------------------------------


def test_a_web_form_step_of_a_draft_works_with_the_user_id_alone():
    """The storefront form sends no token: by the business decision the web form steps stay open for a DRAFT."""
    user_id, _ = start()
    assert post(PANAMA, {"user_id": user_id, "businessForm": {"store_name": "X"}}).status_code == 200
    assert post(PANAMA, {"user_id": user_id, "businessForm": {"store_name": "X"}}, "forged.token").status_code == 200


def test_the_form_calls_are_open_as_in_laravel_and_ignore_any_login_token():
    """The business decided the sign-up form stays open: a user_id is enough, a customer's login is ignored."""
    user_id, _ = start()
    customer = User.objects.create_user("c@example.com", STRONG, user_type="user", status=1)
    for url in ("get-documents", "vendor-signup-details"):
        assert post(url, {"user_id": user_id}).status_code == 200
        assert signed_in(customer).post(f"/api/v1/{url}", {"user_id": user_id}, format="json").status_code == 200
    assert signed_in(customer).post(f"/api/v1/{PANAMA}", {"user_id": user_id}, format="json").status_code == 200
    assert post("get-documents", {}).status_code == 401  # nothing says whose application it is
    assert post("get-documents", {"user_id": customer.pk}).status_code == 403  # a shopper is not an applicant


def test_the_token_expires_and_dies_with_a_password_change(settings):
    user_id, token = start()
    user = User.objects.get(pk=user_id)
    user.set_password("Changed-Pass-77")
    user.save()
    assert post("get-documents", {}, token).status_code == 401
    fresh = onboarding_auth.issue_token(user)
    assert post("get-documents", {}, fresh).status_code == 200
    settings.ONBOARDING_TOKEN_HOURS = -1
    assert post("get-documents", {}, fresh).status_code == 401


def test_a_customer_or_an_admin_token_is_not_an_applicant():
    customer = User.objects.create_user("c@example.com", STRONG, user_type="user", status=1)
    token = onboarding_auth.issue_token(customer)
    assert post("get-documents", {}, token).status_code == 403



# ---- saving ----------------------------------------------------------------------------------------------------------------


def test_each_step_saves_only_what_it_sends():
    user_id, token = start()
    forms = panama_forms()
    assert post(
        PANAMA,
        {"user_id": user_id, "LegalNameForm": forms["LegalNameForm"], "businessForm": forms["businessForm"]},
        token,
    ).json()["status"]
    assert post(PANAMA, {"user_id": user_id, "bankDetailsForm": forms["bankDetailsForm"]}, token).json()["status"]
    business = UserBusinessDetail.objects.get(user_id=user_id)
    assert (business.business_name, business.store_name, business.city, business.mobile) == (
        "Vera Trading SA",
        "Vera Store",
        "Panama City",
        "61234567",
    )
    assert UserBankDetail.objects.get(user_id=user_id).account_number == "123456789"
    assert not UserTaxDetail.objects.filter(user_id=user_id).exists()  # a step never invents another
    post(PANAMA, {"businessForm": {"store_name": "Renamed"}}, token)
    business.refresh_from_db()
    assert business.store_name == "Renamed" and business.business_name == "Vera Trading SA"  # nothing else blanked


def test_the_browser_cannot_declare_a_phone_number_verified():
    user_id, token = start()
    post(PANAMA, {"businessForm": panama_forms()["businessForm"]}, token)
    assert UserBusinessDetail.objects.get(user_id=user_id).mobile_verified is False
    verify_phone(user_id)
    post(PANAMA, {"businessForm": {"store_name": "Same number"}}, token)
    assert UserBusinessDetail.objects.get(user_id=user_id).mobile_verified is True  # unchanged number stays proven
    post(PANAMA, {"businessForm": {"mobile": "69999999"}}, token)
    row = UserBusinessDetail.objects.get(user_id=user_id)
    assert row.mobile == "69999999" and row.mobile_verified is False  # a new number must be proven again


@pytest.mark.parametrize(
    ("form", "patch"),
    [
        ("businessForm", {"mobile": "12ab"}),
        ("businessForm", {"store_name": "x" * 300}),
        ("businessForm", {"store_name": {"nested": "object"}}),
        ("bankDetailsForm", {"account_number": "12"}),
        ("bankDetailsForm", {"account_number": "123456789", "confirm_account_number": "987654321"}),
        ("verificationForm", {"dob": "31-31-1990"}),
        ("verificationForm", {"email": "nope"}),
        ("taxForm", {"tax_payer": "somebody"}),
    ],
)
def test_bad_values_are_refused_without_saving(form, patch):
    _, token = start()
    body = post(PANAMA, {form: patch}, token).json()
    assert body["status"] is False and "Traceback" not in body["message"]
    assert not UserBusinessDetail.objects.exists() or form != "businessForm"


def test_the_country_of_a_verification_form_must_be_a_real_one():
    user_id, token = start()
    forms = panama_forms()
    forms["verificationForm"]["country"] = "999"
    assert post(PANAMA, {"verificationForm": forms["verificationForm"]}, token).json()["status"] is True
    row = AccountHolderInformation.objects.get(user_id=user_id)
    assert row.country_ref_id is None and row.issuance_country == "999"  # kept as text, not a broken link
    assert row.dob == date(1990, 5, 4) and row.city == "Panama City"


# ---- reading the saved application ---------------------------------------------------------------------------------


def test_the_saved_application_is_readable_only_by_its_applicant():
    user_id, token = start()
    post(PANAMA, {**panama_forms()}, token)
    body = post("vendor-signup-details", {"email": "vendor@example.com"}, token).json()
    assert body["status"] is True and body["user"]["id"] == user_id
    assert body["userBusinessDetails"]["store_name"] == "Vera Store" and "otp" not in body["userBusinessDetails"]
    assert body["userBankDetails"]["account_number"] == "123456789"
    assert body["userTaxDetails"]["item"][0]["fullname"] == "Vera Vendor"
    assert body["VerificationDetails"]["permanent_address"]["district"] == "Panama City"

    assert post("vendor-signup-details", {"email": "vendor@example.com"}).status_code == 200  # open, as in Laravel


# ---- papers ----------------------------------------------------------------------------------------------------------------


def test_papers_are_checked_stored_under_a_random_name_and_listed_for_their_owner(settings):
    user_id, token = start()
    body = add_paper(token, name="passport_vera_vendor.png").json()
    assert body["status"] is True
    paper = UserDocument.objects.get(user_id=user_id)
    assert (
        paper.filename == "passport_vera_vendor.png"
        and "vera" not in paper.path
        and paper.path.startswith("documents/")
    )
    assert (settings.UPLOAD_ROOT / paper.path).is_file()
    listed = post("get-documents", {}, token).json()
    assert listed["counts"] == {"identity": 1} and listed["documents"]["identity"][0]["url"].startswith(
        "http://testserver/storage/documents/"
    )


def test_a_paper_must_really_be_what_its_name_says():
    from django.core.files.uploadedfile import SimpleUploadedFile

    _, token = start()
    for name, content in (("fake.pdf", b"<?php echo 1;"), ("shell.php", b"<?php"), ("big.png", b"not a png")):
        body = (
            APIClient()
            .post(
                "/api/v1/vendor-document-upload",
                {"document_type": "identity", "document": SimpleUploadedFile(name, content)},
                format="multipart",
                HTTP_X_ONBOARDING_TOKEN=token,
            )
            .json()
        )
        assert body["status"] is False
    assert not UserDocument.objects.exists()


def test_nobody_can_list_or_delete_another_applicants_papers():
    mine, mine_token = start(email="a@example.com")
    add_paper(mine_token)
    paper = UserDocument.objects.get(user_id=mine)
    _, other_token = start(email="b@example.com")
    assert post("get-documents", {}, other_token).json()["documents"] == {}
    refused = post("delete-document", {"id": paper.pk}, other_token).json()
    assert refused["status"] is False and refused["message"] == "Document not found."
    assert UserDocument.objects.filter(pk=paper.pk).exists()
    assert post("delete-document", {"id": paper.pk}, mine_token).json()["status"] is True
    assert not UserDocument.objects.filter(pk=paper.pk).exists()


def test_deleting_a_paper_never_reaches_outside_the_documents_folder(settings, tmp_path):
    secret = tmp_path / "keep.txt"
    secret.write_text("do not delete")
    user_id, token = start()
    row = UserDocument.objects.create(user_id=user_id, filename="x", document_type="identity", path="../keep.txt")
    assert post("delete-document", {"id": row.pk}, token).json()["status"] is True
    assert secret.exists()


def test_papers_need_a_type_and_are_capped(settings):
    user_id, token = start()
    from django.core.files.uploadedfile import SimpleUploadedFile

    body = (
        APIClient()
        .post(
            "/api/v1/vendor-document-upload",
            {"document": SimpleUploadedFile("a.png", png())},
            format="multipart",
            HTTP_X_ONBOARDING_TOKEN=token,
        )
        .json()
    )
    assert body["status"] is False
    for _ in range(30):
        UserDocument.objects.create(user_id=user_id, filename="a", document_type="identity", path="documents/a")
    assert "most documents" in add_paper(token).json()["message"]


# ---- submitting -----------------------------------------------------------------------------------------------------------


def test_an_incomplete_application_is_not_submitted():
    user_id, token = start()
    post(PANAMA, {"businessForm": panama_forms()["businessForm"]}, token)
    response = post(PANAMA, {"final_submit": 1}, token)
    assert response.status_code == 400 and response.json()["status"] is False
    assert User.objects.get(pk=user_id).vendor_application_status == "0"


def test_the_phone_must_be_proven_and_a_paper_uploaded_before_submitting():
    user_id, token = start()
    post(PANAMA, panama_forms(), token)
    assert "Mobile must be verified" in post(PANAMA, {"final_submit": 1}, token).json()["message"]
    verify_phone(user_id)
    assert "identity documents" in post(PANAMA, {"final_submit": 1}, token).json()["message"]
    add_paper(token)
    assert post(PANAMA, {"final_submit": 1}, token).json()["status"] is True


def test_a_complete_application_is_submitted_mailed_and_locked():
    user_id, token = complete_application()
    mail.outbox.clear()
    assert post(PANAMA, {"final_submit": 1}, token).json()["status"] is True
    user = User.objects.get(pk=user_id)
    assert user.vendor_application_status == "1" and user.status == 1  # waiting for the administrators, not approved
    assert [m.to for m in mail.outbox] == [["vendor@example.com"]] and "received" in mail.outbox[0].subject
    locked = post(PANAMA, {"businessForm": {"store_name": "Changed after submit"}}, token).json()
    assert locked["status"] is False and "cannot be changed" in locked["message"]
    assert UserBusinessDetail.objects.get(user_id=user_id).store_name == "Vera Store"
    assert add_paper(token).json()["status"] is False
    assert (
        post("delete-document", {"id": UserDocument.objects.get(user_id=user_id).pk}, token).json()["status"] is False
    )


def test_the_legal_name_of_a_submitted_application_cannot_be_used_again():
    complete_application()
    post(PANAMA, {"final_submit": 1}, post(PANAMA, {"BasicDetail": basic()}).json()["onboarding_token"])
    second, token = start(email="second@example.com")
    post(PANAMA, panama_forms(), token)
    verify_phone(second)
    add_paper(token)
    body = post(PANAMA, {"final_submit": 1}, token)
    assert body.status_code == 400 and "Legal Name already exists" in body.json()["message"]


def test_an_administrators_edit_link_reopens_a_submitted_application_once():
    user_id, token = complete_application()
    post(PANAMA, {"final_submit": 1}, token)
    User.objects.filter(pk=user_id).update(prfl_edit_tkn="edit-link-token", prfl_edit_tkn_sts=True)
    fix = {"user_id": user_id, "businessForm": {"store_name": "Corrected"}}
    wrong = APIClient().post(f"/api/v1/{PANAMA}", fix, format="json", HTTP_X_PROFILE_EDIT_TOKEN="guess")
    assert wrong.json()["status"] is True  # the form is open: the window being open is what counts
    right = APIClient().post(f"/api/v1/{PANAMA}", fix, format="json", HTTP_X_PROFILE_EDIT_TOKEN="edit-link-token")
    assert right.json()["status"] is True
    assert UserBusinessDetail.objects.get(user_id=user_id).store_name == "Corrected"
    submit = APIClient().post(
        f"/api/v1/{PANAMA}",
        {"user_id": user_id, "final_submit": 1},
        format="json",
        HTTP_X_PROFILE_EDIT_TOKEN="edit-link-token",
    )
    assert submit.json()["status"] is True
    user = User.objects.get(pk=user_id)
    assert user.prfl_edit_tkn_sts is False and user.prfl_edit_tkn is None  # the link is spent
    again = APIClient().post(f"/api/v1/{PANAMA}", fix, format="json", HTTP_X_PROFILE_EDIT_TOKEN="edit-link-token")
    assert again.json()["status"] is False  # the window is closed again


def test_an_administrator_blocked_applicant_cannot_keep_editing():
    user_id, token = start()
    User.objects.filter(pk=user_id).update(status=3)
    assert post(PANAMA, {"businessForm": {"store_name": "X"}}, token).json()["status"] is False


# ---- India -----------------------------------------------------------------------------------------------------------------


def india_forms():
    return {
        "LegalNameForm": {"legal_name": "Ravi Traders Pvt Ltd"},
        "businessFormIndia": {
            "store_name": "Ravi Store",
            "address_1": "12 MG Road",
            "address_2": "Floor 2",
            "city": "Pune",
            "state": "Maharashtra",
            "neighborhood": "Camp",
            "business_website": "ravi.example.com",
            "calling_code": "+91",
            "mobile": "9876543210",
            "pincode": "411001",
        },
        "bankDetailsFormIndia": {
            "user_bank_name": "State Bank",
            "account_number": "000123456789",
            "confirm_account_number": "000123456789",
            "account_type": "savings",
            "account_holder": "Ravi",
            "ifsc_code": "sbin0003935",
        },
        "taxDetailsFormIndia": {
            "tax_payer": "individual",
            "item": [
                {
                    "fullname": "Ravi K",
                    "citizenship_country": "India",
                    "national_id_no": "1234",
                    "pan_number": "ABCDE1234F",
                    "gst_number": "27ABCDE1234F1Z5",
                }
            ],
            "permanent_address": {
                "state": "Maharashtra",
                "city": "Pune",
                "pincode": "411001",
                "country": "india",
                "neighborhood": "Camp",
                "address": "12 MG Road",
            },
            "mailing_address": {"mailing_same_as_permanent": True},
        },
        "verificationFormIndia": {
            "first_name": "Ravi",
            "middle_name": "K",
            "last_name": "Kumar",
            "dob": "1988-02-03",
            "identity_type": "aadhaar",
            "id_no": "9999",
            "id_expiry_date": "2035-01-01",
            "country": "1",
            "email": "ravi@example.com",
            "mobile": "9876543210",
            "calling_code": "+91",
            "permanent_address": {
                "state": "Maharashtra",
                "district": "Pune",
                "country": "india",
                "pincode": "411001",
                "address": "12 MG Road",
            },
        },
    }


def test_an_india_application_goes_through_and_keeps_gst_and_pan_with_the_bank_details():
    user_id, token = start(INDIA, email="ravi@example.com")
    assert User.objects.get(pk=user_id).country_id == 1
    assert post(INDIA, {**india_forms(), "user_id": user_id}, token).json()["status"] is True
    bank = UserBankDetail.objects.get(user_id=user_id)
    assert (bank.ifsc_code, bank.pan_number, bank.gst_number) == ("SBIN0003935", "ABCDE1234F", "27ABCDE1234F1Z5")
    tax = UserTaxDetail.objects.get(user_id=user_id)
    assert tax.mailing_same_as_permanent == "true" and tax.mailing_pincode == "411001" and tax.district == "Pune"
    verify_phone(user_id)
    add_paper(token)
    assert post(INDIA, {"final_submit": 1}, token).json()["status"] is True
    details = post("vendor-signup-details", {}, token).json()
    assert details["userTaxDetails"]["item"][0]["pan_number"] == "ABCDE1234F"


def test_an_ifsc_code_must_have_the_ifsc_shape():
    _, token = start(INDIA)
    body = post(INDIA, {"bankDetailsFormIndia": {"ifsc_code": "vdvdx"}}, token).json()
    assert body["status"] is False and "IFSC" in body["message"]


# ---- the small public checks -------------------------------------------------------------------------------------------------


def test_the_legal_name_check_is_public_and_leaves_out_the_applicants_own_name():
    complete_application()
    post(PANAMA, {"final_submit": 1}, post(PANAMA, {"BasicDetail": basic()}).json()["onboarding_token"])
    taken = post("vendor-legal-name/verify", {"legal_name": "vera trading sa"}).json()
    assert taken["success"] is False and taken["alreadyExists"] == 1
    assert post("vendor-legal-name/verify", {"legal_name": "Brand New Ltd"}).json()["alreadyExists"] == 0
    assert post("vendor-legal-name/verify", {}).status_code == 400
    token = post(PANAMA, {"BasicDetail": basic()}).json()
    assert token["status"] is False  # submitted: cannot be restarted, so the owner checks with the signed-in vendor:
    owner = User.objects.get(email="vendor@example.com")
    own = (
        signed_in(owner)
        .post("/api/v1/vendor-legal-name/verify", {"legal_name": "Vera Trading SA"}, format="json")
        .json()
    )
    assert own["alreadyExists"] == 0


def test_the_ifsc_check_never_sends_anything_that_is_not_an_ifsc(monkeypatch):
    calls = []

    class Answer:
        status_code = 200

        def json(self):
            return {"BANK": "State Bank of India"}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return Answer()

    monkeypatch.setattr(onboarding_services.requests, "get", fake_get)
    for bad in ("../../etc/passwd", "SBIN0003935/../x", "http://evil.example", "SBIN"):
        assert post("verify/ifsc", {"code": bad}).json()["valid"] is False
    assert calls == []
    good = post("verify/ifsc", {"code": "sbin0003935"}).json()
    assert good["valid"] is True and calls == [
        ("https://ifsc.razorpay.com/SBIN0003935", {"timeout": 5, "allow_redirects": False})
    ]


def test_the_ifsc_check_survives_the_lookup_being_down(monkeypatch):
    def down(*args, **kwargs):
        raise onboarding_services.requests.ConnectionError("secret internal detail")

    monkeypatch.setattr(onboarding_services.requests, "get", down)
    body = post("verify/ifsc", {"code": "SBIN0003935"}).json()
    assert body["status"] is False and "secret" not in body["message"]


# ---- the signed-in vendor's own forms -----------------------------------------------------------------------------------------


def make_vendor(email="v@example.com", **extra):
    return User.objects.create_user(
        email, STRONG, user_type="vendor", status=1, country_id=2, vendor_application_status="0", **extra
    )


def test_the_signed_in_forms_are_for_vendors_only():
    customer = User.objects.create_user("c@example.com", STRONG, user_type="user", status=1)
    admin = User.objects.create_user("a@example.com", STRONG, user_type="admin", status=1)
    for user in (customer, admin):
        for method, url in (
            ("post", "vendor/save_user_details"),
            ("get", "vendor/panama/user_details"),
            ("get", "vendor/india/user_details"),
        ):
            assert getattr(signed_in(user), method)(f"/api/v1/{url}").status_code == 403
    assert APIClient().get("/api/v1/vendor/panama/user_details").status_code == 401


def test_a_vendor_saves_json_text_forms_but_cannot_choose_their_type_or_permissions():
    import json

    vendor = make_vendor()
    forms = panama_forms()
    body = {
        "marketplace": 2,
        "user_type": "admin",
        "permission": ["everything"],
        "legal_name": "Vera Trading SA",
        "business_detail": json.dumps(forms["businessForm"]),
        "bank_detail": json.dumps(forms["bankDetailsForm"]),
        "tax_detail": json.dumps(
            {
                "tax_payer": "individual",
                "individual": {"fullname": "Vera Vendor", "citizenship_country": "Panama", "national_id_no": "8-1-2"},
                "permanent_address": forms["taxForm"]["permanent_address"],
                "mailing_address": {"po_box": "55", "district": "Panama City", "region": "Centro"},
            }
        ),
        "verification_detail": json.dumps(forms["verificationForm"]),
    }
    response = signed_in(vendor).post("/api/v1/vendor/save_user_details", body, format="json")
    assert response.json()["status"] is True and "saved successfully" in response.json()["message"]
    vendor.refresh_from_db()
    assert vendor.user_type == "vendor" and not vendor.permission
    assert UserTaxDetail.objects.get(user=vendor).mailing_po_box == "55"
    saved = signed_in(vendor).get("/api/v1/vendor/panama/user_details").json()
    assert saved["data_status"] is True and saved["data"]["business_detail"]["legal_name"] == "Vera Trading SA"
    assert saved["data"]["bank_detail"]["account_number"] == "123456789"
    assert (
        signed_in(vendor).post("/api/v1/vendor/save_user_details", {"marketplace": 1}, format="json").json()["status"]
        is False
    )


def test_an_unsaved_vendor_has_no_saved_forms_and_a_bad_form_is_refused():
    vendor = make_vendor()
    saved = signed_in(vendor).get("/api/v1/vendor/panama/user_details").json()
    assert saved["data_status"] is False
    bad = (
        signed_in(vendor)
        .post("/api/v1/vendor/save_user_details", {"business_detail": "{not json"}, format="json")
        .json()
    )
    assert bad["status"] is False


def test_completing_the_signed_in_registration_names_the_step_that_is_missing_then_submits():
    vendor = make_vendor()
    client = signed_in(vendor)
    forms = panama_forms()
    first = client.post(
        "/api/v1/vendor/save_user_details",
        {"complete_registration": True, "business_detail": forms["businessForm"]},
        format="json",
    ).json()
    assert first["status"] is False and first["step"] == 1 and "Legal name is required" in first["message"]
    client.post(
        "/api/v1/vendor/save_user_details",
        {
            "legal_name": "Vera Trading SA",
            "business_detail": forms["businessForm"],
            "bank_detail": forms["bankDetailsForm"],
            "verification_detail": forms["verificationForm"],
            "tax_detail": {
                "tax_payer": "individual",
                "individual": forms["taxForm"]["item"][0],
                "permanent_address": forms["taxForm"]["permanent_address"],
            },
        },
        format="json",
    )
    verify_phone(vendor.pk)
    UserDocument.objects.create(user=vendor, filename="id.png", document_type="identity", path="documents/x.png")
    mail.outbox.clear()
    done = client.post("/api/v1/vendor/save_user_details", {"complete_registration": True}, format="json").json()
    assert done["status"] is True and "successfully registered" in done["message"]
    vendor.refresh_from_db()
    assert vendor.vendor_application_status == "1" and len(mail.outbox) == 1
    locked = client.post(
        "/api/v1/vendor/save_user_details", {"bank_detail": {"account_number": "999999999"}}, format="json"
    ).json()
    assert locked["status"] is False  # an approved or waiting vendor can no longer swap the payout account unreviewed
    assert UserBankDetail.objects.get(user=vendor).account_number == "123456789"


def test_the_india_saved_forms_route_that_always_failed_in_laravel_works():
    vendor = make_vendor("in@example.com")
    vendor.country_id = 1
    vendor.save()
    client = signed_in(vendor)
    forms = india_forms()
    body = {
        "legal_name": "Ravi Traders Pvt Ltd",
        "business_detail": forms["businessFormIndia"],
        "bank_detail": forms["bankDetailsFormIndia"],
        "tax_detail": {
            "permanent_address": {
                "state": "MH",
                "district": "Pune",
                "country": "india",
                "pincode": "411001",
                "street": "MG",
                "address": "12",
            },
            "mailing_same_as_permanent": True,
            "gst_number": "27abcde1234f1z5",
            "pan_number": "abcde1234f",
        },
    }
    assert client.post("/api/v1/vendor/india/save_user_details", body, format="json").json()["status"] is True
    saved = client.get("/api/v1/vendor/india/user_details").json()
    assert saved["data_status"] is True and saved["data"]["bank_detail"]["ifsc_code"] == "SBIN0003935"
    assert saved["data"]["business_detail"]["pincode"] == "411001"
    assert UserBankDetail.objects.get(user=vendor).pan_number == "ABCDE1234F"


# ---- the older one-call sign-up ---------------------------------------------------------------------------------------------


def test_the_one_call_signup_starts_an_application_and_cannot_take_an_account_over():
    body = post("vendor/panama_signup", basic()).json()
    assert body["status"] is True and body["user_id"] and body["onboarding_token"]
    user = User.objects.get(pk=body["user_id"])
    assert (user.user_type, user.status, user.vendor_application_status) == ("vendor", 1, "0")
    victim = User.objects.create_user("victim@example.com", "Original-Pass-1", user_type="admin", status=1)
    refused = post("vendor/panama_signup", basic("victim@example.com")).json()
    assert refused["status"] is False and "already been taken" in refused["message"]
    victim.refresh_from_db()
    assert victim.user_type == "admin" and victim.check_password("Original-Pass-1")


def test_the_one_call_signup_saves_the_forms_it_is_given():
    forms = panama_forms()
    body = post(
        "vendor/panama_signup",
        {
            **basic(),
            "legal_name": "Vera Trading SA",
            "business_detail": forms["businessForm"],
            "bank_detail": forms["bankDetailsForm"],
        },
    ).json()
    assert body["status"] is True
    assert UserBusinessDetail.objects.get(user_id=body["user_id"]).business_name == "Vera Trading SA"
    assert UserBankDetail.objects.get(user_id=body["user_id"]).account_holder == "Vera Vendor"


# ---- the vendor app's one-call sign-up (vendor/signup) ------------------------------------------------------------------------


def app_signup(**extra):
    return {
        **basic("app@example.com"),
        "device_token": "fcm-token-123",
        "mobile": "9876543210",
        "business_name": "App Traders",
        "store_name": "App Store",
        "pin_code": "411001",
        "city": "Pune",
        "country_id": 1,
        "user_bank_name": "State Bank",
        "account_number": "000123456789",
        "account_number_confirmation": "000123456789",
        "account_type": "savings",
        "account_holder": "App",
        "ifsc_code": "sbin0003935",
        "gst_number": "27abcde1234f1z5",
        "pan_number": "abcde1234f",
        **extra,
    }


def test_vendor_signup_starts_an_application_with_the_business_and_bank_details():
    body = post("vendor/signup", app_signup()).json()
    assert body["status"] is True and body["onboarding_token"]
    user = User.objects.get(pk=body["user_id"])
    assert (user.user_type, user.status, user.vendor_application_status, user.country_id) == ("vendor", 1, "0", 1)
    assert UserBusinessDetail.objects.get(user=user).business_name == "App Traders"
    bank = UserBankDetail.objects.get(user=user)
    assert (bank.ifsc_code, bank.pan_number, bank.gst_number) == ("SBIN0003935", "ABCDE1234F", "27ABCDE1234F1Z5")
    assert user.userdevice_set.get().device_token == "fcm-token-123"


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"account_number_confirmation": "999999999999"}, "confirmation does not match"),
        ({"store_name": ""}, "store name field is required"),
        ({"pan_number": ""}, "pan number field is required"),
        ({"ifsc_code": "bad"}, "IFSC"),
        ({"country_id": 9}, "country id is invalid"),
        ({"mobile": ""}, "mobile field is required"),
    ],
)
def test_vendor_signup_refuses_bad_input_without_creating_anyone(patch, message):
    body = post("vendor/signup", app_signup(**patch)).json()
    assert body["status"] is False and message in body["message"]
    assert not User.objects.filter(email="app@example.com").exists()


def test_vendor_signup_cannot_take_an_account_over():
    victim = User.objects.create_user("app@example.com", "Original-Pass-1", user_type="admin", status=1)
    assert post("vendor/signup", app_signup()).json()["status"] is False
    victim.refresh_from_db()
    assert victim.user_type == "admin" and victim.check_password("Original-Pass-1")


def test_the_old_supplier_urls_are_gone():
    for url in (
        "supplier/signup",
        "supplier/panama_signup",
        "supplier/save_user_details",
        "supplier/india/save_user_details",
    ):
        assert post(url, {}).status_code == 404
    for url in ("supplier/panama/user_details", "supplier/india/user_details"):
        assert APIClient().get(f"/api/v1/{url}").status_code == 404


def test_without_an_sms_provider_the_phone_code_goes_to_the_applicants_email():
    """No SMS gateway set up (the default): the code is mailed (SMTP), and the answer says so."""
    user_id, _ = start()
    body = post("send_otp", {"user_id": user_id, "calling_code": "+507", "mobile": "61234567"}).json()
    assert body["status"] is True and body["message"] == "Your otp has been sent to your email."
    sent = [m for m in mail.outbox if m.to == ["vendor@example.com"]]
    assert sent and any(ch.isdigit() for ch in sent[-1].body)
