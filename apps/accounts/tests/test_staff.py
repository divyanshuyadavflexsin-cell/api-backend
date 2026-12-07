import json
import re
from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.models import AccessToken
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language
from apps.vendors.models import Store, StoreAddress, StoreStaff

pytestmark = pytest.mark.django_db

ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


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


def perms(**modules):
    return json.dumps(
        [
            {
                "name": n,
                "is_checked": bool(modules.get(n)),
                "permission": [{"name": a, "is_checked": a in modules.get(n, [])} for a in acts],
            }
            for n, acts in OTHER_MODULES.items()
        ]
    )


def vendor(email="boss@example.com", actions=ALL, country=1):
    role = Role.objects.create(
        name=f"r-{email}", guard_name="1", country_id=country, permission=perms(**{"Staff Member": actions})
    )
    return make("vendor", email, role=role.pk, country=country)


def hand_out_role(owner, name="Cashier", country=1):
    """A role the owner made, which they may give to their staff."""
    return Role.objects.create(
        name=name, guard_name=str(owner.pk), country_id=country, permission=perms(Product=["VIEW"])
    )


def staff_of(owner, email, first="Sam", active=True, country=1, role=None, stores=()):
    person = make("staff", email, role=role, country=country, first=first)
    for lang in (1, 2):
        StaffMember.objects.create(
            user=person,
            language_id=lang,
            first_name=first,
            last_name="Q",
            status=active,
            created_by=owner.pk,
            country_id=country,
            employee_position=str(role) if role else None,
            employee_position_name="Cashier",
            image_name="me.png",
            dir_name="uploads",
        )
    for store in stores:
        StoreStaff.objects.create(store=store, user=person)
    return person


def shop(owner, name="Main", country=1):
    store = Store.objects.create(created_by=owner.pk, country_id=country, increment_id=f"i-{name}-{owner.pk}")
    for lang in (1, 2):
        StoreAddress.objects.create(store=store, language_id=lang, store_name=name, country_id=country)
    return store


def body(role, **over):
    data = {
        "first_name": "Wendy",
        "last_name": "Wu",
        "email": "wendy@example.com",
        "image_name": "w.png",
        "dir_name": "uploads",
        "calling_code": "+91",
        "mobile": "9876543210",
        "employee_position": role.pk,
        "employee_position_name": "Cashier",
        "dob": "1995-04-02",
        "gender": "female",
        "status": 1,
        "store_id": [],
    }
    return {**data, **over}


NAMES = lambda r: [m["first_name"] for m in r.json()["records"]]  # noqa: E731


# ------------------------------------------------------------------------------------------------ list
def test_the_list_is_paged_searched_sorted_and_counts_everyone():
    admin, boss = make("admin", "admin@example.com"), vendor()
    role = hand_out_role(boss)
    store = shop(boss, "Main")
    for first in ("Ann", "Ben", "Cat"):
        staff_of(boss, f"{first}@example.com", first=first, role=role.pk, stores=[store])
    staff_of(boss, "gone@example.com", first="Gone")
    User.objects.filter(email="gone@example.com").update(is_deleted=True)
    staff_of(boss, "pan@example.com", first="Pan", country=2)
    client = api(admin)

    page = client.get(
        "/api/v1/staff/list", {"per_page": 2, "page": 1, "orderby": "first_name", "orderto": "asc"}
    ).json()
    assert [m["first_name"] for m in page["records"]] == ["Ann", "Ben"]
    assert page["paginate"] == [{"total_records": 3, "current_page_records": 2}]  # Laravel said 2 here
    ann = page["records"][0]
    assert ann["role_name"] == "Cashier" and ann["store_name"] == ["Main"] and ann["store_id"] == [store.pk]
    assert (
        ann["email"] == "Ann@example.com" and ann["image_url"].endswith("/images/uploads/me.png") and ann["status"] == 1
    )
    assert ann["created_by"] == "A Z" or ann["created_by_email"] == "boss@example.com"
    assert NAMES(client.get("/api/v1/staff/list", {"keyword": "ben@"})) == ["Ben"]
    assert NAMES(client.get("/api/v1/staff/list", {"alphabetic_search": "C"})) == ["Cat"]
    assert NAMES(client.get("/api/v1/staff/list", {"orderby": "first_name", "orderto": "desc"})) == [
        "Cat",
        "Ben",
        "Ann",
    ]
    assert NAMES(api(admin, country=2).get("/api/v1/staff/list")) == ["Pan"]
    assert client.get("/api/v1/staff/list", {"orderby": "password;--"}).json()["status"] is True


