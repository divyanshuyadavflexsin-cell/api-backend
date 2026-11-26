import json
from datetime import time

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language, State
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


@pytest.fixture(autouse=True)
def world(db):
    india = Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2)
    State.objects.create(id=1, name="Kerala", country=india)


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


def shop(owner, name, *, city="Kochi", country=1, email=None, status=True, mobile="999"):
    store = Store.objects.create(
        created_by=owner.pk,
        country_id=country,
        email=email or f"{name.replace(' ', '')}@x.com",
        mobile=mobile,
        calling_code="+91",
        status=status,
        increment_id=f"inc-{name}",
    )
    for lang in (1, 2):
        StoreAddress.objects.create(store=store, language_id=lang, store_name=name, city=city, state_id=1, country_id=1)
    return store


def names(response):
    return [r["store_name"] for r in response.json()["records"]]


def test_the_list_is_paged_searched_and_sorted_on_the_server():
    admin = make("admin", "admin@example.com")
    boss = make("supplier", "boss@example.com")
    for n, c in (("Alpha", "Kochi"), ("Beta", "Agra"), ("Gamma", "Delhi")):
        shop(boss, n, city=c)
    shop(boss, "Hidden", country=2)
    gone = shop(boss, "Deleted")
    Store.objects.filter(pk=gone.pk).update(is_deleted=True)
    client = api(admin)

    body = client.get("/api/v1/store/list", {"orderby": "store_name", "orderto": "asc"}).json()
    assert [r["store_name"] for r in body["records"]] == ["Alpha", "Beta", "Gamma"]
    assert body["paginate"] == [{"total_records": 3, "current_page_records": 3}]
    first = body["records"][0]
    assert first["city"] == "Kochi" and first["calling_code"] == "+91" and first["status"] == 1
    assert names(client.get("/api/v1/store/list", {"orderby": "city", "orderto": "asc"})) == ["Beta", "Gamma", "Alpha"]
    page2 = client.get("/api/v1/store/list", {"per_page": 2, "page": 2, "orderby": "store_name", "orderto": "asc"})
    assert names(page2) == ["Gamma"] and page2.json()["paginate"][0]["total_records"] == 3
    assert names(client.get("/api/v1/store/list", {"keyword": "betA"})) == ["Beta"]
    assert names(client.get("/api/v1/store/list", {"keyword": "Gamma@x"})) == ["Gamma"]  # the email
    assert names(client.get("/api/v1/store/list", {"alphabetic_search": "G"})) == ["Gamma"]
    assert names(api(admin, country=2).get("/api/v1/store/list")) == ["Hidden"]
    assert client.get("/api/v1/store/list", {"orderby": "password;--"}).json()["status"] is True


def test_who_sees_which_stores():
    admin = make("admin", "admin@example.com")
    boss = with_role("supplier", "boss@example.com", Store=["VIEW"])
    other = with_role("supplier", "other@example.com", Store=["VIEW"])
    mine, theirs = shop(boss, "Mine"), shop(other, "Theirs")
    worker = with_role("staff", "w@example.com", Store=["VIEW"])
    StoreStaff.objects.create(store=theirs, user=worker)
    assert sorted(names(api(admin).get("/api/v1/store/list"))) == ["Mine", "Theirs"]
    assert names(api(boss).get("/api/v1/store/list")) == ["Mine"]
    assert names(api(worker).get("/api/v1/store/list")) == ["Theirs"]
    # only an admin can look at one owner's stores; a vendor asking for another's gets nothing of theirs
    assert names(api(admin).get("/api/v1/store/list", {"supplier_id": boss.pk})) == ["Mine"]
    assert names(api(boss).get("/api/v1/store/list", {"supplier_id": other.pk})) == ["Mine"]
    assert api(make("user", "c@example.com")).get("/api/v1/store/list").status_code == 403
    assert api(make("supplier", "norole@example.com")).get("/api/v1/store/list").status_code == 403
    assert APIClient().get("/api/v1/store/list").status_code == 401
    assert mine.pk


def test_drafts_and_nameless_stores():
    admin = make("admin", "admin@example.com")
    boss = make("supplier", "boss@example.com")
    shop(boss, "Live")
    shop(boss, "Draft one", status=False)
    blank = Store.objects.create(created_by=boss.pk, country_id=1)
    StoreAddress.objects.create(store=blank, language_id=1, store_name="  ")
    rows = api(admin).get("/api/v1/store/list", {"orderby": "store_name", "orderto": "asc"}).json()["records"]
    assert [(r["store_name"], r["status"]) for r in rows] == [("", 1), ("Draft one", 0), ("Live", 1)]
    picker = api(admin).get("/api/v1/store/list", {"is_limit": 0, "named": 1})
    assert sorted(names(picker)) == ["Draft one", "Live"]


