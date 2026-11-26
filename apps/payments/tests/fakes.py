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
