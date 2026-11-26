import pytest
from rest_framework.test import APIClient

from apps.locations.models import Bank, BankAccountType, Country, District, Region, State, Township

pytestmark = pytest.mark.django_db


@pytest.fixture
def places(db):
    india = Country.objects.create(id=1, name="India", code="IN", default=True)
    panama = Country.objects.create(id=2, name="Panama", code="PA", default=False)
    Country.objects.create(id=3, name="Gone", is_deleted=True)
    kerala = State.objects.create(name="Kerala", country=india)
    cocle = State.objects.create(name="Coclé", country=panama)
    State.objects.create(name="Chiriquí", country=panama)
    district = District.objects.create(name="Penonomé", country=panama, state=cocle)
    Township.objects.create(name="Pocrí", country=panama, district=district, updated_at="2026-01-01T00:00:00Z")
    Township.objects.create(
        name="Removed", country=panama, district=district, is_deleted=1, updated_at="2026-01-01T00:00:00Z"
    )
    Region.objects.create(
        name="Centro",
        country=panama,
        state=cocle,
        district=district,
        postal_code=1234,
        updated_at="2026-01-01T00:00:00Z",
    )
    return {"kerala": kerala, "cocle": cocle}


def test_countries_are_public_and_hide_deleted_ones(places):
    client = APIClient()
    body = client.get("/api/v1/country/list").json()
    assert body["status"] is True
    assert [c["name"] for c in body["records"]] == ["India", "Panama"]
    assert body["records"][0] == {"id": 1, "name": "India", "code": "IN", "default": True}
    assert [c["name"] for c in client.get("/api/v1/country/list", {"type": "default"}).json()["records"]] == ["India"]
    assert [c["name"] for c in client.get("/api/v1/country/list-all").json()["records"]] == ["India", "Panama"]
    assert [c["name"] for c in client.get("/api/v1/country/list", {"keyword": "pan"}).json()["records"]] == ["Panama"]


def test_states_come_with_their_districts_townships_and_regions(places):
    client = APIClient()
    states = client.get("/api/v1/state_by_country/list", {"country_id": 2}).json()["records"]
    assert [s["name"] for s in states] == ["Chiriquí", "Coclé"]
    cocle = states[1]
    assert cocle["state_name"] == "Coclé"
    assert cocle["districts"] == [
        {
            "id": cocle["districts"][0]["id"],
            "name": "Penonomé",
            "townships": [{"id": cocle["districts"][0]["townships"][0]["id"], "name": "Pocrí"}],
        }
    ]
    assert cocle["regions"][0]["postal_code"] == 1234
    assert [s["name"] for s in client.get("/api/v1/state_by_country/list").json()["records"]] == ["Kerala"]  # default 1
    assert client.get("/api/v1/state_by_country/list", {"country_id": "abc"}).json()["records"][0]["name"] == "Kerala"


def test_account_types_by_country_and_the_name_of_a_stored_value(places):
    from apps.locations.reference_selectors import account_type_name

    one = BankAccountType.objects.create(country_id=1, type="SAVING BANK")
    BankAccountType.objects.create(country_id=2, type="SAVINGS ACCOUNT")
    BankAccountType.objects.create(country_id=2, type="OLD", is_deleted=True)
    client = APIClient()
    assert [r["type"] for r in client.get("/api/v1/account/type/list").json()["records"]] == ["SAVING BANK"]
    posted = client.post("/api/v1/account/type/list", {"country_id": 2}, format="json").json()["records"]
    assert [r["bank_account_type"] for r in posted] == ["SAVINGS ACCOUNT"]
    # the old data holds the id in some rows and the name in others
    assert account_type_name(str(one.pk)) == "SAVING BANK"
    assert account_type_name("CHECKING ACCOUNT") == "CHECKING ACCOUNT"
    assert account_type_name("99") == "99" and account_type_name(None) == ""


def test_banks_by_country_and_the_name_of_a_stored_bank(places):
    from apps.locations.reference_selectors import bank_name

    sbi = Bank.objects.create(country_id=1, name=" State Bank of India ")
    Bank.objects.create(country_id=2, name="Banco General")
    Bank.objects.create(country_id=2, name="Gone", is_deleted=True)
    client = APIClient()
    assert client.get("/api/v1/bank/list").json()["records"] == [{"id": sbi.pk, "bank_name": "State Bank of India"}]
    assert [
        b["bank_name"] for b in client.post("/api/v1/bank/list", {"country_id": 2}, format="json").json()["records"]
    ] == ["Banco General"]
    assert [b["bank_name"] for b in client.get("/api/v1/bank/list", HTTP_COUNTRY_ID="2").json()["records"]] == [
        "Banco General"
    ]
    assert bank_name(str(sbi.pk)) == "State Bank of India"
    assert bank_name("Old Bank Ltd") == "Old Bank Ltd" and bank_name("999") == "999" and bank_name(None) == ""
