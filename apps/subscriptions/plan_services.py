from apps.configuration.models import GeneralSetting
from apps.payments.payment_gateway import GatewayError, get_gateway


def _product_id() -> str:
    """The one Stripe product every membership plan is a price of (kept in the general settings, as Laravel did)."""
    found = GeneralSetting.objects.filter(key_name="product_id").values_list("value", flat=True).first()
    if not found:
        raise GatewayError("Memberships are not set up.")
    return found


def list_plans(*, active_only: bool) -> list[dict]:
    return get_gateway().list_plans(_product_id(), active_only=active_only)


def add_plan(*, nickname: str, cents: int, interval: str, count: int) -> dict:
    return get_gateway().create_plan(
        product_id=_product_id(), cents=cents, interval=interval, count=count, nickname=nickname
    )


def update_plan(*, plan_id: str, nickname: str, active: bool) -> dict:
    """Only a plan of the membership product can be changed (an admin never edits another price on the account)."""
    gateway = get_gateway()
    if plan_id not in {p["id"] for p in gateway.list_plans(_product_id(), active_only=False)}:
        raise GatewayError("Plan not found.")
    return gateway.update_plan(plan_id, nickname=nickname, active=active)