def test_the_list_shows_switched_off_members_too_so_they_can_be_switched_back_on():
    admin, boss = make("admin", "admin@example.com"), vendor()
    staff_of(boss, "on@example.com", first="On")
    staff_of(boss, "off@example.com", first="Off", active=False)
    client = api(admin)
    assert sorted(NAMES(client.get("/api/v1/staff/list"))) == ["Off", "On"]
    assert NAMES(client.get("/api/v1/staff/list", {"status": 1})) == ["On"]
    assert NAMES(client.get("/api/v1/staff/list", {"status": 0})) == ["Off"]
    one = client.get("/api/v1/staff/list", {"staff_id": User.objects.get(email="off@example.com").pk})
    assert NAMES(one) == ["Off"] and one.json()["records"][0]["status"] == 0


def test_who_sees_which_staff():
    admin, boss, other = make("admin", "admin@example.com"), vendor("b@example.com"), vendor("o@example.com")
    mine, theirs = staff_of(boss, "m@example.com", first="Mine"), staff_of(other, "t@example.com", first="Theirs")
    colleague = staff_of(boss, "c@example.com", first="Colleague")
    assert sorted(NAMES(api(admin).get("/api/v1/staff/list"))) == ["Colleague", "Mine", "Theirs"]
    assert sorted(NAMES(api(boss).get("/api/v1/staff/list"))) == ["Colleague", "Mine"]
    assert NAMES(api(other).get("/api/v1/staff/list")) == ["Theirs"]
    # a staff member (who may view staff) sees the people their own boss made
    member_role = Role.objects.create(
        name="v", guard_name="1", country_id=1, permission=perms(**{"Staff Member": ["VIEW"]})
    )
    User.objects.filter(pk=mine.pk).update(role=member_role.pk)
    mine.refresh_from_db()
    assert sorted(NAMES(api(mine).get("/api/v1/staff/list"))) == ["Colleague", "Mine"]
    assert theirs.pk and colleague.pk
    assert api(make("user", "c2@example.com")).get("/api/v1/staff/list").status_code == 403
    assert APIClient().get("/api/v1/staff/list").status_code == 401


# ------------------------------------------------------------------------------------------------ create
def test_creating_a_staff_member_sends_no_password_and_links_stores(mailoutbox):
    boss = vendor()
    role, store = hand_out_role(boss), shop(boss, "Main")
    done = api(boss).post("/api/v1/staff/create", body(role, store_id=[store.pk]), format="json").json()
    assert done["status"] is True and "mail has been sent" in done["message"]
    person = User.objects.get(email="wendy@example.com")
    assert (person.user_type, person.role, person.status, person.country_id) == ("staff", role.pk, 1, 1)
    assert not person.has_usable_password()  # nobody knows a password; Laravel mailed a six digit one
    rows = StaffMember.objects.filter(user=person).order_by("language_id")
    assert [(r.first_name, r.status, r.created_by, r.employee_position) for r in rows] == [
        ("Wendy", True, boss.pk, str(role.pk))
    ] * 2
    assert list(StoreStaff.objects.filter(user=person).values_list("store_id", flat=True)) == [store.pk]
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ["wendy@example.com"]
    assert "forgot-password" in mailoutbox[0].body and not re.search(
        r"\b\d{6}\b", mailoutbox[0].body
    )  # no password in it
    assert person.pk and listed(api(boss)) == ["Wendy"]


