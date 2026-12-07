import pytest
from rest_framework.test import APIClient

from apps.accounts.models import StaffMember, Subadmin, User
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db

URL = "/api/v1/account/profile"


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)


def make(user_type, email, first="Old", last="Name"):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=first, last_name=last, country_id=1
    )


def post(who, body):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID="1")
    return client.post(URL, body, format="json")


def refused(response):
    return response.status_code in (401, 403) or response.json().get("status") is False


def test_an_admin_changes_their_own_name_and_picture():
    admin = make("admin", "a@example.com")
    response = post(admin, {"first_name": "New", "last_name": "Person", "image_name": "me.png", "dir_name": "uploads"})
    assert response.status_code == 200, response.content
    admin.refresh_from_db()
    assert (admin.first_name, admin.last_name, admin.image_name) == ("New", "Person", "me.png")
    assert response.json()["profile"]["profile_image"]


def test_only_the_signed_in_person_changes_and_nobody_else():
    admin, other = make("admin", "a@example.com"), make("admin", "b@example.com")
    post(admin, {"first_name": "New", "last_name": "Person", "user_id": other.pk, "id": other.pk})
    other.refresh_from_db()
    assert (other.first_name, other.last_name) == ("Old", "Name")


def test_a_vendor_changes_the_picture_but_not_the_name():
    vendor = make("vendor", "v@example.com", "Legal", "Name")
    assert refused(post(vendor, {"first_name": "Other", "last_name": "Name"}))
    ok = post(vendor, {"first_name": "Legal", "last_name": "Name", "image_name": "v.png", "dir_name": "uploads"})
    assert ok.status_code == 200, ok.content
    vendor.refresh_from_db()
    assert (vendor.first_name, vendor.last_name, vendor.image_name) == ("Legal", "Name", "v.png")


def test_a_vendor_may_send_only_a_picture():
    vendor = make("vendor", "v@example.com", "Legal", "Name")
    assert post(vendor, {"image_name": "v.png", "dir_name": "uploads"}).status_code == 200
    vendor.refresh_from_db()
    assert vendor.first_name == "Legal"


def test_staff_rows_follow_in_both_languages():
    staff = make("staff", "s@example.com")
    for pk in (1, 2):
        StaffMember.objects.create(user=staff, language_id=pk, first_name="Old", last_name="Name")
    response = post(
        staff, {"first_name": "Nueva", "last_name": "Persona", "image_name": "s.png", "dir_name": "uploads"}
    )
    assert response.status_code == 200 and response.json()["status"]
    rows = StaffMember.objects.filter(user=staff)
    assert rows.count() == 2
    assert {r.image_name for r in rows} == {"s.png"}
    assert all(r.first_name for r in rows)


def test_sub_admin_rows_follow_in_both_languages():
    sub = make("sub_admin", "sa@example.com")
    for pk in (1, 2):
        Subadmin.objects.create(user=sub, language_id=pk, first_name="Old", last_name="Name")
    assert post(sub, {"first_name": "Nueva", "last_name": "Persona"}).status_code == 200
    assert Subadmin.objects.filter(user=sub, first_name="Old").count() == 0


@pytest.mark.parametrize(
    "body",
    [
        {"first_name": "", "last_name": "X"},
        {"first_name": "X", "last_name": ""},
        {"first_name": "x" * 256, "last_name": "X"},
    ],
)
def test_names_are_required_and_limited(body):
    assert refused(post(make("admin", "a@example.com"), body))


@pytest.mark.parametrize(
    "image,directory",
    [
        ("../../etc/passwd", "uploads"),
        ("a/b.png", "uploads"),
        ("https://evil.example/x.png", "uploads"),
        ("me.png", "../secret"),
        ("me.png", ""),
    ],
)
def test_a_picture_is_never_a_path_or_a_link(image, directory):
    admin = make("admin", "a@example.com")
    assert post(admin, {"first_name": "N", "last_name": "P", "image_name": image, "dir_name": directory})
    admin.refresh_from_db()
    assert admin.image_name is None


def test_a_customer_and_a_signed_out_caller_are_refused():
    assert post(make("user", "u@example.com"), {"first_name": "N", "last_name": "P"}).status_code in (401, 403)
    assert APIClient().post(URL, {"first_name": "N", "last_name": "P"}, format="json").status_code in (401, 403)
