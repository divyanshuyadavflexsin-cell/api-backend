import json
from types import SimpleNamespace

import pytest
import stripe
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.tokens import issue_token
from apps.locations.models import Country
from apps.payments import payment_gateway
from apps.payments.payment_gateway import GatewayError, StripeGateway
from apps.payments.tests.fakes import FakeGateway

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


@pytest.fixture(autouse=True)
def fake_gateway(settings, db):
    Country.objects.create(id=1, name="India")
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    settings.STRIPE_PUBLISHABLE_KEY = "pk_test_not_real"
    FakeGateway.customers, FakeGateway.created = {}, []


def person(user_type="vendor", email="v@example.com", actions=ALL, module="Payment Methods", **extra):
    permission = [
        {
            "name": module,
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name="V", last_name="W", country_id=1, role=role.pk, **extra
    )


def api(who):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def card(card_id, last4="4242", default=False):
    return {
        "id": card_id,
        "brand": "visa",
        "funding": "credit",
        "last4": last4,
        "exp_month": 12,
        "exp_year": 2030,
        "name": "V W",
        "default": default,
    }


def test_a_user_with_no_stripe_customer_has_no_cards_and_the_customer_is_made_on_the_first_setup():
    user = person()
    assert api(user).get(URL + "get/payment_method").json() == {"status": True, "data": [], "code": 200}
    body = api(user).get(URL + "payment/setup_intent").json()
    assert body["status"] is True and body["client_secret"] == "seti_secret_for_cus_1"
    assert body["publishable_key"] == "pk_test_not_real"
    user.refresh_from_db()
    assert user.stripe_customer_id == "cus_1" and FakeGateway.created == ["v@example.com"]
    api(user).get(URL + "payment/setup_intent")  # the same customer again, not a second one
    assert FakeGateway.created == ["v@example.com"]


def test_cards_are_listed_and_removed_only_from_the_users_own_customer():
    mine = person(stripe_customer_id="cus_mine")
    FakeGateway.customers = {"cus_mine": [card("pm_1"), card("pm_2", "1111", True)], "cus_other": [card("pm_x")]}
    listed = api(mine).get(URL + "get/payment_method").json()["data"]
    assert [(c["id"], c["last4"], c["default"]) for c in listed] == [("pm_1", "4242", False), ("pm_2", "1111", True)]
    # somebody else's card cannot be removed (Laravel detached whatever id it was given)
    refused = api(mine).post(URL + "payment_method/remove", {"payment_method": "pm_x"}, format="json").json()
    assert refused == {"status": False, "message": "Payment method not found.", "code": 200}
    assert len(FakeGateway.customers["cus_other"]) == 1
    done = api(mine).post(URL + "payment_method/remove", {"payment_method": "pm_1"}, format="json").json()
    assert done["status"] is True and [c["id"] for c in FakeGateway.customers["cus_mine"]] == ["pm_2"]
    assert api(mine).post(URL + "payment_method/remove", {}, format="json").json()["message"] == (
        "The payment method field is required."
    )
    assert (
        api(person(email="new@example.com"))
        .post(URL + "payment_method/remove", {"payment_method": "pm_2"}, format="json")
        .json()["message"]
        == "Payment method not found."
    )


def test_the_card_endpoints_need_the_permission_and_a_panel_user():
    viewer = person(actions=["VIEW"], email="view@example.com")
    assert api(viewer).get(URL + "get/payment_method").status_code == 200
    assert api(viewer).get(URL + "payment/setup_intent").status_code == 403  # adding a card needs ADD
    # a shopper uses the cards of their own Stripe customer with no role at all (the storefront checkout needs it)
    assert api(person(user_type="user", email="cust@example.com")).get(URL + "get/payment_method").status_code == 200
    assert (
        api(User.objects.create(email="n@e.com", user_type="vendor", status=1, country_id=1))
        .get(URL + "get/payment_method")
        .status_code
        == 403
    )  # no role, no permission
    assert APIClient().get(URL + "get/payment_method").status_code == 401


class FakeStripe:
    """Just enough of `stripe.StripeClient` for the gateway."""

    def __init__(self, card_owner="cus_1", fail=None):
        self.detached = []
        self.sent = []
        self.fail = fail
        outer = self
        self.v1 = SimpleNamespace(
            customers=SimpleNamespace(
                retrieve=lambda cid: SimpleNamespace(
                    deleted=False, invoice_settings=SimpleNamespace(default_payment_method="pm_1")
                ),
                create=lambda params: SimpleNamespace(id="cus_new"),
            ),
            payment_methods=SimpleNamespace(
                retrieve=lambda pid: SimpleNamespace(customer=card_owner),
                detach=lambda pid: outer.detached.append(pid),
                list=lambda params: SimpleNamespace(
                    data=[
                        SimpleNamespace(
                            id="pm_1",
                            card=SimpleNamespace(
                                brand="visa", funding="credit", last4="4242", exp_month=1, exp_year=2031
                            ),
                            billing_details=SimpleNamespace(name="V W"),
                        )
                    ]
                ),
            ),
            setup_intents=SimpleNamespace(
                create=lambda params: outer.sent.append(params) or SimpleNamespace(client_secret="seti_x")
            ),
            payment_intents=SimpleNamespace(
                create=lambda params, options=None: outer.sent.append(params)
                or SimpleNamespace(
                    id="pi_x", status="succeeded", amount=params["amount"], currency=params["currency"],
                    customer=params["customer"], metadata=params["metadata"],
                )  # fmt: skip
            ),
        )


def gateway(settings, **kwargs):
    settings.STRIPE_SECRET_KEY = "sk_test_not_real"
    g = StripeGateway()
    g.client = FakeStripe(**kwargs)
    return g


def test_the_stripe_gateway_maps_cards_checks_the_owner_and_hides_stripe_errors(settings):
    g = gateway(settings)
    listed = g.list_cards("cus_1")
    assert len(listed) == 1
    flat = {k: listed[0][k] for k in ("id", "brand", "funding", "last4", "exp_month", "exp_year", "name", "default")}
    assert flat == {
        "id": "pm_1",
        "brand": "visa",
        "funding": "credit",
        "last4": "4242",
        "exp_month": 1,
        "exp_year": 2031,
        "name": "V W",
        "default": True,
    }
    # the storefront reads Stripe's own shape: card.last4, billing_details, default_payment_method
    assert listed[0]["card"]["last4"] == "4242" and listed[0]["card"]["exp_year"] == 2031
    assert listed[0]["billing_details"]["name"] == "V W" and listed[0]["default_payment_method"] is True
    assert g.ensure_customer("cus_1", "a@b.c") == "cus_1" and g.ensure_customer(None, "a@b.c") == "cus_new"
    assert g.create_setup_intent("cus_1") == "seti_x"
    # Stripe refuses payment_method_types now; the Dashboard decides, with redirects off
    assert g.client.sent == [
        {"customer": "cus_1", "automatic_payment_methods": {"enabled": True, "allow_redirects": "never"}}
    ]
    g.detach_card("cus_1", "pm_1")
    assert g.client.detached == ["pm_1"]
    with pytest.raises(GatewayError, match="not found"):
        gateway(settings, card_owner="cus_other").detach_card("cus_1", "pm_1")  # not this customer's card

    def explode(params):
        raise stripe.APIConnectionError("secret details about the network")

    broken = gateway(settings)
    broken.client.v1.setup_intents.create = explode
    with pytest.raises(GatewayError) as caught:
        broken.create_setup_intent("cus_1")
    assert str(caught.value) == "The payment service is not available. Please try again later."


def test_start_payment_turns_off_redirect_based_methods_like_the_setup_intent_does(settings):
    """Traced live: `place_order` failed on every attempt with "you must provide a return_url" because the Dashboard
    has redirect-based payment methods on and `start_payment` never told Stripe to leave them out, unlike
    `create_setup_intent`, which already does."""
    g = gateway(settings)
    intent = g.start_payment(
        customer_id="cus_1",
        payment_method_id="pm_1",
        cents=500,
        description="Order abc",
        metadata={"user": "1"},
        key="idem-1",
    )
    assert intent["status"] == "succeeded" and intent["amount"] == 500
    sent = g.client.sent[-1]
    assert sent["automatic_payment_methods"] == {"enabled": True, "allow_redirects": "never"}
    # Stripe's current API refuses all of these (live errors), so none may be sent
    assert "confirmation_method" not in sent and "payment_method_types" not in sent


def test_ensure_customer_makes_a_new_one_when_the_saved_id_is_gone_from_stripe(settings):
    """A `stripe_customer_id` Stripe no longer has (deleted there, or left over from another Stripe account or mode,
    e.g. a key rotation) must not jam every future payment behind the generic "service not available": one real
    failure we traced live (a stale saved customer id) was exactly this."""
    g = gateway(settings)

    def gone(cid):
        raise stripe.InvalidRequestError("No such customer: 'cus_gone'", param="id", code="resource_missing")

    g.client.v1.customers.retrieve = gone
    assert g.ensure_customer("cus_gone", "a@b.c") == "cus_new"

    def broken(cid):
        raise stripe.InvalidRequestError("something else entirely", param="id", code="some_other_code")

    g.client.v1.customers.retrieve = broken
    with pytest.raises(GatewayError, match="not available"):
        g.ensure_customer("cus_gone", "a@b.c")


def test_without_a_stripe_key_the_cards_say_payments_are_not_set_up(settings):
    settings.STRIPE_SECRET_KEY = ""
    settings.PAYMENT_GATEWAY = "apps.payments.payment_gateway.StripeGateway"
    user = person(stripe_customer_id="cus_1")
    assert api(user).get(URL + "get/payment_method").json() == {
        "status": False,
        "message": "Payments are not set up yet.",
        "code": 200,
    }
    assert payment_gateway.get_gateway is not None


def test_a_role_with_subscriptions_but_no_payment_methods_can_use_cards_to_pay_for_a_plan():
    vendor = person(module="Subscriptions", email="s@example.com")
    assert api(vendor).get(URL + "payment/setup_intent").status_code == 200
    assert api(vendor).get(URL + "get/payment_method").status_code == 200
    only_view = person(module="Subscriptions", email="t@example.com", actions=["VIEW"])
    assert api(only_view).get(URL + "get/payment_method").status_code == 200
    assert api(only_view).get(URL + "payment/setup_intent").status_code == 403  # adding still needs ADD
    other = person(module="Chat", email="u@example.com")
    assert api(other).get(URL + "get/payment_method").status_code == 403


def test_intent_view_reads_the_metadata_of_a_real_stripe_object():
    """Live failure: `dict()` of Stripe's own metadata object raised TypeError after the charge had succeeded."""
    from stripe import StripeObject

    from apps.payments.payment_gateway import _intent_view

    meta = StripeObject.construct_from({"user": "7", "fp": "abc"}, "sk_test")
    view = _intent_view(
        SimpleNamespace(id="pi_1", status="succeeded", amount=5, currency="usd", customer="cus_1", metadata=meta)
    )
    assert view["metadata"] == {"user": "7", "fp": "abc"}
