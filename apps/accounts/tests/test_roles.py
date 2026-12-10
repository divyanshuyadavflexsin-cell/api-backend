import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, Subadmin, User
from apps.accounts.role_catalog import ADMIN_MODULES, OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def countries(db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)


def user(user_type="admin", email="a@example.com", role=None, first="Ann"):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=first, last_name="X", country_id=1, role=role
    )


def api(who):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def perm(catalog=None, **modules):
    """A role's permission text: {"Product": ["VIEW", "ADD"]} switches those on. The list an admin is offered
    differs from everyone else's, so a test that acts as the admin passes `catalog=ADMIN_MODULES`."""
    out = []
    for name, actions in (catalog or OTHER_MODULES).items():
        on = modules.get(name, [])
        out.append(
            {"name": name, "is_checked": bool(on), "permission": [{"name": a, "is_checked": a in on} for a in actions]}
        )
    return out


def vendor_with(**modules):
    role = Role.objects.create(name="r", guard_name="1", country_id=1, permission=json.dumps(perm(**modules)))
    return user("vendor", "s@example.com", role=role.pk, first="Sam")


def test_the_server_gives_the_permission_template(db):
    admin = api(user())
    names = [m["name"] for m in admin.get("/api/v1/permission").json()["records"]]
    assert names == list(ADMIN_MODULES)
    sup = api(vendor_with(**{"Role management": ["ADD", "EDIT", "VIEW"]}))
    records = sup.get("/api/v1/permission").json()["records"]
    assert [m["name"] for m in records] == list(OTHER_MODULES) and not any(m["is_checked"] for m in records)


def test_create_list_update_delete(db):
    admin = api(user())
    body = {"name": "Manager", "permission": json.dumps(perm(ADMIN_MODULES, Product=["VIEW"]))}
    assert admin.post("/api/v1/role/create", body, format="json").json() == {
        "status": True,
        "message": "Role created successfully.",
        "code": 200,
    }
    role = Role.objects.get(name="Manager")
    assert role.country_id == 1 and role.guard_name.isdigit()

    rows = admin.get("/api/v1/roles").json()
    assert rows["paginate"] == [{"total_records": 1, "current_page_records": 1}]
    first = rows["Roles"][0]
    assert first["name"] == "Manager" and first["guard_name"] == "Ann X"
    assert [m["name"] for m in first["permission"] if m["is_checked"]] == ["Product"]
    assert admin.get(f"/api/v1/roles/{role.pk}").json()["Roles"][0]["id"] == role.pk

    upd = {
        "name": "Manager 2",
        "permission": perm(ADMIN_MODULES, Product=["VIEW", "EDIT"], Store=["VIEW"]),
    }  # a list works as well as text
    assert admin.post(f"/api/v1/role/update/{role.pk}", upd, format="json").json()["status"] is True
    role.refresh_from_db()
    saved = {m["name"]: [a["name"] for a in m["permission"] if a["is_checked"]] for m in json.loads(role.permission)}
    assert role.name == "Manager 2" and sorted(saved["Product"]) == ["EDIT", "VIEW"]
    assert saved["Store"] == ["VIEW"]
    assert admin.delete(f"/api/v1/role/delete/{role.pk}").json() == {
        "status": True,
        "message": "Role has been deleted.",
        "code": 200,
    }
    assert not Role.objects.filter(pk=role.pk).exists()


def test_validation(db):
    admin = api(user())
    ok_perm = json.dumps(perm(ADMIN_MODULES))
    assert (
        admin.post("/api/v1/role/create", {"permission": ok_perm}, format="json").json()["message"]
        == "The name field is required."
    )
    assert (
        admin.post("/api/v1/role/create", {"name": "x", "permission": "{not json"}, format="json").json()["message"]
        == "The permission field must be valid."
    )
    bad = [{"name": "Nuclear Codes", "is_checked": True, "permission": []}]
    assert (
        admin.post("/api/v1/role/create", {"name": "x", "permission": bad}, format="json").json()["message"]
        == "Unknown permission module 'Nuclear Codes'."
    )
    bad = [{"name": "Product", "is_checked": True, "permission": [{"name": "FLY", "is_checked": True}]}]
    assert (
        admin.post("/api/v1/role/create", {"name": "x", "permission": bad}, format="json").json()["message"]
        == "Unknown action 'FLY' for 'Product'."
    )
    admin.post("/api/v1/role/create", {"name": "Dup", "permission": ok_perm}, format="json")
    again = admin.post("/api/v1/role/create", {"name": "dup", "permission": ok_perm}, format="json").json()
    assert again == {"status": False, "message": "The role name you have chosen already exists", "code": 200}