def listed(client):
    return NAMES(client.get("/api/v1/staff/list"))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first_name": ""}, "The first name field is required."),
        ({"last_name": ""}, "The last name field is required."),
        ({"image_name": ""}, "The image name field is required."),
        ({"email": ""}, "The email field is required."),
        ({"email": "nope"}, "The email must be a valid email address."),
        ({"mobile": ""}, "The mobile field is required."),
        ({"dob": ""}, "The dob field is required."),
        ({"dob": "02-04-1995"}, "The dob does not match the format Y-m-d."),
        ({"dob": "2999-01-01"}, "The dob must be a date before today."),
        ({"dob": "2015-01-01"}, "The dob must be at least 18 years before today."),
        ({"calling_code": "+507", "mobile": "123456789"}, "A phone number in Panama must have 7 to 8 digits."),
        ({"calling_code": "+507", "mobile": "123456"}, "A phone number in Panama must have 7 to 8 digits."),
        ({"mobile": "98765"}, "A phone number in India must have 10 digits."),
        ({"mobile": "98765432101"}, "A phone number in India must have 10 digits."),
        ({"gender": ""}, "The gender field is required."),
        ({"gender": "robot"}, "The gender is not valid."),
        ({"employee_position": "abc"}, "The role is not valid."),
        ({"store_id": "x"}, "The store field must be a list of ids."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    boss = vendor()
    got = api(boss).post("/api/v1/staff/create", body(hand_out_role(boss), **change), format="json").json()
    assert got == {"status": False, "message": message, "code": 200}
    assert not User.objects.filter(user_type="staff").exists()


def test_exactly_18_years_old_and_a_panama_number_of_8_digits_are_accepted():
    from datetime import date

    from apps.accounts.person_input import years_before

    boss = vendor()
    role = hand_out_role(boss)
    adult = years_before(date.today(), 18).isoformat()
    got = api(boss).post(
        "/api/v1/staff/create",
        body(role, dob=adult, calling_code="+507", mobile="61234567"),
        format="json",
    )
    assert got.json()["status"] is True


def test_an_email_is_used_once_and_only_roles_and_stores_the_user_may_hand_out_are_allowed():
    boss, other = vendor(), vendor("o@example.com")
    mine, theirs = hand_out_role(boss), hand_out_role(other, "Theirs")
    client = api(boss)
    assert client.post("/api/v1/staff/create", body(mine), format="json").json()["status"] is True
    assert (
        client.post("/api/v1/staff/create", body(mine, email="WENDY@example.com"), format="json").json()["message"]
        == "The email has already been taken."
    )
    assert (
        client.post("/api/v1/staff/create", body(mine, email="admin-taken@example.com"), format="json").json()["status"]
        is True
    )
    assert (
        client.post("/api/v1/staff/create", body(theirs, email="x@example.com"), format="json").json()["message"]
        == "The selected role is not valid."
    )
    their_store = shop(other, "Theirs")
    assert (
        client.post(
            "/api/v1/staff/create", body(mine, email="y@example.com", store_id=[their_store.pk]), format="json"
        ).json()["message"]
        == "One of the stores is not valid."
    )
    assert not User.objects.filter(email__in=["x@example.com", "y@example.com"]).exists()  # nothing half made


def test_create_needs_the_add_permission():
    boss = vendor("v@example.com", ("VIEW", "EDIT"))
    assert api(boss).post("/api/v1/staff/create", body(hand_out_role(boss)), format="json").status_code == 403
    assert APIClient().post("/api/v1/staff/create", {}, format="json").status_code == 401


def test_a_draft_needs_only_an_email_and_stays_switched_off(mailoutbox):
    boss = vendor()
    client = api(boss)
    saved = client.post(
        "/api/v1/staff/save-staff_member-in-draft", {"email": "half@example.com", "first_name": "Half"}, format="json"
    ).json()
    assert saved["message"] == "Staff has been created in draft successfully."
    person = User.objects.get(email="half@example.com")
    assert person.status == 0 and not StaffMember.objects.filter(user=person, status=True).exists()
    assert mailoutbox == []
    # saving it again changes it; it does not make a second person or reset anything
    again = client.post(
        "/api/v1/staff/save-staff_member-in-draft",
        {"email": "half@example.com", "user_id": person.pk, "first_name": "Half more"},
        format="json",
    ).json()
    assert again["status"] is True and User.objects.filter(user_type="staff").count() == 1
    assert StaffMember.objects.get(user=person, language_id=1).first_name == "Half more"
    # finishing it makes it work and sends the mail (Laravel never did)
    role = hand_out_role(boss)
    done = client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="half@example.com"), format="json").json()
    assert done["message"] == "Staff has been updated successfully"
    person.refresh_from_db()
    assert person.status == 1 and len(mailoutbox) == 1
    # once they have chosen a password, switching them off and on does not mail them again
    person.set_password("Chosen#Pass1")
    person.save()
    client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="half@example.com", status=0), format="json")
    client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="half@example.com", status=1), format="json")
    assert len(mailoutbox) == 1