def test_one_store_in_full():
    admin = make("admin", "admin@example.com")
    boss = make("supplier", "boss@example.com")
    store = shop(boss, "Full")
    for day, st in (("Monday", "open"), ("Sunday", "close")):
        StoreTiming.objects.create(
            store=store,
            language_id=1,
            day=day,
            status=st,
            opening_time=time(9, 0) if st == "open" else None,
            closing_time=time(18, 30) if st == "open" else None,
        )
    StoreBankDetail.objects.create(
        store=store, language_id=1, country_id=1, state_id=1, bank_name="SBI", account_number="123"
    )
    StoreGallery.objects.create(store=store, image_name="front.png", dir_name="store")
    StoreDocument.objects.create(
        increment_id=store.increment_id, doc_type="license", image_name="lic.pdf", dir_name="docs", position=0
    )
    StoreDocument.objects.create(increment_id=store.increment_id, doc_type="store", image_name="s2.png", position=2)
    StoreDocument.objects.create(increment_id=store.increment_id, doc_type="store", image_name="s1.png", position=1)
    StoreDocument.objects.create(
        increment_id=store.increment_id, doc_type="store", image_name="old.png", position=3, is_deleted=True
    )
    StoreDocument.objects.create(increment_id="someone-else", doc_type="license", image_name="not-mine.pdf")
    worker = make("staff", "w@example.com", first="Wendy")
    StaffMember.objects.create(
        user=worker, language_id=1, first_name="Wendy", last_name="Wu", employee_position_name="Cashier"
    )
    StoreStaff.objects.create(store=store, user=worker)

    record = api(admin).get("/api/v1/store/list", {"store_id": store.pk}).json()["records"][0]
    assert record["store_name"] == "Full" and record["address"]["state_name"] == "Kerala"
    assert record["address"]["country_name"] == "India"
    assert record["bank_details"]["bank_name"] == "SBI" and record["bank_details"]["state_name"] == "Kerala"
    assert record["open_hours"] == [
        {"day": "Monday", "status": "open", "from": "09:00", "to": "18:30"},
        {"day": "Sunday", "status": "close", "from": None, "to": None},
    ]
    assert [(i["image_name"], i["url"].endswith("/images/store/front.png")) for i in record["images"]] == [
        ("front.png", True)
    ]
    assert [d["image_name"] for d in record["documents"]["store"]] == ["s1.png", "s2.png"]  # by position, not deleted
    assert [d["image_name"] for d in record["documents"]["business_license"]] == ["lic.pdf"]
    assert record["documents"]["utility_bill"] == []
    assert [(p["first_name"], p["employee_position_name"], p["image_url"]) for p in record["staff"]] == [
        ("Wendy", "Cashier", None)
    ]
    assert all(d["url"] for d in record["documents"]["store"])
    assert "password" not in json.dumps(record)


def test_one_store_is_only_shown_to_those_who_may_see_it():
    boss = with_role("supplier", "boss@example.com", Store=["VIEW"])
    other = with_role("supplier", "other@example.com", Store=["VIEW"])
    theirs = shop(other, "Theirs")
    answer = api(boss).get("/api/v1/store/list", {"store_id": theirs.pk}).json()
    assert answer == {"status": False, "message": "Store not found", "code": 200}
    assert api(boss).get("/api/v1/store/list", {"store_id": "abc"}).json()["message"] == "Store not found"
    assert api(boss, country=2).get("/api/v1/store/list", {"store_id": shop(boss, "Mine").pk}).json()["status"] is False


def test_delete_hides_a_store_only_for_those_who_may():
    admin = make("admin", "admin@example.com")
    boss = with_role("supplier", "boss@example.com", Store=["VIEW", "DELETE"])
    other = with_role("supplier", "other@example.com", Store=["VIEW", "DELETE"])
    viewer = with_role("supplier", "viewer@example.com", Store=["VIEW"])
    mine, theirs, viewers = shop(boss, "Mine"), shop(other, "Theirs"), shop(viewer, "Viewers")

    refused = api(boss).delete(f"/api/v1/store/delete/{theirs.pk}").json()  # Laravel allowed this
    assert refused == {"status": False, "message": "Store not found", "code": 200}
    assert not Store.objects.get(pk=theirs.pk).is_deleted
    assert api(viewer).delete(f"/api/v1/store/delete/{viewers.pk}").status_code == 403
    assert not Store.objects.get(pk=viewers.pk).is_deleted
    done = api(boss).delete(f"/api/v1/store/delete/{mine.pk}").json()
    assert done == {"status": True, "message": "Store has been deleted sucessfully.", "code": 200}
    assert Store.objects.get(pk=mine.pk).is_deleted and StoreAddress.objects.filter(store=mine).exists()
    assert names(api(boss).get("/api/v1/store/list")) == []
    assert api(admin, country=2).delete(f"/api/v1/store/delete/{theirs.pk}").json()["message"] == "Store not found"
    assert api(admin).delete(f"/api/v1/store/delete/{theirs.pk}").json()["status"] is True
    assert api(admin).delete(f"/api/v1/store/delete/{theirs.pk}").json()["message"] == "Store not found"
    assert APIClient().delete(f"/api/v1/store/delete/{theirs.pk}").status_code == 401
