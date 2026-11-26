import json
import re

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, Subadmin, User
from apps.authn.models import AccessToken
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db

ALL = ["VIEW", "ADD", "EDIT", "DELETE"]
URL = "/api/v1/"


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)


def make(user_type, email, role=None, country=1, first="A"):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=first, last_name="Z", country_id=country, role=role
    )


def api(who, country=None):
    client = APIClient()
    extra = {"HTTP_COUNTRY_ID": str(country)} if country else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", **extra)
    return client


def sub_admin_role(owner, name="SA", actions=ALL):
    """A role that holds the old "Sub Admin" module (new roles cannot be given it; old ones in the data have it)."""
    permission = [
        {"name": "Sub Admin", "is_checked": True, "permission": [{"name": a, "is_checked": a in actions} for a in ALL]}
    ]
    return Role.objects.create(name=name, guard_name=str(owner.pk), country_id=1, permission=json.dumps(permission))


def powered(email="boss@example.com", actions=ALL, country=1):
    """A sub admin who may manage sub admins (an admin always may)."""
    return make(
        "sub_admin",
        email,
        role=sub_admin_role(make("admin", f"x-{email}"), "power-" + email, actions).pk,
        country=country,
    )


def given_role(owner, name="Manager", country=1):
    return Role.objects.create(name=name, guard_name=str(owner.pk), country_id=country, permission="[]")


def sub_admin_of(owner, email, first="Sam", finished=True, active=True, country=1, role=None):
    person = make("sub_admin", email, role=role, country=country, first=first)
    User.objects.filter(pk=person.pk).update(status=1 if active else 0)
    for lang in (1, 2):
        Subadmin.objects.create(
            user=person,
            language_id=lang,
            first_name=first,
            last_name="Q",
            created_by=owner.pk,
            subadmin_status=finished,
            employee_position=str(role) if role else None,
            employee_position_name="Manager",
            image_name="me.png",
            dir_name="uploads",
        )
    return person


def body(role, **over):
    data = {
        "first_name": "Wendy",
        "last_name": "Wu",
        "email": "wendy@example.com",
        "image_name": "w.png",
        "dir_name": "uploads",
        "calling_code": "+507",
        "mobile": "65551234",
        "employee_position": role.pk,
        "employee_position_name": "Manager",
        "dob": "1990-04-02",
        "gender": "female",
        "status": 1,
        "ID_type": "passport",
        "ID_number": "P123",
        "country": "Panama",
        "state": "Panamá",
        "city": "Panamá",
        "township": "Ancón",
        "neighborhood": "Albrook",
        "address_1": "Calle 1",
        "address_2": "Piso 2",
    }
    return {**data, **over}


NAMES = lambda r: [m["first_name"] for m in r.json()["records"]]  # noqa: E731


def test_the_list_has_real_totals_and_flags():
    admin = make("admin", "admin@example.com")
    sub_admin_of(admin, "me@example.com", first="Me")
    role = given_role(admin)
    for first in ("Ann", "Ben", "Cat"):
        sub_admin_of(admin, f"{first}@example.com", first=first, role=role.pk)
    sub_admin_of(admin, "draft@example.com", first="Draft", finished=False)
    sub_admin_of(admin, "off@example.com", first="Off", active=False)
    gone = sub_admin_of(admin, "gone@example.com", first="Gone")
    User.objects.filter(pk=gone.pk).update(is_deleted=True)
    sub_admin_of(admin, "pan@example.com", first="Pan", country=2)
    page = api(admin).get(URL + "subadmin/list", {"per_page": 2, "orderby": "first_name", "orderto": "asc"}).json()
    assert [m["first_name"] for m in page["records"]] == ["Ann", "Ben"]
    assert page["paginate"] == [{"total_records": 6, "current_page_records": 2}]  # Me, Ann, Ben, Cat, Draft, Off
    first = page["records"][0]
    assert (first["role_name"], first["status"], first["subadmin_status"], first["email"]) == (
        "Manager",
        1,
        1,
        "Ann@example.com",
    )
    assert first["image_url"].endswith("/images/uploads/me.png") and "ID_type" in first and "township" in first
    everyone = api(admin).get(URL + "subadmin/list", {"per_page": 50}).json()["records"]
    flags = {m["first_name"]: (m["status"], m["subadmin_status"]) for m in everyone}
    assert flags["Draft"] == (1, 0) and flags["Off"] == (0, 1) and flags["Ann"] == (1, 1)
    assert NAMES(api(admin).get(URL + "subadmin/list", {"keyword": "ben@"})) == ["Ben"]
    assert NAMES(api(admin).get(URL + "subadmin/list", {"alphabetic_search": "C"})) == ["Cat"]
    assert NAMES(api(admin, country=2).get(URL + "subadmin/list")) == ["Pan"]
    one = api(admin).get(URL + "subadmin/list", {"id": User.objects.get(email="Cat@example.com").pk})
    assert NAMES(one) == ["Cat"]


