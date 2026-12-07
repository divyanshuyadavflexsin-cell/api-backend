import json
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language, State
from apps.vendors import store_services
from apps.vendors.models import (
    Store,
    StoreAddress,
    StoreBankDetail,
    StoreDocument,
    StoreGallery,
    StoreStaff,
    StoreTiming,
)

pytestmark = pytest.mark.django_db

URL = "/api/v1/store/"


@pytest.fixture(autouse=True)
def world(db, settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path
    india, panama = Country.objects.create(id=1, name="India"), Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)
    State.objects.create(id=1, name="Kerala", country=india)
    State.objects.create(id=49, name="Panamá", country=panama)


def make(user_type, email, role=None, first="A"):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=first, last_name="Z", country_id=1, role=role
    )


def api(who, country=None):
    client = APIClient()
    extra = {"HTTP_COUNTRY_ID": str(country)} if country else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", **extra)
    return client


def with_role(user_type, email, **modules):
    permission = [
        {
            "name": n,
            "is_checked": bool(modules.get(n)),
            "permission": [{"name": a, "is_checked": a in modules.get(n, [])} for a in acts],
        }
        for n, acts in OTHER_MODULES.items()
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return make(user_type, email, role=role.pk)


def identity_for(user, increment_id="11111111"):
    """India needs one identity paper before a store goes live; this is what an upload leaves behind."""
    return StoreDocument.objects.create(
        increment_id=increment_id,
        doc_type="Aadhar",
        image_name="id.png",
        dir_name="store_documents",
        uploaded_by=user.pk,
    )


def vendor(email="v@example.com", actions=("VIEW", "ADD", "EDIT", "DELETE")):
    person = with_role("vendor", email, Store=list(actions))
    identity_for(person)  # most tests make the India store "11111111"
    return person


HOURS = [{"day": "Monday", "status": "open", "from": "09:00", "to": "18:00"}, {"day": "Sunday", "status": "close"}]


def india_body(**over):
    body = {
        "increment_id": "11111111",
        "store_name": "Kalyan",
        "email": "k@example.com",
        "calling_code": "+91",
        "mobile": "9876543210",
        "city": "Kochi",
        "address_1": "MG Road",
        "address_2": "Near the temple",
        "ruc": "AAA-1",
        "website": "www.kalyan.in",
        "store_reg_id": "REG-77",
        "state_id": 1,
        "bank_address_1": "SBI Main",
        "bank_city": "Kochi",
        "bank_state_id": 1,
        "open_hours": HOURS,
        "bank_name": "SBI",
        "account_holder_name": "Kalyan",
        "account_number": "123",
        "account_type": "savings",
    }
    return {**body, **over}


def panama_body(**over):
    body = india_body(
        ruc="12-34",
        website="www.k.pa",
        latitude="8.98",
        longitude="-79.5",
        state_id=49,
        bank_state_id=49,
        address_line_1="Calle 50",
        township="Bella Vista",
        neighborhood="El Cangrejo",
        bank_address_2="Piso 2",
        bank_township="Bella Vista",
        bank_neighborhood="El Cangrejo",
    )
    return {**body, **over}


def png(name="pic.png"):
    out = BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, "PNG")
    return SimpleUploadedFile(name, out.getvalue(), content_type="image/png")


def upload(client, inc, kind, file=None):
    return client.post(
        URL + "upload-document",
        {"increment_id": inc, "document_type": kind, "document": file or png()},
        format="multipart",
    )


def attach_all_documents(client, inc):
    for kind in ("bank_or_credit", "license", "bill", "certificate"):
        assert upload(client, inc, kind).json()["status"] is True


# ---------------------------------------------------------------- create


def test_creating_an_india_store_saves_every_part_in_both_languages():
    boss = vendor()
    answer = api(boss).post(URL + "create", india_body(), format="json").json()
    assert answer["status"] is True and answer["message"] == "Store has been created successfully."
    store = Store.objects.get(pk=answer["store_id"])
    assert (store.created_by, store.status, store.country_id, store.increment_id) == (boss.pk, True, 1, "11111111")
    assert store.email == "k@example.com" and store.calling_code == "+91" and store.mobile == "9876543210"
    assert sorted(StoreAddress.objects.filter(store=store).values_list("language_id", "store_name", "city")) == [
        (1, "Kalyan", "Kochi"),
        (2, "Kalyan", "Kochi"),
    ]
    assert StoreBankDetail.objects.filter(store=store).count() == 2
    assert StoreTiming.objects.filter(store=store).count() == 4  # 2 days x 2 languages
    listed = api(boss).get(URL + "list").json()["records"]
    assert [(r["store_name"], r["status"]) for r in listed] == [("Kalyan", 1)]