def test_nobody_can_give_a_permission_they_do_not_have(db):
    sup = vendor_with(**{"Role management": ["ADD", "EDIT", "VIEW"], "Product": ["VIEW"]})
    client = api(sup)
    fine = {"name": "Viewer", "permission": perm(Product=["VIEW"])}
    assert client.post("/api/v1/role/create", fine, format="json").json()["status"] is True
    greedy = {"name": "Greedy", "permission": perm(Product=["VIEW", "DELETE"])}
    assert (
        client.post("/api/v1/role/create", greedy, format="json").json()["message"]
        == "You cannot give a permission you do not have: Product DELETE."
    )
    store = {"name": "Greedy", "permission": perm(Store=["VIEW"])}
    assert "Store" in client.post("/api/v1/role/create", store, format="json").json()["message"]
    assert not Role.objects.filter(name="Greedy").exists()


def test_a_user_cannot_edit_or_delete_someone_elses_role_or_their_own(db):
    """Laravel let anyone change any role, so a staff member could give their own role every permission."""
    boss = user("vendor", "boss@example.com", first="Boss")
    others = Role.objects.create(
        name="Theirs", guard_name=str(boss.pk), country_id=1, permission=json.dumps(perm(Product=["VIEW"]))
    )
    me = vendor_with(**{"Role management": ["ADD", "EDIT", "VIEW", "DELETE"], "Product": ["VIEW"]})
    client = api(me)
    body = {"name": "Mine now", "permission": perm(Product=["VIEW"])}
    assert client.post(f"/api/v1/role/update/{others.pk}", body, format="json").json()["message"] == "Role not found."
    assert client.delete(f"/api/v1/role/delete/{others.pk}").json()["message"] == "Role not found."
    assert client.get(f"/api/v1/roles/{others.pk}").json()["Roles"] == []  # not even visible
    # their own role: editing it cannot add anything they do not hold
    mine = Role.objects.get(pk=me.role)
    assert mine.guard_name == "1"  # created by the admin, not by them
    escalate = {"name": "r", "permission": perm(Product=["VIEW", "DELETE"])}
    assert client.post(f"/api/v1/role/update/{mine.pk}", escalate, format="json").json()["message"] == "Role not found."
    others.refresh_from_db()
    assert others.name == "Theirs"


def test_built_in_roles_cannot_be_changed(db):
    builtin = Role.objects.create(
        name="supplier", guard_name="", country_id=1, permission=json.dumps(perm(ADMIN_MODULES))
    )
    admin = api(user())
    assert (
        admin.post(
            f"/api/v1/role/update/{builtin.pk}", {"name": "x", "permission": perm(ADMIN_MODULES)}, format="json"
        ).json()["message"]
        == "Role not found."
    )
    assert admin.delete(f"/api/v1/role/delete/{builtin.pk}").json()["message"] == "Role not found."
    assert admin.get("/api/v1/roles").json()["Roles"] == []


def test_a_role_in_use_cannot_be_deleted(db):
    admin_user = user()
    role = Role.objects.create(
        name="Used", guard_name=str(admin_user.pk), country_id=1, permission=json.dumps(perm(ADMIN_MODULES))
    )
    user("staff", "st@example.com", role=role.pk)
    res = api(admin_user).delete(f"/api/v1/role/delete/{role.pk}").json()
    assert (
        res["status"] is False and "given to 1 user(s)" in res["message"] and Role.objects.filter(pk=role.pk).exists()
    )