# ------------------------------------------------------------------------------------------------ update
def test_changing_a_staff_member_and_switching_them_off_signs_them_out():
    boss = vendor()
    role = hand_out_role(boss)
    person = staff_of(boss, "s@example.com", first="Sam", role=role.pk)
    token, _ = issue_token(person)
    store = shop(boss, "Main")
    client = api(boss)
    done = client.post(
        f"/api/v1/staff/update/{person.pk}",
        body(role, email="s@example.com", first_name="Samuel", store_id=[store.pk]),
        format="json",
    ).json()
    assert done["status"] is True
    assert StaffMember.objects.get(user=person, language_id=2).first_name == "Samuel"
    assert list(StoreStaff.objects.filter(user=person).values_list("store_id", flat=True)) == [store.pk]
    # switch off: the login stops working at once
    client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="s@example.com", status=0), format="json")
    person.refresh_from_db()
    assert person.status == 0 and not StaffMember.objects.filter(user=person, status=True).exists()
    assert AccessToken.objects.filter(user=person, revoked_at__isnull=True).count() == 0
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get("/api/v1/staff/list").status_code == 401
    # clearing the stores
    client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="s@example.com", store_id=[]), format="json")
    assert not StoreStaff.objects.filter(user=person).exists()


def test_the_email_cannot_change_and_nobody_changes_someone_elses_staff_or_other_kinds_of_user():
    boss, other, admin = vendor(), vendor("o@example.com"), make("admin", "admin@example.com")
    role = hand_out_role(boss)
    person = staff_of(boss, "s@example.com", role=role.pk)
    client = api(boss)
    assert (
        client.post(f"/api/v1/staff/update/{person.pk}", body(role, email="new@example.com"), format="json").json()[
            "message"
        ]
        == "The email of a staff member cannot be changed."
    )
    refused = (
        api(other).post(f"/api/v1/staff/update/{person.pk}", body(role, email="s@example.com"), format="json").json()
    )
    assert refused == {"status": False, "message": "Staff member not found", "code": 200}
    # an admin's or a vendor's id is not a staff member: Laravel changed it anyway
    for target in (admin, other):
        got = client.post(f"/api/v1/staff/update/{target.pk}", body(role, email=target.email), format="json").json()
        assert got["message"] == "Staff member not found"
        target.refresh_from_db()
        assert target.user_type != "staff"
    assert (
        api(vendor("v@example.com", ("VIEW",)))
        .post(f"/api/v1/staff/update/{person.pk}", body(role), format="json")
        .status_code
        == 403
    )
    assert NAMES(api(boss).get(f"/api/v1/staff/update/{person.pk}")) == ["Sam"]
    assert api(other).get(f"/api/v1/staff/update/{person.pk}").json()["records"] == []