def test_a_panama_store_needs_more_and_its_four_documents():
    boss = vendor()
    client = api(boss, country=2)
    thin = client.post(URL + "create", india_body(), format="json").json()
    assert thin == {"status": False, "message": "The store pin location field is required.", "code": 200}
    assert (
        client.post(URL + "create", panama_body(), format="json").json()["message"]
        == "Please upload Bank or Credit Card Statement."
    )
    attach_all_documents(client, "11111111")
    done = client.post(URL + "create", panama_body(), format="json").json()
    assert done["status"] is True
    store = Store.objects.get(pk=done["store_id"])
    assert store.country_id == 2 and StoreAddress.objects.get(store=store, language_id=1).state_id == 49
    record = client.get(URL + "list", {"store_id": store.pk}).json()["records"][0]
    assert all(
        len(record["documents"][k]) == 1
        for k in (
            "bank_account_statement_or_credit_card_statement",
            "business_license",
            "utility_bill",
            "certificate_of_public_registry",
        )
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"store_name": ""}, "The store name field is required."),
        ({"email": "nope"}, "The email must be a valid email address."),
        ({"mobile": ""}, "The mobile field is required."),
        ({"bank_name": ""}, "The bank name field is required."),
        ({"increment_id": ""}, "The increment id field is required."),
        ({"open_hours": []}, "The open hours field is required."),
        (
            {"open_hours": [{"day": "Funday", "status": "open"}]},
            "Each day of the open hours must be a different day of the week.",
        ),
        (
            {"open_hours": [{"day": "Monday"}, {"day": "monday"}]},
            "Each day of the open hours must be a different day of the week.",
        ),
        ({"open_hours": [{"day": "Monday", "status": "maybe"}]}, "The status of Monday must be open or close."),
        (
            {"open_hours": [{"day": "Monday", "status": "open", "from": "9am", "to": "5pm"}]},
            "The time of Monday must look like 09:30.",
        ),
        (
            {"open_hours": [{"day": "Monday", "status": "open", "from": "18:00", "to": "09:00"}]},
            "Monday must close after it opens.",
        ),
        ({"state_id": 999}, "The state is not valid."),
        ({"state_id": "x"}, "The state id must be a number."),
        ({"image_name": ["a.png"] * 6}, "A store can have up to 5 pictures."),
        ({"image_name": ["../etc/passwd"]}, "A store picture name is not valid."),
        ({"staff_id": "a,b"}, "The staff field must be a list of ids."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    got = api(vendor()).post(URL + "create", india_body(**change), format="json").json()
    assert got == {"status": False, "message": message, "code": 200}
    assert not Store.objects.exists()


def test_an_increment_id_belongs_to_one_store():
    client = api(vendor())
    assert client.post(URL + "create", india_body(), format="json").json()["status"] is True
    again = client.post(URL + "create", india_body(), format="json").json()
    assert again["message"] == "This increment id is already used."


def test_create_needs_the_add_permission():
    assert (
        api(vendor("a@example.com", ("VIEW", "EDIT"))).post(URL + "create", india_body(), format="json").status_code
        == 403
    )
    assert api(make("user", "c@example.com")).post(URL + "create", india_body(), format="json").status_code == 403
    assert APIClient().post(URL + "create", india_body(), format="json").status_code == 401


# ---------------------------------------------------------------- drafts


def test_a_draft_needs_only_the_increment_id_and_a_full_save_publishes_it():
    boss = vendor()
    client = api(boss)
    saved = client.post(URL + "add-in-draft", {"increment_id": "22222222", "store_name": "Half"}, format="json").json()
    assert saved["message"] == "Store has been added in draft successfully."
    store = Store.objects.get(pk=saved["store_id"])
    assert store.status is False
    assert (
        client.post(URL + "add-in-draft", {"store_name": "x"}, format="json").json()["message"]
        == "The increment id field is required."
    )
    # the same call again with the store id changes that draft, it does not make a second store
    client.post(
        URL + "add-in-draft",
        {"increment_id": "22222222", "store_id": store.pk, "store_name": "Half more"},
        format="json",
    )
    assert Store.objects.count() == 1 and StoreAddress.objects.get(store=store, language_id=1).store_name == "Half more"
    identity_for(boss, "22222222")
    # finishing it through update makes it live (Laravel kept it a draft)
    done = client.post(f"{URL}update/{store.pk}", india_body(increment_id="22222222"), format="json").json()
    assert done["message"] == "Store has been updated successfully."
    store.refresh_from_db()
    assert store.status is True


def test_a_draft_saved_on_a_live_store_does_not_take_it_offline():
    boss = vendor()
    client = api(boss)
    store_id = client.post(URL + "create", india_body(), format="json").json()["store_id"]
    client.post(
        URL + "add-in-draft",
        {"increment_id": "11111111", "store_id": store_id, "store_name": "Kalyan 2"},
        format="json",
    )
    store = Store.objects.get(pk=store_id)
    assert store.status is True and StoreAddress.objects.get(store=store, language_id=1).store_name == "Kalyan 2"
    only_add = api(vendor("add@example.com", ("ADD",)))
    assert (
        only_add.post(URL + "add-in-draft", {"increment_id": "33", "store_id": store_id}, format="json").status_code
        == 403
    )


# ---------------------------------------------------------------- update


def test_an_admin_fixing_a_store_does_not_become_its_owner():
    boss, admin = vendor(), make("admin", "admin@example.com")
    store_id = api(boss).post(URL + "create", india_body(), format="json").json()["store_id"]
    done = api(admin).post(f"{URL}update/{store_id}", india_body(store_name="Kalyan Jewellers"), format="json").json()
    assert done["status"] is True
    store = Store.objects.get(pk=store_id)
    assert store.created_by == boss.pk  # Laravel set it to the admin
    assert StoreAddress.objects.get(store=store, language_id=1).store_name == "Kalyan Jewellers"


def test_a_vendor_cannot_change_another_vendors_store_and_the_increment_id_stays():
    boss, other = vendor(), vendor("o@example.com")
    store_id = api(boss).post(URL + "create", india_body(), format="json").json()["store_id"]
    refused = api(other).post(f"{URL}update/{store_id}", india_body(), format="json").json()
    assert refused == {"status": False, "message": "Store not found", "code": 200}
    api(boss).post(f"{URL}update/{store_id}", india_body(increment_id="99999999"), format="json")
    assert Store.objects.get(pk=store_id).increment_id == "11111111"
    assert (
        api(vendor("v2@example.com", ("VIEW",)))
        .post(f"{URL}update/{store_id}", india_body(), format="json")
        .status_code
        == 403
    )


def test_a_store_stays_in_its_country_and_hours_are_updated_not_doubled():
    boss = vendor()
    store_id = api(boss).post(URL + "create", india_body(), format="json").json()["store_id"]
    again = india_body(open_hours=[{"day": "Monday", "status": "close"}])
    assert api(boss, country=2).post(f"{URL}update/{store_id}", again, format="json").json()["status"] is True
    store = Store.objects.get(pk=store_id)
    assert store.country_id == 1
    assert StoreTiming.objects.filter(store=store, day="Monday").count() == 2
    assert set(StoreTiming.objects.filter(store=store, day="Monday").values_list("status", flat=True)) == {"close"}


# ---------------------------------------------------------------- texts, pictures, staff


class Shout:
    def translate(self, text, source, target):
        return text if target == source else f"{target}:{text}"


def test_texts_are_translated_but_codes_and_numbers_are_not():
    from apps.vendors.store_input import parse_store_input

    boss = vendor()
    data = parse_store_input(india_body(), country_id=1, draft=False)
    store = store_services.save_store(user=boss, country_id=1, data=data, translator=Shout())
    assert StoreAddress.objects.get(store=store, language_id=1).store_name == "Kalyan"
    assert StoreAddress.objects.get(store=store, language_id=2).store_name == "es:Kalyan"
    bank = StoreBankDetail.objects.get(store=store, language_id=2)
    assert (bank.bank_name, bank.account_number, bank.account_type) == ("es:SBI", "123", "savings")
    assert set(StoreTiming.objects.filter(store=store).values_list("day", "status")) == {
        ("Monday", "open"),
        ("Sunday", "close"),
    }
    identity_for(boss, "55")
    broken = type("Broken", (), {"translate": lambda self, *a: (_ for _ in ()).throw(RuntimeError("down"))})()
    again = store_services.save_store(user=boss, country_id=1, data={**data, "increment_id": "55"}, translator=broken)
    assert (
        StoreAddress.objects.get(store=again, language_id=2).store_name == "Kalyan"
    )  # a failing translator loses nothing


def test_store_pictures_are_replaced_as_a_set_when_sent():
    client = api(vendor())
    store_id = client.post(
        URL + "create", india_body(image_name=["a.png", "b.png"], dir_name="store_documents"), format="json"
    ).json()["store_id"]
    assert list(StoreGallery.objects.filter(store_id=store_id).values_list("image_name", flat=True).order_by("id")) == [
        "a.png",
        "b.png",
    ]
    client.post(f"{URL}update/{store_id}", india_body(), format="json")  # not sent: left alone
    assert StoreGallery.objects.filter(store_id=store_id).count() == 2
    client.post(f"{URL}update/{store_id}", india_body(image_name=["c.png"]), format="json")
    assert list(StoreGallery.objects.filter(store_id=store_id).values_list("image_name", flat=True)) == ["c.png"]


def test_staff_are_assigned_replaced_and_checked():
    admin, boss, other = make("admin", "admin@example.com"), vendor(), vendor("o@example.com")
    mine, theirs = make("staff", "m@example.com"), make("staff", "t@example.com")
    for person, owner in ((mine, boss), (theirs, other)):
        StaffMember.objects.create(
            user=person, language_id=1, first_name="S", status=True, created_by=owner.pk, country_id=1
        )
    client = api(boss)
    store_id = client.post(URL + "create", india_body(staff_id=[mine.pk]), format="json").json()["store_id"]
    assert list(StoreStaff.objects.filter(store_id=store_id).values_list("user_id", flat=True)) == [mine.pk]
    bad = client.post(f"{URL}update/{store_id}", india_body(staff_id=[theirs.pk]), format="json").json()
    assert bad == {"status": False, "message": "One of the staff members is not valid.", "code": 200}
    client.post(f"{URL}update/{store_id}", india_body(), format="json")  # not sent: unchanged
    assert StoreStaff.objects.filter(store_id=store_id).count() == 1
    client.post(f"{URL}update/{store_id}", india_body(staff_id=[]), format="json")  # sent empty: cleared
    assert StoreStaff.objects.filter(store_id=store_id).count() == 0
    assert (
        api(admin).post(f"{URL}update/{store_id}", india_body(staff_id=[theirs.pk]), format="json").json()["status"]
        is True
    )


def test_the_staff_picker_lists_only_active_staff_the_user_may_pick():
    boss, other = vendor(), vendor("o@example.com")
    for email, owner, active in (
        ("a@example.com", boss, True),
        ("b@example.com", boss, False),
        ("c@example.com", other, True),
    ):
        person = make("staff", email, first=email[0])
        StaffMember.objects.create(
            user=person,
            language_id=1,
            first_name=email[0],
            status=active,
            created_by=owner.pk,
            country_id=1,
            employee_position_name="Cashier",
        )
    rows = api(boss).get("/api/v1/staff/list", {"is_limit": 0, "status": 1}).json()["records"]
    assert [(r["first_name"], r["employee_position_name"]) for r in rows] == [("a", "Cashier")]
    assert len(api(make("admin", "admin@example.com")).get("/api/v1/staff/list", {"status": 1}).json()["records"]) == 2
    assert api(with_role("vendor", "x@example.com", Product=["VIEW"])).get("/api/v1/staff/list").status_code == 403


def test_old_hours_with_bad_rows_show_only_the_good_ones():
    boss, admin = vendor(), make("admin", "admin@example.com")
    store = Store.objects.create(created_by=boss.pk, country_id=1, increment_id="77")
    rows = [
        (1, "Monday", "open"),
        (1, "Tuesday", "Open"),
        (2, "lunes", "abierto"),
        (2, "Monday", "cerca"),
        (2, "HTTP/1.0 200 OK", "{...}"),
    ]
    for lang, day, status in rows:
        StoreTiming.objects.create(store=store, language_id=lang, day=day, status=status)
    record = api(admin).get(URL + "list", {"store_id": store.pk}).json()["records"][0]
    assert [(h["day"], h["status"]) for h in record["open_hours"]] == [("Monday", "open"), ("Tuesday", "open")]


# ---------------------------------------------------------------- documents


def test_documents_are_checked_stored_listed_reordered_and_deleted():
    boss, other = vendor(), vendor("o@example.com")
    client = api(boss)
    first = upload(client, "5555", "license", png("My License.PNG")).json()
    assert first["status"] is True and first["document"]["doc_type"] == "license" and first["document"]["position"] == 0
    assert first["document"]["image_name"].endswith("_My_License.png") and first["url"].endswith(
        "/storage/store_documents/" + first["document"]["image_name"]
    )
    pdf = SimpleUploadedFile("paper.pdf", b"%PDF-1.4 hello", content_type="application/pdf")
    second = upload(client, "5555", "bill", pdf).json()
    assert second["document"]["position"] == 1
    listed = client.get(URL + "get-documents", {"increment_id": "5555"}).json()["documents"]
    assert sorted(listed) == ["bill", "license"] and listed["bill"][0]["url"]
    # reorder, then delete the first: the gap closes
    assert (
        client.post(
            URL + "reorder-documents",
            {
                "increment_id": "5555",
                "images": [
                    {"id": first["document"]["id"], "position": 1},
                    {"id": second["document"]["id"], "position": 0},
                ],
            },
            format="json",
        ).json()["status"]
        is True
    )
    assert StoreDocument.objects.get(pk=second["document"]["id"]).position == 0
    assert (
        client.post(URL + "delete-document", {"id": second["document"]["id"]}, format="json").json()["status"] is True
    )
    assert StoreDocument.objects.get(pk=first["document"]["id"]).position == 0
    assert StoreDocument.objects.get(pk=second["document"]["id"]).is_deleted is True
    # somebody else's open form: nothing to see, nothing to delete
    assert api(other).get(URL + "get-documents", {"increment_id": "5555"}).json()["documents"] == {}
    refused = api(other).post(URL + "delete-document", {"id": first["document"]["id"]}, format="json").json()
    assert refused == {"status": False, "message": "Document not found.", "code": 200}
    assert (
        api(other)
        .post(
            URL + "reorder-documents",
            {"increment_id": "5555", "images": [{"id": first["document"]["id"], "position": 0}]},
            format="json",
        )
        .json()["message"]
        == "Document not found."
    )
    assert (
        api(make("admin", "admin@example.com"))
        .get(URL + "get-documents", {"increment_id": "5555"})
        .json()["documents"]["license"]
    )


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("virus.exe", b"MZ", "Only JPG, PNG, TIFF and PDF files are allowed."),
        ("fake.pdf", b"<html>not a pdf", "The file is not a valid PDF file."),
        ("fake.png", b"not an image", "The file is not a valid image."),
        ("fake.docx", b"PK\x03\x04junk", "Only JPG, PNG, TIFF and PDF files are allowed."),
        ("fake.doc", b"\xd0\xcf\x11\xe0nothing", "Only JPG, PNG, TIFF and PDF files are allowed."),
        ("noext", b"x", "Only JPG, PNG, TIFF and PDF files are allowed."),
    ],
)
def test_a_file_is_judged_by_what_it_is_not_by_its_name(name, content, message):
    got = upload(api(vendor()), "6666", "bill", SimpleUploadedFile(name, content)).json()
    assert got["message"] == message
    assert got["status"] is False and not StoreDocument.objects.exclude(image_name="id.png").exists()