def test_list_filters_and_sorting(db):
    admin = user()
    for name in ("Banana", "Apple"):
        Role.objects.create(
            name=name, guard_name=str(admin.pk), country_id=1, permission=json.dumps(perm(ADMIN_MODULES))
        )
    Role.objects.create(
        name="Other country", guard_name=str(admin.pk), country_id=2, permission=json.dumps(perm(ADMIN_MODULES))
    )
    client = api(admin)
    names = lambda q: [r["name"] for r in client.get(f"/api/v1/roles?{q}").json()["Roles"]]  # noqa: E731
    assert names("orderby=name&orderto=asc") == ["Apple", "Banana"]
    assert names("keyword=ban") == ["Banana"]
    assert names("keyword=Ann") == ["Apple", "Banana"] or names("keyword=Ann") == [
        "Banana",
        "Apple",
    ]  # the creator's name
    assert client.get("/api/v1/roles", HTTP_COUNTRY_ID="2").json()["Roles"][0]["name"] == "Other country"
    assert names("orderby=name;drop") == ["Apple", "Banana"]  # unknown column: newest first (Apple was made last)


def test_staff_see_their_own_and_their_creators_roles(db):
    boss = user("vendor", "boss@example.com", first="Boss")
    staff = user("staff", "st@example.com", first="Stu")
    StaffMember.objects.create(user=staff, language_id=1, created_by=boss.pk)
    staff.role = Role.objects.create(
        name="Staff role",
        guard_name=str(boss.pk),
        country_id=1,
        permission=json.dumps(perm(**{"Role management": ["VIEW"]})),
    ).pk
    staff.save()
    Role.objects.create(name="Strangers", guard_name="999", country_id=1, permission=json.dumps(perm()))
    assert [r["name"] for r in api(staff).get("/api/v1/roles").json()["Roles"]] == ["Staff role"]


def test_permissions_are_enforced(db):
    viewer = vendor_with(**{"Role management": ["VIEW"]})
    client = api(viewer)
    assert client.get("/api/v1/roles").json()["status"] is True
    assert client.post("/api/v1/role/create", {"name": "x", "permission": perm()}, format="json").status_code == 403
    assert client.delete("/api/v1/role/delete/1").status_code == 403
    assert client.get("/api/v1/permission").status_code == 403
    assert api(user("user", "c@example.com")).get("/api/v1/roles").status_code == 403


def test_a_staff_member_with_role_access_is_told_why_they_cannot_change_the_admins_role(db):
    """A vendor made the role `test123` and gave their staff member Role management. The staff member sees the
    vendor's roles (to give them to people) but may change only the ones they made, and is told so (not "not found")."""
    admin = user("vendor", "owner@example.com", first="Owner")
    admins_role = Role.objects.create(
        name="test123", guard_name=str(admin.pk), country_id=1, permission=json.dumps(perm(Product=["VIEW"]))
    )
    staff = user("staff", "dy@example.com", first="DY")
    staff.role = Role.objects.create(
        name="dy role",
        guard_name=str(admin.pk),
        country_id=1,
        permission=json.dumps(perm(**{"Role management": ["ADD", "EDIT", "VIEW", "DELETE"], "Product": ["VIEW"]})),
    ).pk
    staff.save()
    StaffMember.objects.create(user=staff, language_id=1, created_by=admin.pk)
    client = api(staff)

    own = client.post("/api/v1/role/create", {"name": "mine", "permission": perm(Product=["VIEW"])}, format="json")
    assert own.json()["status"] is True

    rows = {r["name"]: r for r in client.get("/api/v1/roles").json()["Roles"]}
    assert rows["test123"]["editable"] is False and rows["mine"]["editable"] is True  # the page hides the buttons

    body = {"name": "x", "permission": perm(Product=["VIEW"])}
    said = client.post(f"/api/v1/role/update/{admins_role.pk}", body, format="json").json()["message"]
    assert said.startswith("You can only change roles you created")
    assert client.delete(f"/api/v1/role/delete/{admins_role.pk}").json()["message"].startswith("You can only change")
    admins_role.refresh_from_db()
    assert admins_role.name == "test123"
    # an id the staff member cannot even see stays "not found", it must not reveal which roles exist
    hidden = Role.objects.create(name="hidden", guard_name="99999", country_id=1, permission="[]")
    assert client.delete(f"/api/v1/role/delete/{hidden.pk}").json()["message"] == "Role not found."
    # an admin sees every role as editable
    assert all(r["editable"] for r in api(user("admin", "boss2@example.com")).get("/api/v1/roles").json()["Roles"])


