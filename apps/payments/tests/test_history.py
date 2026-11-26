import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language
from apps.payments.payment_gateway import StripeGateway
from apps.payments.tests.fakes import FakeGateway
from apps.subscriptions.models import Subscription

pytestmark = pytest.mark.django_db
URL = "/api/v1/admin/payment-history"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


@pytest.fixture(autouse=True)
def fake_gateway(settings, db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.customers, FakeGateway.invoices = {}, {}


def person(user_type, email, actions=ALL, country=1, **extra):
    permission = [
        {
            "name": "Subscriptions",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email,
        user_type=user_type,
        status=1,
        first_name="V",
        last_name="W",
        country_id=country,
        role=role.pk,
        **extra,
    )


def api(who, country=1):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID=str(country))
    return client


def invoice(n, status="paid"):
    return {
        "invoice_id": f"in_{n}",
        "transaction_id": f"pi_{n}",
        "subscription_id": "sub_1",
        "amount": "10.00",
        "currency": "usd",
        "status": status,
        "plan_nickname": "Gold",
        "plan_interval": "month",
        "invoice_url": f"https://stripe.example/{n}",
        "invoice_pdf": f"https://stripe.example/{n}.pdf",
        "paid_at": "2026-11-01 10:00:00",
        "created_at": "2026-11-01 09:00:00",
    }


def test_a_vendor_sees_their_own_invoices_page_by_page_and_never_another_vendors():
    vera, wes = (
        person("supplier", "v@e.com", stripe_customer_id="cus_v"),
        person("supplier", "w@e.com", stripe_customer_id="cus_w"),
    )
    FakeGateway.invoices = {"cus_v": [invoice(n) for n in range(1, 6)], "cus_w": [invoice(99)]}
    body = api(vera).get(URL + "?per_page=2&page=3").json()
    assert body["status"] is True and body["paginate"][0]["total_records"] == 5
    assert [r["invoice_id"] for r in body["records"]] == ["in_5"]
    assert api(vera).get(URL + f"?user_id={wes.pk}").json()["message"] == "User not found."
    assert api(vera).get(URL + f"?user_id={vera.pk}").json()["status"] is True  # asking for yourself is fine


def test_without_a_stripe_customer_the_saved_subscriptions_are_listed():
    vera = person("supplier", "v@e.com")
    now = timezone.now()
    Subscription.objects.create(
        user=vera,
        stripe_subscription_id="sub_9",
        stripe_customer_id="",
        stripe_plan_id="p",
        plan_nickname="Silver",
        plan_amount=25,
        plan_amount_currency="usd",
        plan_interval="year",
        plan_interval_count=1,
        payer_email="v@e.com",
        plan_period_start=now,
        plan_period_end=now + timedelta(days=365),
        status="active",
        created_at=now,
        updated_at=now,
    )
    (row,) = api(vera).get(URL).json()["records"]
    assert (row["plan_nickname"], row["amount"], row["status"], row["invoice_url"]) == (
        "Silver",
        "25.00",
        "active",
        None,
    )


def test_a_staff_member_sees_the_history_of_their_vendor_and_an_admin_can_name_a_vendor_of_the_country():
    vera = person("supplier", "v@e.com", stripe_customer_id="cus_v")
    pana = person("supplier", "p@e.com", country=2, stripe_customer_id="cus_p")
    staff = person("staff", "s@e.com")
    StaffMember.objects.create(user=staff, country_id=1, language_id=1, created_by=vera.pk)
    FakeGateway.invoices = {"cus_v": [invoice(1)], "cus_p": [invoice(2)]}
    assert [r["invoice_id"] for r in api(staff).get(URL).json()["records"]] == ["in_1"]
    admin = User.objects.create(email="a@e.com", user_type="admin", status=1, country_id=1)
    assert [r["invoice_id"] for r in api(admin).get(URL + f"?user_id={vera.pk}").json()["records"]] == ["in_1"]
    assert api(admin).get(URL + f"?user_id={pana.pk}").json()["message"] == "User not found."  # another country


def test_the_history_needs_the_subscriptions_permission_and_a_panel_user():
    assert api(person("supplier", "v@e.com")).get(URL).status_code == 200
    no_role = User.objects.create(email="n@e.com", user_type="supplier", status=1, country_id=1)
    assert api(no_role).get(URL).status_code == 403
    assert api(person("user", "c@e.com")).get(URL).status_code == 403
    assert APIClient().get(URL).status_code == 401


def test_the_stripe_gateway_reads_an_invoice_whichever_api_version_shaped_it(settings):
    settings.STRIPE_SECRET_KEY = "sk_test_not_real"
    line = SimpleNamespace(
        description="Gold plan", price=SimpleNamespace(nickname="Gold", recurring=SimpleNamespace(interval="month"))
    )
    old_style = SimpleNamespace(
        id="in_1",
        payment_intent="pi_1",
        subscription="sub_1",
        amount_paid=1250,
        currency="usd",
        status="paid",
        lines=SimpleNamespace(data=[line]),
        hosted_invoice_url="https://h",
        invoice_pdf="https://p",
        status_transitions=SimpleNamespace(paid_at=1_700_000_000),
        created=1_700_000_000,
    )
    bare = SimpleNamespace(
        id="in_2", amount_paid=0, currency="usd", status="open", lines=SimpleNamespace(data=[]), created=0
    )
    gateway = StripeGateway()
    gateway.client = SimpleNamespace(
        v1=SimpleNamespace(
            invoices=SimpleNamespace(
                list=lambda params: SimpleNamespace(auto_paging_iter=lambda: iter([old_style, bare]))
            )
        )
    )
    first, second = gateway.list_invoices("cus_1")
    assert (first["amount"], first["plan_nickname"], first["plan_interval"], first["paid_at"]) == (
        "12.50",
        "Gold plan",
        "month",
        "2023-11-14 22:13:20",
    )
    assert (first["invoice_url"], first["transaction_id"], first["subscription_id"]) == ("https://h", "pi_1", "sub_1")
    assert (second["amount"], second["plan_nickname"], second["paid_at"], second["created_at"]) == (
        "0.00",
        None,
        None,
        None,
    )