def test_a_file_over_10mb_is_refused_and_one_of_exactly_10mb_is_not():
    boss = vendor()
    big = SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024 - 4))  # 10MB + 1 byte
    got = upload(api(boss), "5555", "bill", big).json()
    assert got == {"status": False, "message": "The file must not exceed 10MB.", "code": 200}
    exact = SimpleUploadedFile("ok.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024 - 5))  # exactly 10MB
    assert upload(api(boss), "5555", "bill", exact).json()["status"] is True


def test_upload_refusals():
    boss, other = vendor(), vendor("o@example.com")
    client = api(boss)
    assert upload(client, "", "bill").json()["message"] == "The increment id field is required."
    assert upload(client, "7777", "passport").json()["message"] == "The document type is not valid."
    assert (
        client.post(
            URL + "upload-document", {"increment_id": "7777", "document_type": "bill"}, format="multipart"
        ).json()["message"]
        == "The document field is required."
    )
    identity_for(boss, "8888")
    api(boss).post(URL + "create", india_body(increment_id="8888"), format="json")
    assert upload(api(other), "8888", "bill").json()["message"] == "You cannot add files to this store."  # not theirs
    assert (
        api(vendor("n@example.com", ("VIEW",))).post(URL + "upload-document", {}, format="multipart").status_code == 403
    )
    assert client.get(URL + "get-documents").json()["message"] == "store_id or increment_id is required."
    assert client.get(URL + "get-documents", {"store_id": "999999"}).json()["message"] == "Store not found"


def test_a_word_file_is_not_a_store_document_even_a_real_one():
    import zipfile

    out = BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    client = api(vendor())
    for name, data in (("deed.docx", out.getvalue()), ("deed.doc", b"\xd0\xcf\x11\xe0" + b"0" * 50)):
        got = upload(client, "9999", "certificate", SimpleUploadedFile(name, data)).json()
        assert got["status"] is False and got["message"] == "Only JPG, PNG, TIFF and PDF files are allowed."
    assert not StoreDocument.objects.filter(image_name__endswith="deed.docx").exists()


# ---------------------------------------------------------------- India's own rules


def test_india_needs_an_identity_paper_a_registration_id_and_a_full_phone_number():
    boss = with_role("vendor", "ind@example.com", Store=["VIEW", "ADD", "EDIT", "DELETE"])  # no identity paper yet
    client = api(boss)
    create = lambda **over: client.post(URL + "create", india_body(**over), format="json").json()["message"]  # noqa: E731
    assert create() == "Please upload Store Document."
    assert upload(client, "11111111", "Voter card").json()["status"] is True  # one of the two identity kinds
    assert create(store_reg_id="") == "The store registration id field is required."
    assert create(mobile="12345") == "The mobile number is too short."
    assert create(address_2="") == "The address line 2 field is required."
    assert create(state_id=None) == "The state field is required."
    assert create(bank_city="") == "The bank city field is required."
    assert create() == "Store has been created successfully."
    store = Store.objects.get()
    assert store.store_reg_id == "REG-77"


def test_panama_asks_for_its_own_extra_fields_and_a_shorter_phone_number():
    client = api(vendor(), country=2)
    attach_all_documents(client, "11111111")
    short_ok = panama_body(mobile="5551234")  # 7 digits is enough in Panama
    for field, message in (
        ("township", "The township field is required."),
        ("neighborhood", "The neighborhood field is required."),
        ("address_2", "The address line 2 field is required."),
        ("bank_township", "The bank township field is required."),
        ("bank_address_1", "The bank address line 1 field is required."),
    ):
        got = client.post(URL + "create", {**short_ok, field: ""}, format="json").json()
        assert got["message"] == message, field
    assert client.post(URL + "create", short_ok, format="json").json()["status"] is True


def test_identity_papers_old_and_new_and_the_bank_name_show_in_the_store_record():
    from apps.locations.models import Bank

    admin, boss = make("admin", "admin@example.com"), vendor("b@example.com")
    sbi = Bank.objects.create(country_id=1, name="State Bank of India")
    store = Store.objects.create(created_by=boss.pk, country_id=1, increment_id="IN-1", store_reg_id="R1")
    StoreBankDetail.objects.create(store=store, language_id=1, bank_name=str(sbi.pk), account_type="2")
    # the old data kept the identity paper under the store's own id, with a spelling of its own
    StoreDocument.objects.create(
        store=store, doc_type="voter card", image_name="old_voter.pdf", dir_name="store_documents"
    )
    StoreDocument.objects.create(increment_id="IN-1", doc_type="Aadhar", image_name="new_aadhar.png")
    StoreDocument.objects.create(increment_id="IN-1", doc_type="Aadhar", image_name="gone.png", is_deleted=True)
    record = api(admin).get(URL + "list", {"store_id": store.pk}).json()["records"][0]
    assert sorted(d["image_name"] for d in record["documents"]["identity"]) == ["new_aadhar.png", "old_voter.pdf"]
    assert (
        record["bank_details"]["bank_name"] == str(sbi.pk)
        and record["bank_details"]["bank_name_label"] == "State Bank of India"
    )
    assert record["store_reg_id"] == "R1"


def test_identity_papers_and_tiff_pictures_can_be_uploaded_but_other_kinds_cannot():
    out = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(out, "TIFF")
    tiff = SimpleUploadedFile("scan.TIF", out.getvalue())
    client = api(vendor())
    got = upload(client, "6060", "Aadhar", tiff).json()
    assert (
        got["status"] is True
        and got["document"]["image_name"].endswith("_scan.tif")
        and got["document"]["doc_type"] == "Aadhar"
    )
    assert upload(client, "6060", "passport").json()["message"] == "The document type is not valid."