def test_created_by_shows_the_name_of_a_staff_member_who_made_the_role(db):
    """A staff member's name is on their staff record, not on the user row, so "Created by" must look there."""
    admin = user("vendor", "ann@example.com", first="Ann")
    staff = user("staff", "dy@example.com", first="")
    User.objects.filter(pk=staff.pk).update(first_name=None, last_name=None)
    StaffMember.objects.create(user=staff, language_id=1, created_by=admin.pk, first_name="Dee", last_name="Why")
    role = Role.objects.create(
        name="dy role",
        guard_name=str(admin.pk),
        country_id=1,
        permission=json.dumps(perm(**{"Role management": ["ADD", "VIEW"], "Product": ["VIEW"]})),
    )
    User.objects.filter(pk=staff.pk).update(role=role.pk)
    client = api(staff)
    client.post("/api/v1/role/create", {"name": "mine", "permission": perm(Product=["VIEW"])}, format="json")

    rows = {r["name"]: r for r in client.get("/api/v1/roles").json()["Roles"]}
    assert rows["mine"]["guard_name"] == "Dee Why"  # was empty
    assert rows["dy role"]["guard_name"] == "Ann X"  # the admin's own name, from the user row
    found = [r["name"] for r in client.get("/api/v1/roles?keyword=Dee").json()["Roles"]]
    assert found == ["mine"]  # searching by the creator's name finds it too


def test_only_an_admin_can_look_at_the_built_in_roles_and_only_when_asked(db):
    admin_user = user()
    builtin = Role.objects.create(
        name="supplier", guard_name="", country_id=1, permission=json.dumps(perm(ADMIN_MODULES))
    )
    made = Role.objects.create(name="Mine", guard_name=str(admin_user.pk), country_id=1, permission=json.dumps(perm()))
    admin = api(admin_user)

    assert [r["name"] for r in admin.get("/api/v1/roles").json()["Roles"]] == ["Mine"]  # the choices never hold it
    listed = admin.get("/api/v1/roles", {"system": 1}).json()["Roles"]
    assert sorted(r["name"] for r in listed) == ["Mine", "supplier"]
    system = next(r for r in listed if r["id"] == builtin.pk)
    assert system["guard_name"] == "System" and system["editable"] is False and system["created_by"] is None
    assert next(r for r in listed if r["id"] == made.pk)["editable"] is True
    assert (
        admin.get(f"/api/v1/roles/{builtin.pk}", {"system": 1}).json()["Roles"][0]["name"] == "supplier"
    )  # opens to view
    assert admin.get(f"/api/v1/roles/{builtin.pk}").json()["Roles"] == []
    # it still cannot be changed or deleted, and a keyword search still works over it
    body = {"name": "x", "permission": perm(ADMIN_MODULES)}
    assert admin.post(f"/api/v1/role/update/{builtin.pk}", body, format="json").json()["status"] is False
    assert admin.delete(f"/api/v1/role/delete/{builtin.pk}").json()["status"] is False
    assert [r["name"] for r in admin.get("/api/v1/roles", {"system": 1, "keyword": "supp"}).json()["Roles"]] == [
        "supplier"
    ]
    assert (
        admin.get("/api/v1/roles", {"system": 1}, HTTP_COUNTRY_ID="2").json()["Roles"] == []
    )  # the country still decides


def test_vendors_staff_and_sub_admins_never_see_the_built_in_roles_or_other_peoples_roles(db):
    Role.objects.create(name="supplier", guard_name="", country_id=1, permission=json.dumps(perm(ADMIN_MODULES)))
    admin_role = Role.objects.create(name="Admins role", guard_name=str(user().pk), country_id=1, permission="[]")
    vendor = vendor_with(**{"Role management": ["VIEW"]})
    mine = Role.objects.create(
        name="Vendor made", guard_name=str(vendor.pk), country_id=1, permission=json.dumps(perm())
    )
    sub = user("sub_admin", "sub@example.com", role=vendor.role)
    for who in (vendor, sub):
        seen = (
            api(who).get("/api/v1/roles", {"system": 1}).json()["Roles"]
        )  # asking for the system roles changes nothing
        assert [r["name"] for r in seen] == (["Vendor made"] if who is vendor else [])
    assert mine.pk and admin_role.pk
    assert api(vendor).get(f"/api/v1/roles/{admin_role.pk}", {"system": 1}).json()["Roles"] == []