# ------------------------------------------------------------------------------------------------ delete
def test_delete_only_removes_staff_the_user_may_see():
    admin, boss, other = make("admin", "admin@example.com"), vendor(), vendor("o@example.com")
    store = shop(boss, "Main")
    person = staff_of(boss, "s@example.com", stores=[store])
    token, _ = issue_token(person)
    # Laravel deleted any user by id: an admin, a vendor ...
    for target in (admin, other):
        got = api(boss).delete(f"/api/v1/staff/delete/{target.pk}").json()
        assert got == {"status": False, "message": "Staff member not found", "code": 200}
        target.refresh_from_db()
        assert target.is_deleted is False
    assert api(other).delete(f"/api/v1/staff/delete/{person.pk}").json()["message"] == "Staff member not found"
    done = api(boss).delete(f"/api/v1/staff/delete/{person.pk}").json()
    assert done == {"status": True, "message": "Staff has been deleted successfully.", "code": 200}
    person.refresh_from_db()
    assert person.is_deleted and not StoreStaff.objects.filter(user=person).exists()
    assert StaffMember.objects.filter(user=person, is_deleted=False).count() == 0
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get("/api/v1/staff/list").status_code == 401
    assert listed(api(admin)) == []
    assert api(vendor("n@example.com", ("VIEW",))).delete(f"/api/v1/staff/delete/{person.pk}").status_code == 403
    assert api(boss).delete(f"/api/v1/staff/delete/{person.pk}").json()["message"] == "Staff member not found"


def test_the_picker_for_the_store_form_still_works_with_the_staff_permission_or_the_store_permissions():
    boss = vendor("b@example.com", ("VIEW",))
    staff_of(boss, "a@example.com", first="Ann")
    store_only = make(
        "vendor",
        "so@example.com",
        role=Role.objects.create(name="s", guard_name="1", country_id=1, permission=perms(Store=["ADD"])).pk,
    )
    assert NAMES(api(boss).get("/api/v1/staff/list", {"is_limit": 0, "status": 1})) == ["Ann"]
    assert api(store_only).get("/api/v1/staff/list", {"is_limit": 0}).status_code == 200
    assert date.today().year > 2000


def test_created_by_shows_the_name_of_a_staff_member_who_added_the_person():
    admin, boss = make("admin", "admin@example.com"), vendor()
    maker = staff_of(boss, "maker@example.com", first="Dee")  # the name is only on the staff record
    User.objects.filter(pk=maker.pk).update(first_name=None, last_name=None)
    staff_of(maker, "made@example.com", first="Eve")
    rows = {m["first_name"]: m for m in api(admin).get("/api/v1/staff/list").json()["records"]}
    assert rows["Eve"]["created_by"] == "Dee Q"
    assert rows["Dee"]["created_by"] == "A Z"


def test_search_finds_a_full_name_a_position_and_ignores_stray_whitespace():
    admin, boss = make("admin", "admin@example.com"), vendor()
    staff_of(boss, "dy@example.com", first="DY")  # last name "Q", position "Cashier"
    staff_of(boss, "iron@example.com", first="Iron")
    client = api(admin)
    found = lambda word: NAMES(client.get("/api/v1/staff/list", {"keyword": word}))  # noqa: E731
    assert found("DY Q") == ["DY"] and found("q dy") == ["DY"]  # a full name, in either order
    assert sorted(found("Cashier")) == ["DY", "Iron"] and found("DY Cashier") == ["DY"]  # the position too
    assert found("\tdy@example.com") == ["DY"] and found("  DY   Q ") == ["DY"]  # a pasted tab or spaces
    assert found("DY Nobody") == []  # every word must match
