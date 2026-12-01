"""Phase 4: the storefront's own cards: list, update, make default (a shopper has no role; the card is theirs)."""

from datetime import date

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.locations.models import Country
from apps.payments.tests.fakes import FakeGateway
from apps.subscriptions.models import Subscription

pytestmark = pytest.mark.django_db
URL = "/api/v1/"


@pytest.fixture(autouse=True)
def fake_gateway(settings, db):
    Country.objects.create(id=1, name="India")
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.customers, FakeGateway.created = {}, []
    FakeGateway.owners, FakeGateway.defaults, FakeGateway.updated, FakeGateway.subscription_cards = {}, {}, [], {}


def shopper(email="s@example.com", **extra):
    return User.objects.create(email=email, user_type="user", status=1, first_name="S", country_id=1, **extra)


def api(who=None):
    client = APIClient()
    if who is not None:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def post(who, path, data):
    return api(who).post(URL + path, data, format="json")


def test_a_shopper_needs_a_token_and_a_panel_user_still_needs_the_permission():
    assert post(None, "payment_method/update", {"payment_method": "pm_1"}).status_code == 401
    assert post(None, "make-default-payment-method", {"payment_method": "pm_1"}).status_code == 401
    staff = User.objects.create(email="st@example.com", user_type="vendor", status=1, country_id=1)
    assert post(staff, "make-default-payment-method", {"payment_method": "pm_1"}).status_code == 403


def test_make_default_attaches_a_new_card_creates_the_customer_and_sets_the_default():
    user = shopper()
    FakeGateway.owners = {"pm_new": ""}
    body = post(user, "make-default-payment-method", {"payment_method": "pm_new"}).json()
    assert body == {"status": True, "message": "Your default payment method updated successfully", "code": 200}
    user.refresh_from_db()
    assert user.stripe_customer_id == "cus_1" and FakeGateway.defaults == {"cus_1": "pm_new"}
    assert FakeGateway.owners["pm_new"] == "cus_1"
    # the old name of the field is accepted too
    body = post(user, "make-default-payment-method", {"payment_method_id": "pm_new"}).json()
    assert body["status"] is True


def test_make_default_refuses_another_customers_card_and_unknown_or_missing_cards():
    user = shopper(stripe_customer_id="cus_mine")
    FakeGateway.customers = {"cus_mine": [], "cus_other": [{"id": "pm_x", "last4": "1"}]}
    refused = post(user, "make-default-payment-method", {"payment_method": "pm_x"}).json()
    assert refused["status"] is False and refused["message"] == "Payment method not found."
    assert FakeGateway.defaults == {}
    assert post(user, "make-default-payment-method", {"payment_method": "pm_ghost"}).json()["status"] is False
    missing = post(user, "make-default-payment-method", {}).json()
    assert missing["message"] == "The payment method id field is required when payment method is not present."
    assert post(user, "make-default-payment-method", {"payment_method": "a b"}).json()["status"] is False
    es = post(user, "make-default-payment-method", {"payment_method": "pm_x", "language_code": "es"}).json()
    assert es["status"] is False


def test_update_changes_billing_and_expiry_of_the_users_own_card_only():
    user = shopper(stripe_customer_id="cus_mine")
    FakeGateway.customers = {"cus_mine": [{"id": "pm_1", "last4": "4242"}], "cus_other": [{"id": "pm_x", "last4": "1"}]}
    year = date.today().year + 1
    body = post(
        user,
        "payment_method/update",
        {
            "payment_method": "pm_1",
            "name": "Jo Doe",
            "city": "Pune",
            "exp_month": 11,
            "exp_year": year,
            "set_default": "true",
        },
    ).json()
    assert body["status"] is True and body["message"] == "Payment method updated successfully."
    pm, billing, expiry = FakeGateway.updated[0]
    assert pm == "pm_1" and billing["name"] == "Jo Doe" and billing["email"] == "s@example.com"
    assert expiry == {"exp_month": 11, "exp_year": year}
    assert FakeGateway.defaults == {"cus_mine": "pm_1"}
    other = post(user, "payment_method/update", {"payment_method": "pm_x", "name": "X"}).json()
    assert other == {"status": False, "message": "Payment method does not belong to this user.", "code": 200}
    assert len(FakeGateway.updated) == 1


def test_update_validates_the_input_and_needs_a_stripe_customer():
    user = shopper(stripe_customer_id="cus_mine")
    FakeGateway.customers = {"cus_mine": [{"id": "pm_1", "last4": "4242"}]}
    year = date.today().year
    for bad in (
        {"payment_method": "pm_1", "exp_month": 13, "exp_year": year + 1},
        {"payment_method": "pm_1", "exp_month": 5, "exp_year": year - 1},
        {"payment_method": "pm_1", "exp_month": 5},
        {"payment_method": "pm_1", "email": "not-mail"},
        {"payment_method": "pm_1", "name": "n" * 300},
        {"payment_method": "pm_1", "exp_month": "٣", "exp_year": year + 1},
    ):
        assert post(user, "payment_method/update", bad).json()["status"] is False, bad
    nothing = post(user, "payment_method/update", {"payment_method": "pm_1"}).json()
    assert nothing["message"] == "No updatable fields provided."
    assert post(user, "payment_method/update", {}).json()["message"] == "The payment method field is required."
    assert FakeGateway.updated == []
    nobody = shopper("n@example.com")
    assert post(nobody, "payment_method/update", {"payment_method": "pm_1", "name": "A"}).json()["message"] == (
        "Stripe customer not found for this user."
    )


def test_update_can_move_one_membership_to_the_card_but_only_the_users_own():
    user = shopper(stripe_customer_id="cus_mine")
    FakeGateway.customers = {"cus_mine": [{"id": "pm_1", "last4": "4242"}]}
    mine = Subscription.objects.create(
        user=user,
        stripe_subscription_id="sub_mine",
        stripe_customer_id="cus_mine",
        stripe_plan_id="p",
        plan_amount=1,
        plan_amount_currency="usd",
        plan_interval="month",
        plan_interval_count=1,
        plan_period_start=timezone.now(),
        plan_period_end=timezone.now(),
        created_at=timezone.now(),
        updated_at=timezone.now(),
    )
    other = User.objects.create(email="o@example.com", user_type="user", status=1, country_id=1)
    Subscription.objects.create(
        user=other,
        stripe_subscription_id="sub_theirs",
        stripe_customer_id="cus_o",
        stripe_plan_id="p",
        plan_amount=1,
        plan_amount_currency="usd",
        plan_interval="month",
        plan_interval_count=1,
        plan_period_start=timezone.now(),
        plan_period_end=timezone.now(),
        created_at=timezone.now(),
        updated_at=timezone.now(),
    )
    refused = post(user, "payment_method/update", {"payment_method": "pm_1", "subscription_id": "sub_theirs"}).json()
    assert refused["message"] == "Subscription not found for this user." and FakeGateway.subscription_cards == {}
    done = post(user, "payment_method/update", {"payment_method": "pm_1", "subscription_id": "sub_mine"}).json()
    assert done["status"] is True and FakeGateway.subscription_cards == {"sub_mine": "pm_1"}
    mine.refresh_from_db()
    assert mine.payment_method == "pm_1" and FakeGateway.defaults == {"cus_mine": "pm_1"}