def test_someone_an_admin_added_does_not_inherit_the_admins_roles(db):
    """DY, a staff member made by the admin, used to see every role the admin made. Now only the roles DY made."""
    admin = user(first="Harsh")
    for name in ("Admins first", "Admins second"):
        Role.objects.create(name=name, guard_name=str(admin.pk), country_id=1, permission=json.dumps(perm()))
    dy_role = Role.objects.create(
        name="Test123",
        guard_name=str(admin.pk),
        country_id=1,
        permission=json.dumps(perm(**{"Role management": ["ADD", "VIEW", "DELETE"]})),
    )
    staff = user("staff", "dy@example.com", first="DY")
    User.objects.filter(pk=staff.pk).update(role=dy_role.pk)
    StaffMember.objects.create(user=staff, language_id=1, created_by=admin.pk)
    sub = user("sub_admin", "sub@example.com", role=dy_role.pk)
    Subadmin.objects.create(user=sub, language_id=1, created_by=admin.pk)

    for person in (staff, sub):
        client = api(person)
        assert client.get("/api/v1/roles").json()["Roles"] == []  # none yet: they made none
        made = client.post("/api/v1/role/create", {"name": "Mine", "permission": perm()}, format="json")
        assert made.json()["status"] is True
        assert [r["name"] for r in client.get("/api/v1/roles").json()["Roles"]] == ["Mine"]
        asked = client.get("/api/v1/roles", {"keyword": "Admins"}).json()["Roles"]
        assert asked == []  # not even by searching for them
        taken = Role.objects.get(name="Admins first")
        assert (
            client.delete(f"/api/v1/role/delete/{taken.pk}").json()["message"] == "Role not found."
        )  # no hint it exists
    assert len(api(admin).get("/api/v1/roles").json()["Roles"]) == 3 + 2  # the admin still sees all, and what they made


def test_an_admin_can_give_a_role_the_staff_member_permission_and_it_is_kept_in_the_old_order(db):
    assert list(ADMIN_MODULES)[:4] == ["Role management", "Product", "Store", "Staff Member"]
    admin = api(user())
    body = {
        "name": "Vendor Administrator",
        "permission": json.dumps(perm(ADMIN_MODULES, **{"Staff Member": ["ADD", "VIEW"]})),
    }
    assert admin.post("/api/v1/role/create", body, format="json").json()["status"] is True
    saved = Role.objects.get(name="Vendor Administrator")
    staff = next(m for m in json.loads(saved.permission) if m["name"] == "Staff Member")
    assert [a["name"] for a in staff["permission"] if a["is_checked"]] == ["ADD", "VIEW"]


def test_a_role_can_carry_order_management_view_and_edit_and_it_opens_the_orders_to_a_vendor(db):
    """Orders were admin-only: no role could switch "Order Management" on, so a vendor never saw an order."""
    admin = api(user())
    body = {"name": "Orders", "permission": json.dumps(perm(ADMIN_MODULES, **{"Order Management": ["VIEW", "EDIT"]}))}
    assert admin.post("/api/v1/role/create", body, format="json").json()["status"] is True
    saved = Role.objects.get(name="Orders")
    on = [m for m in json.loads(saved.permission) if m["is_checked"]]
    assert [m["name"] for m in on] == ["Order Management"]
    assert [a["name"] for a in on[0]["permission"]] == ["VIEW", "EDIT"]
    assert all(a["is_checked"] for a in on[0]["permission"])

    vendor = api(user("vendor", "v@example.com", role=saved.pk, first="Vi"))
    assert vendor.get("/api/v1/admin/orders/list").status_code == 200
    nobody = api(vendor_with(Product=["VIEW"]))
    assert nobody.get("/api/v1/admin/orders/list").status_code == 403
