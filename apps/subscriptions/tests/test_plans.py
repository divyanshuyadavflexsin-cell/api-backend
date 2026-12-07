import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.configuration.models import GeneralSetting
from apps.locations.models import Country
from apps.payments.tests.fakes import FakeGateway

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def world(db, settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.plans, FakeGateway.plan_product = [], []
    Country.objects.create(id=1, name="India")
    GeneralSetting.objects.create(
        key_name="product_id", value="prod_members", created_at=timezone.now(), updated_at=timezone.now()
    )


def client(user_type):
    who = User.objects.create(email=f"{user_type}@example.com", user_type=user_type, status=1, country_id=1)
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID="1")
    return api


def add(api, **body):
    body = {"nickname": "Gold", "amount": "25", "interval": "month", **body}
    return api.post("/api/v1/admin/add-plan", body, format="json").json()


def test_the_admin_adds_a_plan_on_the_membership_product():
    answer = add(client("admin"))
    assert answer["status"] and answer["message"] == "Added plan successfully."
    assert answer["data"]["unit_amount"] == 2500
    assert answer["data"]["recurring"] == {"interval": "month", "interval_count": 1}
    assert FakeGateway.plan_product == ["prod_members"]


@pytest.mark.parametrize(
    "interval,expected",
    [("week", ("week", 1)), ("quarter", ("month", 3)), ("semiannual", ("month", 6)), ("year", ("year", 1))],
)
def test_every_cycle_becomes_a_cycle_stripe_accepts(interval, expected):
    plan = add(client("admin"), interval=interval)["data"]["recurring"]
    assert (plan["interval"], plan["interval_count"]) == expected


@pytest.mark.parametrize(
    "body",
    [
        {"nickname": ""},
        {"nickname": "x" * 51},
        {"amount": ""},
        {"amount": "abc"},
        {"amount": "0"},
        {"amount": "-5"},
        {"amount": "0.49"},
        {"amount": "1.234"},
        {"amount": "99999999"},
        {"amount": "NaN"},
        {"amount": "Infinity"},
        {"interval": ""},
        {"interval": "day"},
    ],
)
def test_a_bad_plan_is_refused_and_nothing_is_created(body):
    assert add(client("admin"), **body)["status"] is False
    assert FakeGateway.plans == []


def test_a_decimal_amount_is_kept_to_the_cent():
    assert add(client("admin"), amount="9.99")["data"]["unit_amount"] == 999


def test_the_admin_renames_and_switches_off_a_plan_and_vendors_stop_seeing_it():
    admin = client("admin")
    plan = add(admin)["data"]["id"]
    add(admin, nickname="Silver")
    saved = admin.post(
        "/api/v1/admin/update-plan", {"plan_id": plan, "nickname": "Gold Plus", "active": False}, format="json"
    ).json()
    assert saved["status"] and saved["data"]["nickname"] == "Gold Plus" and saved["data"]["active"] is False
    everything = admin.get("/api/v1/admin/get-all-plans").json()["data"]
    assert {p["nickname"] for p in everything} == {"Gold Plus", "Silver"}
    visible = client("vendor").get("/api/v1/admin/plans").json()["data"]
    assert [p["nickname"] for p in visible] == ["Silver"]


@pytest.mark.parametrize("plan_id", ["price_unknown", "prod_members", "../x", "", "price_"])
def test_only_a_plan_of_the_membership_product_can_be_changed(plan_id):
    admin = client("admin")
    add(admin)
    body = {"plan_id": plan_id, "nickname": "Hacked", "active": False}
    assert admin.post("/api/v1/admin/update-plan", body, format="json").json()["status"] is False
    assert FakeGateway.plans[0]["nickname"] == "Gold"


@pytest.mark.parametrize("active", [None, "maybe", 2, [], {}])
def test_active_must_be_a_real_yes_or_no(active):
    admin = client("admin")
    plan = add(admin)["data"]["id"]
    body = {"plan_id": plan, "nickname": "Gold", "active": active}
    assert admin.post("/api/v1/admin/update-plan", body, format="json").json()["status"] is False


def test_without_a_product_the_answer_says_memberships_are_not_set_up():
    GeneralSetting.objects.all().delete()
    answer = add(client("admin"))
    assert answer["status"] is False and "not set up" in answer["message"]


@pytest.mark.parametrize("who", ["vendor", "staff", "sub_admin", "user"])
def test_nobody_but_the_admin_manages_plans(who):
    api = client(who)
    assert (
        api.post(
            "/api/v1/admin/add-plan", {"nickname": "A", "amount": "5", "interval": "year"}, format="json"
        ).status_code
        == 403
    )
    assert (
        api.post(
            "/api/v1/admin/update-plan", {"plan_id": "price_1", "nickname": "A", "active": True}, format="json"
        ).status_code
        == 403
    )
    assert api.get("/api/v1/admin/get-all-plans").status_code == 403
    assert FakeGateway.plans == []


def test_a_customer_cannot_even_list_the_active_plans_and_a_signed_out_caller_is_refused():
    assert client("user").get("/api/v1/admin/plans").status_code == 403
    for method, url in [("get", "admin/plans"), ("get", "admin/get-all-plans"), ("post", "admin/add-plan")]:
        assert getattr(APIClient(), method)(f"/api/v1/{url}").status_code == 401


def test_the_stripe_gateway_sends_the_price_the_admin_chose_and_only_lets_the_name_and_flag_change(settings):
    from types import SimpleNamespace

    from apps.payments.payment_gateway import StripeGateway

    sent = {}

    def price(params):
        sent["create"] = params
        return SimpleNamespace(
            id="price_9", nickname=params["nickname"], unit_amount=params["unit_amount"], currency="usd",
            active=True, recurring=SimpleNamespace(**params["recurring"]),
        )  # fmt: skip

    def update(plan_id, params):
        sent["update"] = (plan_id, params)
        return SimpleNamespace(
            id=plan_id, nickname=params["nickname"], unit_amount=500, currency="usd",
            active=params["active"], recurring=SimpleNamespace(interval="year", interval_count=1),
        )  # fmt: skip

    settings.STRIPE_SECRET_KEY = "sk_test_not_real"
    gateway = StripeGateway()
    gateway.client = SimpleNamespace(v1=SimpleNamespace(prices=SimpleNamespace(create=price, update=update)))
    made = gateway.create_plan(product_id="prod_members", cents=1999, interval="month", count=3, nickname="Quarterly")
    assert sent["create"] == {
        "unit_amount": 1999,
        "currency": "usd",
        "recurring": {"interval": "month", "interval_count": 3},
        "product": "prod_members",
        "nickname": "Quarterly",
    }
    assert made["recurring"] == {"interval": "month", "interval_count": 3}
    gateway.update_plan("price_9", nickname="Renamed", active=False)
    assert sent["update"] == ("price_9", {"nickname": "Renamed", "active": False})
