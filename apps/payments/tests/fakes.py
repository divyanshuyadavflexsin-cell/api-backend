"""A gateway that keeps cards in memory, so no test talks to Stripe."""

from apps.payments.payment_gateway import GatewayError


class FakeGateway:
    customers: dict[str, list[dict]] = {}
    invoices: dict[str, list[dict]] = {}
    created: list[str] = []

    def ensure_customer(self, customer_id, email):
        if customer_id and customer_id in self.customers:
            return customer_id
        new = f"cus_{len(self.customers) + 1}"
        self.customers[new] = []
        self.created.append(email)
        return new

    def create_setup_intent(self, customer_id):
        return f"seti_secret_for_{customer_id}"

    def list_cards(self, customer_id):
        return list(self.customers.get(customer_id, []))

    def detach_card(self, customer_id, payment_method_id):
        cards = self.customers.get(customer_id, [])
        if payment_method_id not in [c["id"] for c in cards]:
            raise GatewayError("Payment method not found.")
        self.customers[customer_id] = [c for c in cards if c["id"] != payment_method_id]

    def list_invoices(self, customer_id):
        return list(self.invoices.get(customer_id, []))

    # ---- Phase 4: attach / update / default ----
    owners: dict[str, str | None] = {}  # card id -> customer id ("" or missing = not attached)
    defaults: dict[str, str] = {}
    updated: list[tuple] = []
    subscription_cards: dict[str, str] = {}

    def find_card(self, payment_method_id):
        for customer, cards in self.customers.items():
            if payment_method_id in [c["id"] for c in cards]:
                return {"id": payment_method_id, "customer": customer}
        if payment_method_id in self.owners:
            return {"id": payment_method_id, "customer": self.owners[payment_method_id]}
        return None

    def attach_card(self, customer_id, payment_method_id):
        self.customers.setdefault(customer_id, []).append({"id": payment_method_id, "last4": "4242"})
        self.owners[payment_method_id] = customer_id

    def update_card(self, payment_method_id, *, billing, expiry):
        self.updated.append((payment_method_id, billing, expiry))
        return {"id": payment_method_id, "last4": "4242", **expiry, "name": billing.get("name")}

    def set_default_card(self, customer_id, payment_method_id):
        self.defaults[customer_id] = payment_method_id

    def set_subscription_card(self, subscription_id, payment_method_id):
        self.subscription_cards[subscription_id] = payment_method_id

    charges: dict[str, dict] = {}

    def charge_of(self, payment_intent_id):
        return self.charges.get(payment_intent_id)

    # ---- Phase 4: paying an order ----
    intents: dict[str, dict] = {}
    started: list[dict] = []
    refunds: list[str] = []
    memberships: list[dict] = []
    next_status = "succeeded"  # what the next payment answers: succeeded | requires_action
    decline: str | None = None
    fail_membership = False

    def start_payment(self, *, customer_id, payment_method_id, cents, description, metadata, key):
        if self.decline:
            raise GatewayError(self.decline)
        intent = {
            "id": f"pi_{len(self.intents) + 1}",
            "status": self.next_status,
            "amount": cents,
            "currency": "usd",
            "customer": customer_id,
            "metadata": dict(metadata),
            "client_secret": f"pi_{len(self.intents) + 1}_secret",
            "requires_action": self.next_status == "requires_action",
        }
        self.intents[intent["id"]] = intent
        self.started.append({"intent": intent, "pm": payment_method_id, "key": key, "description": description})
        return dict(intent)

    def read_payment(self, payment_intent_id):
        if payment_intent_id not in self.intents:
            raise GatewayError("Payment method not found.")
        return dict(self.intents[payment_intent_id])

    def confirm_payment(self, payment_intent_id):
        intent = self.intents[payment_intent_id]
        intent["status"], intent["requires_action"] = "succeeded", False
        return dict(intent)

    def refund_payment(self, payment_intent_id):
        self.refunds.append(payment_intent_id)

    subscriptions: dict[str, dict | None] = {}  # id -> {status, next_billing_ts}; None = gone from the provider

    def read_subscription(self, subscription_id):
        if subscription_id == "boom":
            raise GatewayError("The payment service is not available. Please try again later.")
        return self.subscriptions.get(subscription_id)

    delayed: list[tuple] = []
    cancelled: list[str] = []
    changed: list[dict] = []

    def delay_subscription(self, subscription_id, next_ts):
        if subscription_id == "boom":
            raise GatewayError("The payment service is not available. Please try again later.")
        self.delayed.append((subscription_id, next_ts))

    def cancel_subscription(self, subscription_id):
        if subscription_id == "boom":
            raise GatewayError("The payment service is not available. Please try again later.")
        self.cancelled.append(subscription_id)

    def change_membership(self, subscription_id, **kwargs):
        if subscription_id == "boom":
            raise GatewayError("The payment service is not available. Please try again later.")
        found = self.subscriptions.get(subscription_id)
        if found is None or found["status"] in ("canceled", "incomplete_expired"):
            return None
        self.changed.append({"subscription": subscription_id, **kwargs})
        return dict(found)

    def start_membership(self, **kwargs):
        if self.fail_membership:
            raise GatewayError("The payment service is not available. Please try again later.")
        self.memberships.append(kwargs)
        return f"sub_{len(self.memberships)}"
