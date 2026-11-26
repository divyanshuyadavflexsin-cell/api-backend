import json
import re
from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.models import AccessToken
from apps.authn.tokens import issue_token
from apps.locations.models import Address, Country, Language, State

pytestmark = pytest.mark.django_db

ALL = ["VIEW", "ADD", "EDIT", "DELETE"]
URL = "/api/v1/"


@pytest.fixture(autouse=True)
def world(db):
    india = Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)
    State.objects.create(id=7, name="Kerala", country=india)


def make(user_type, email, role=None, country=1, first="A", **extra):
    return User.objects.create(
        email=email,
        user_type=user_type,
        status=1,
        first_name=first,
        last_name="Z",
        country_id=country,
        role=role,
        **extra,
    )


def api(who, country=None):
    client = APIClient()
    extra = {"HTTP_COUNTRY_ID": str(country)} if country else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", **extra)
    return client


def with_module(user_type, email, actions=ALL):
    """A user whose role holds the old "User Management" module."""
    permission = [
        {
            "name": "User Management",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return make(user_type, email, role=role.pk)


def customer(email, first="Cam", country=1, active=True, **extra):
    person = make(
        "user", email, country=country, first=first, gender="female", mobile="9876543210", calling_code="+91", **extra
    )
    User.objects.filter(pk=person.pk).update(status=1 if active else 0)
    return person


def address_of(person, **over):
    values = dict(
        user=person,
        language_id=1,
        country_id=1,
        address="1 Main Rd",
        city="Kochi",
        state_id=7,
        is_default=True,
        mobile="1",
    )
    values.update(over)
    return Address.objects.create(**values)


NAMES = lambda r: [m["first_name"] for m in r.json()["records"]]  # noqa: E731


def test_the_customer_list_has_real_totals_the_default_address_and_nothing_secret():
    admin = make("admin", "admin@example.com")
    for first in ("Ann", "Ben", "Cat"):
        c = customer(f"{first}@example.com", first=first)
        address_of(c)
    address_of(User.objects.get(email="Ann@example.com"), address="Old", is_default=False, city="Old city")
    customer("off@example.com", first="Off", active=False)
    gone = customer("gone@example.com", first="Gone")
    User.objects.filter(pk=gone.pk).update(is_deleted=True)
    customer("pan@example.com", first="Pan", country=2)
    make("supplier", "v@example.com", first="Vendor")
    make("staff", "s@example.com", first="Staffer")
    client = api(admin)
    page = client.get(
        URL + "users", {"user_type": "user", "per_page": 2, "orderby": "first_name", "orderto": "asc"}
    ).json()
    assert [m["first_name"] for m in page["records"]] == ["Ann", "Ben"]
    assert page["paginate"] == [{"total_records": 4, "current_page_records": 2}]  # Laravel counted this page only
    ann = page["records"][0]
    assert (ann["city"], ann["address"], ann["state"], ann["country"], ann["status"]) == (
        "Kochi",
        "1 Main Rd",
        "Kerala",
        "India",
        1,
    )
    assert ann["email"] == "Ann@example.com" and ann["mobile"] == "9876543210"
    assert "password" not in json.dumps(page).lower() and "token" not in json.dumps(page).lower()
    assert NAMES(client.get(URL + "users", {"keyword": "ben@"})) == ["Ben"]
    assert NAMES(client.get(URL + "users", {"alphabetic_search": "C"})) == ["Cat"]
    assert NAMES(client.get(URL + "users", {"status": 0})) == ["Off"]
    assert NAMES(api(admin, country=2).get(URL + "users")) == ["Pan"]
    assert sorted(NAMES(client.get(URL + "users/user", {"per_page": 50}))) == ["Ann", "Ben", "Cat", "Off"]
    assert client.get(URL + "users", {"user_type": "supplier"}).json() == {
        "status": False,
        "message": "Only customers are listed here.",
        "code": 200,
    }
    assert client.get(URL + "users", {"orderby": "password;--"}).json()["status"] is True


def test_only_an_admin_or_sub_admin_with_the_permission_sees_customers():
    customer("c@example.com")
    sub = with_module("sub_admin", "sub@example.com")
    vendor = with_module("supplier", "v@example.com")
    assert len(api(sub).get(URL + "users").json()["records"]) == 1
    assert api(vendor).get(URL + "users").json()["records"] == []  # a vendor never sees everyone's details
    assert api(make("supplier", "nop@example.com")).get(URL + "users").status_code == 403
    assert api(make("user", "c2@example.com")).get(URL + "users").status_code == 403
    assert APIClient().get(URL + "users").status_code == 401


def test_updating_a_customer_changes_the_profile_and_the_default_address_and_keeps_the_email_until_it_is_confirmed(
    mailoutbox,
):
    admin = make("admin", "admin@example.com")
    person = customer("c@example.com", first="Cam")
    home, other = address_of(person), address_of(person, address="Other", is_default=False)
    body = {
        "first_name": "Camille",
        "last_name": "Dupont",
        "email": "hijack@example.com",
        "status": 1,
        "mobile": "9876500000",
        "calling_code": "+91",
        "dob": "1992-03-04",
        "gender": "female",
        "city": "Delhi",
        "state_id": 7,
        "zip_code": "110001",
        "address_1": "Flat 4",
    }
    done = api(admin).post(URL + f"user/update/{person.pk}", body, format="json").json()
    assert done["status"] is True and done["change_email"] is True and done["user_id"] == person.pk
    assert [m.to for m in mailoutbox] == [["hijack@example.com"]]  # the code goes to the NEW address
    person.refresh_from_db()
    assert (person.first_name, person.mobile, person.dob, person.email) == (
        "Camille",
        "9876500000",
        date(1992, 3, 4),
        "c@example.com",
    )
    home.refresh_from_db()
    other.refresh_from_db()
    assert (home.city, home.zip_code, home.address_1, home.state_name, home.full_name) == (
        "Delhi",
        "110001",
        "Flat 4",
        "Kerala",
        "Camille Dupont",
    )
    assert (other.city, other.address) == ("Kochi", "Other")  # only the default address is touched
    assert NAMES(api(admin).get(URL + f"user/update/{person.pk}")) == ["Camille"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first_name": ""}, "The first name field is required."),
        ({"last_name": ""}, "The last name field is required."),
        ({"mobile": ""}, "The mobile field is required."),
        ({"mobile": "12345"}, "The mobile must be between 8 and 12 digits."),
        ({"mobile": "98765abc43"}, "The mobile must be between 8 and 12 digits."),
        ({"dob": ""}, "The dob field is required."),
        ({"dob": "04-03-1992"}, "The dob does not match the format Y-m-d."),
        ({"dob": "2999-01-01"}, "The dob must be a date before today."),
        ({"status": ""}, "The status field is required."),
        ({"gender": "robot"}, "The gender is not valid."),
        ({"state_id": 999}, "The state is not valid."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    admin = make("admin", "admin@example.com")
    person = customer("c@example.com")
    address_of(person)
    body = {
        "first_name": "A",
        "last_name": "B",
        "status": 1,
        "mobile": "9876543210",
        "dob": "1990-01-01",
        "state_id": 7,
        "city": "X",
    }
    got = api(admin).post(URL + f"user/update/{person.pk}", {**body, **change}, format="json").json()
    assert got == {"status": False, "message": message, "code": 200}
    person.refresh_from_db()
    assert person.first_name == "Cam"


def test_switching_a_customer_off_signs_them_out_and_back_on_lets_them_in():
    admin = make("admin", "admin@example.com")
    person = customer("c@example.com")
    issue_token(person)
    client = api(admin)
    assert (
        client.post(URL + "user/status/update", {"user_id": person.pk, "status": 0}, format="json").json()["status"]
        is True
    )
    person.refresh_from_db()
    assert person.status == 0 and AccessToken.objects.filter(user=person, revoked_at__isnull=True).count() == 0
    assert (
        client.post(URL + "user/status/update", {"user_id": person.pk, "status": 1}, format="json").json()["message"]
        == "Status has been updated successfully."
    )
    person.refresh_from_db()
    assert person.status == 1
    assert (
        client.post(URL + "user/status/update", {"status": 1}, format="json").json()["message"]
        == "The user id field is required."
    )
    assert (
        client.post(URL + "user/status/update", {"user_id": person.pk}, format="json").json()["message"]
        == "The status field is required."
    )


def test_nobody_changes_switches_off_or_deletes_an_admin_a_vendor_or_staff_through_the_customer_calls():
    """Laravel `user/delete/{id}`, `user/status/update` and `user/update/{id}` worked on any user id."""
    admin, sub = make("admin", "admin@example.com"), with_module("sub_admin", "sub@example.com")
    others = [
        make("admin", "a2@example.com", first="Target"),
        make("supplier", "v@example.com", first="Target"),
        make("staff", "s@example.com", first="Target"),
        sub,
    ]
    User.objects.filter(pk=sub.pk).update(first_name="Target")
    body = {"first_name": "A", "last_name": "B", "status": 0, "mobile": "9876543210", "dob": "1990-01-01"}
    for target in others:
        assert api(admin).delete(URL + f"user/delete/{target.pk}").json() == {
            "status": False,
            "message": "User not found",
            "code": 200,
        }
        assert (
            api(admin)
            .post(URL + "user/status/update", {"user_id": target.pk, "status": 0}, format="json")
            .json()["message"]
            == "User not found"
        )
        assert (
            api(admin).post(URL + f"user/update/{target.pk}", body, format="json").json()["message"] == "User not found"
        )
        target.refresh_from_db()
        assert (target.is_deleted, target.status, target.first_name) == (False, 1, "Target")


def test_delete_removes_a_customer_and_signs_them_out():
    admin = make("admin", "admin@example.com")
    person, pan = customer("c@example.com"), customer("p@example.com", country=2)
    token, _ = issue_token(person)
    assert (
        api(admin, country=2).delete(URL + f"user/delete/{person.pk}").json()["message"] == "User not found"
    )  # other country
    done = api(admin).delete(URL + f"user/delete/{person.pk}").json()
    assert done == {"status": True, "message": "User has been delete successfully.", "code": 200}
    person.refresh_from_db()
    assert person.is_deleted
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get(URL + "users").status_code in (401, 403)
    assert api(admin).delete(URL + f"user/delete/{person.pk}").json()["message"] == "User not found"
    assert (
        api(with_module("sub_admin", "v@example.com", ("VIEW",))).delete(URL + f"user/delete/{pan.pk}").status_code
        == 403
    )
    assert not User.objects.get(pk=pan.pk).is_deleted


def sent_code(mailoutbox):
    return re.search(r"code to change your email is (\d{6})", mailoutbox[-1].body).group(1)


def test_the_email_changes_only_with_the_code_sent_to_that_address(mailoutbox):
    admin = make("admin", "admin@example.com")
    person = customer("c@example.com", first="Cam")
    api(person)  # the customer is signed in
    base = {"first_name": "Cam", "last_name": "Z", "status": 1, "mobile": "9876500000", "dob": "1992-03-04"}
    api(admin).post(URL + f"user/update/{person.pk}", base | {"email": "new@example.com"}, format="json")
    code = sent_code(mailoutbox)
    confirm = lambda **kw: api(admin).post(URL + "user/verify/otp", {"id": person.pk} | kw, format="json").json()  # noqa: E731
    # the code is tied to the address it was sent to
    assert confirm(email="other@example.com", otp=code)["status"] is False
    assert confirm(email="new@example.com", otp="000000")["status"] is False
    person.refresh_from_db()
    assert person.email == "c@example.com"
    assert confirm(email="NEW@example.com", otp=code)["status"] is True
    person.refresh_from_db()
    assert person.email == "new@example.com"
    assert [m.to for m in mailoutbox][-1] == ["c@example.com"]  # the old address is told
    assert confirm(email="new@example.com", otp=code)["status"] is False  # works once
    assert not AccessToken.objects.filter(user=person, revoked_at__isnull=True).exists()  # sessions ended


def test_wrong_codes_burn_the_code_and_a_taken_email_is_refused_before_anything_is_saved(mailoutbox):
    admin = make("admin", "admin@example.com")
    person = customer("c@example.com", first="Cam")
    customer("taken@example.com", first="Tom")
    base = {"first_name": "Changed", "last_name": "Z", "status": 1, "mobile": "9876500000", "dob": "1992-03-04"}
    refused = api(admin).post(URL + f"user/update/{person.pk}", base | {"email": "Taken@example.com"}, format="json")
    assert refused.json() == {"status": False, "message": "This mail is already Taken.", "code": 200}
    person.refresh_from_db()
    assert person.first_name == "Cam" and mailoutbox == []  # the form was not half saved
    api(admin).post(URL + "user/send/otp", {"id": person.pk, "email": "new@example.com"}, format="json")
    code = sent_code(mailoutbox)
    for _ in range(5):
        api(admin).post(
            URL + "user/verify/otp", {"id": person.pk, "email": "new@example.com", "otp": "1"}, format="json"
        )
    late = api(admin).post(
        URL + "user/verify/otp", {"id": person.pk, "email": "new@example.com", "otp": code}, format="json"
    )
    assert late.json()["status"] is False


def test_only_staff_with_edit_permission_can_change_a_customers_email(mailoutbox):
    person = customer("c@example.com", first="Cam")
    viewer = with_module("sub_admin", "view@example.com", ["VIEW"])
    other_country = customer("p@example.com", first="Pan", country=2)
    body = {"id": person.pk, "email": "new@example.com"}
    assert api(viewer).post(URL + "user/send/otp", body, format="json").status_code == 403
    admin = make("admin", "admin@example.com")
    assert (
        api(admin).post(URL + "user/send/otp", body | {"id": other_country.pk}, format="json").json()["status"] is False
    )
    assert (
        api(admin).post(URL + "user/send/otp", body | {"email": "c@example.com"}, format="json").json()["status"]
        is False
    )
    assert APIClient().post(URL + "user/verify/otp", body, format="json").status_code == 401
    assert mailoutbox == []