def test_a_sub_admin_is_not_in_their_own_list_and_access_needs_the_permission():
    admin = make("admin", "admin@example.com")
    boss = powered()
    other = sub_admin_of(admin, "o@example.com", first="Other")
    names = NAMES(api(boss).get(URL + "subadmin/list", {"per_page": 50}))
    assert "Other" in names and boss.email not in names
    assert api(make("supplier", "v@example.com")).get(URL + "subadmin/list").status_code == 403
    assert api(make("user", "c@example.com")).get(URL + "subadmin/list").status_code == 403
    assert APIClient().get(URL + "subadmin/list").status_code == 401
    assert other.pk


def test_creating_a_sub_admin_sends_no_password_and_checks_the_form(mailoutbox):
    admin = make("admin", "admin@example.com")
    role = given_role(admin)
    done = api(admin).post(URL + "subadmin/create", body(role), format="json").json()
    assert done["status"] is True and "mail has been sent" in done["message"]
    person = User.objects.get(email="wendy@example.com")
    assert (person.user_type, person.role, person.status, person.country_id) == ("sub_admin", role.pk, 1, 1)
    assert not person.has_usable_password()  # Laravel mailed a six digit rand() password
    rows = Subadmin.objects.filter(user=person).order_by("language_id")
    assert [(r.first_name, r.ID_type, r.state, r.subadmin_status, r.created_by) for r in rows] == [
        ("Wendy", "passport", "Panamá", True, admin.pk)
    ] * 2
    assert (
        len(mailoutbox) == 1
        and "sub admin account" in mailoutbox[0].body
        and not re.search(r"\b\d{6}\b", mailoutbox[0].body)
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first_name": ""}, "The first name field is required."),
        ({"email": "nope"}, "The email must be a valid email address."),
        ({"dob": "2999-01-01"}, "The dob must be a date before today."),
        ({"gender": "robot"}, "The gender is not valid."),
        ({"ID_number": ""}, "The ID number field is required."),
        ({"ID_type": ""}, "The ID type field is required."),
        ({"ID_type": "library card"}, "The ID type is not valid."),
        ({"country": ""}, "The country field is required."),
        ({"state": ""}, "The state field is required."),
        ({"township": ""}, "The township field is required."),
        ({"neighborhood": ""}, "The neighborhood field is required."),
        ({"city": ""}, "The city field is required."),
        ({"address_1": ""}, "The address 1 field is required."),
        ({"address_2": ""}, "The address 2 field is required."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    admin = make("admin", "admin@example.com")
    got = api(admin).post(URL + "subadmin/create", body(given_role(admin), **change), format="json").json()
    assert got == {"status": False, "message": message, "code": 200}
    assert not User.objects.filter(user_type="sub_admin").exists()


def test_a_country_other_than_panama_does_not_need_a_township():
    admin = make("admin", "admin@example.com")
    got = (
        api(admin)
        .post(
            URL + "subadmin/create",
            body(given_role(admin), country="India", township="", neighborhood=""),
            format="json",
        )
        .json()
    )
    assert got["status"] is True


def test_the_email_is_used_once_and_only_the_roles_the_user_may_hand_out_are_allowed():
    admin, boss, other = make("admin", "admin@example.com"), powered(), powered("o@example.com")
    mine, theirs = given_role(boss), given_role(other, "Theirs")
    client = api(boss)
    assert client.post(URL + "subadmin/create", body(mine), format="json").json()["status"] is True
    assert (
        client.post(URL + "subadmin/create", body(mine, email="WENDY@example.com"), format="json").json()["message"]
        == "The email has already been taken."
    )
    assert (
        client.post(URL + "subadmin/create", body(mine, email=admin.email), format="json").json()["message"]
        == "The email has already been taken."
    )
    assert (
        client.post(URL + "subadmin/create", body(theirs, email="x@example.com"), format="json").json()["message"]
        == "The selected role is not valid."
    )
    # nobody can give a bigger role than their own, so nobody can make themselves an admin through this screen
    assert (
        api(admin).post(URL + "subadmin/create", body(theirs, email="y@example.com"), format="json").json()["status"]
        is True
    )
    assert not User.objects.filter(email="x@example.com").exists()


def test_create_needs_the_add_permission():
    boss = powered("a@example.com", ("VIEW", "EDIT"))
    assert api(boss).post(URL + "subadmin/create", body(given_role(boss)), format="json").status_code == 403
    assert APIClient().post(URL + "subadmin/create", {}, format="json").status_code == 401


def test_a_draft_needs_only_an_email_and_finishing_it_sends_the_mail_once(mailoutbox):
    admin = make("admin", "admin@example.com")
    client = api(admin)
    saved = client.post(
        URL + "subadmin/add-in-draft", {"email": "half@example.com", "first_name": "Half"}, format="json"
    ).json()
    assert saved["message"] == "Sub admin has been created in draft successfully."
    person = User.objects.get(email="half@example.com")
    assert not Subadmin.objects.filter(user=person, subadmin_status=True).exists() and mailoutbox == []
    again = client.post(
        URL + "subadmin/add-in-draft",
        {"email": "half@example.com", "user_id": person.pk, "first_name": "More"},
        format="json",
    ).json()
    assert again["status"] is True and User.objects.filter(user_type="sub_admin").count() == 1
    role = given_role(admin)
    done = client.post(URL + f"update_subadmin/{person.pk}", body(role, email="half@example.com"), format="json").json()
    assert done["message"] == "Sub admin has been updated successfully."
    assert Subadmin.objects.get(user=person, language_id=1).subadmin_status is True and len(mailoutbox) == 1
    # a finished sub admin saved as a draft again stays finished, and is not mailed again
    client.post(
        URL + "subadmin/add-in-draft",
        {"email": "half@example.com", "user_id": person.pk, "first_name": "Late"},
        format="json",
    )
    assert Subadmin.objects.get(user=person, language_id=1).subadmin_status is True and len(mailoutbox) == 1


def test_updating_switching_off_and_the_email_that_cannot_change():
    admin = make("admin", "admin@example.com")
    role = given_role(admin)
    person = sub_admin_of(admin, "s@example.com", role=role.pk)
    token, _ = issue_token(person)
    client = api(admin)
    done = client.post(
        URL + f"update_subadmin/{person.pk}",
        body(role, email="s@example.com", first_name="Samuel", status=1),
        format="json",
    ).json()
    assert done["status"] is True and Subadmin.objects.get(user=person, language_id=2).first_name == "Samuel"
    assert (
        client.post(URL + f"update_subadmin/{person.pk}", body(role, email="new@example.com"), format="json").json()[
            "message"
        ]
        == "The email of a sub admin cannot be changed."
    )
    client.post(URL + f"update_subadmin/{person.pk}", body(role, email="s@example.com", status=0), format="json")
    person.refresh_from_db()
    assert person.status == 0 and AccessToken.objects.filter(user=person, revoked_at__isnull=True).count() == 0
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get(URL + "subadmin/list").status_code == 401


def test_nobody_changes_an_admin_a_vendor_staff_or_themselves_through_the_sub_admin_calls():
    """Laravel `update_subadmin` changed the email of whatever user id it was given."""
    admin, boss = make("admin", "admin@example.com"), powered()
    vendor, staff = make("supplier", "v@example.com"), make("staff", "st@example.com")
    role = given_role(boss)
    client = api(boss)
    for target in (admin, vendor, staff, boss):
        got = client.post(
            URL + f"update_subadmin/{target.pk}", body(role, email="hijacked@example.com"), format="json"
        ).json()
        assert got == {"status": False, "message": "Sub admin not found", "code": 200}
        target.refresh_from_db()
        assert target.email != "hijacked@example.com"
        assert client.delete(URL + f"subadmin/delete/{target.pk}").json()["message"] == "Sub admin not found"
        target.refresh_from_db()
        assert target.is_deleted is False
    assert (
        api(powered("n@example.com", ("VIEW",)))
        .post(URL + f"update_subadmin/{boss.pk}", body(role), format="json")
        .status_code
        == 403
    )
    assert StaffMember.objects.count() == 0


def test_delete_removes_a_sub_admin_and_signs_them_out():
    admin = make("admin", "admin@example.com")
    person = sub_admin_of(admin, "s@example.com")
    token, _ = issue_token(person)
    done = api(admin).delete(URL + f"subadmin/delete/{person.pk}").json()
    assert done == {"status": True, "message": "Record has been deleted successfully.", "code": 200}
    person.refresh_from_db()
    assert person.is_deleted and Subadmin.objects.filter(user=person, is_deleted=False).count() == 0
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get(URL + "subadmin/list").status_code == 401
    assert api(admin).delete(URL + f"subadmin/delete/{person.pk}").json()["message"] == "Sub admin not found"
    assert api(powered("v@example.com", ("VIEW",))).delete(URL + f"subadmin/delete/{person.pk}").status_code == 403
