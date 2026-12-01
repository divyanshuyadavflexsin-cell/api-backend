"""Pricing the signed-in shopper's basket for the checkout, the payment preview and the order itself.

Laravel had this calculation three times (`checkout`, `payment_preview`, `payment/place_order`) and the three copies
disagreed (the promo-code copy added tax with the running subtotal, not the line's). Here all of them price the basket
through `cart_payload.build`, the same code that draws the cart, so what the shopper sees is what is charged.
Nothing is read from the browser except which products carry a membership (checked against the real offer, see
`cart_recurrence`), the delivery option and, for "buy now", the product.
"""

from dataclasses import dataclass

from apps.accounts.models import User
from apps.common.storefront import money
from apps.configuration.models import AppSetting
from apps.locations.models import Address, AddressAvailability

from . import cart_payload
from .identity import Owner

EXPRESS = "express_delivery"


@dataclass
class Basket:
    cart: list[dict]
    details: dict
    totals: dict
    delivery_cost: float

    @property
    def total(self) -> float:
        """Goods after discounts (plus express delivery), before tax."""
        return cart_payload.php_round(self.totals["subtotal"] - self.totals["discounts"] + self.delivery_cost)

    @property
    def estimated_total(self) -> float:
        return cart_payload.php_round(self.total + self.totals["taxes"])


def express_cost() -> float:
    row = AppSetting.objects.filter(pk=1).first()
    return float(row.express_delivery_cost) if row else 0.0


def price(
    user: User,
    *,
    offers: dict[int, dict],
    country_id: int,
    language_id: int,
    delivery_option: str = "free",
    only_product: int | None = None,
) -> Basket:
    totals: dict = {}
    records, details = cart_payload.build(
        Owner(user=user),
        saved=False,
        offers=offers,
        country_id=country_id,
        language_id=language_id,
        lat=None,
        lng=None,
        only_product=only_product,
        totals_out=totals,
        extras=False,
    )
    cost = express_cost() if delivery_option == EXPRESS else 0.0
    basket = Basket(records["cart"], details, totals, cost)
    settings_row = AppSetting.objects.filter(pk=1).first()
    # the figures of the checkout / payment preview: plain two-decimal strings (no thousands commas)
    details.update(
        sub_total=money(totals["subtotal"]),
        discounts=money(totals["discounts"]),
        theians_used=money(settings_row.theians_used_cost if settings_row else 0),
        delivery=money(cost) if delivery_option == EXPRESS else "free",
        total=money(basket.total),
        tax_value=money(cart_payload.php_round(totals["taxes"])),
        estimated_total=money(basket.estimated_total),
    )
    return basket


def addresses_of(user: User) -> list[dict]:
    """The shopper's addresses with their opening hours, in the shape the checkout page reads."""
    from apps.locations import address_services

    rows = address_services.listing(user)
    ids = [r["id"] for r in rows]
    hours: dict[int, list[dict]] = {}
    for h in AddressAvailability.objects.filter(address_id__in=ids, is_deleted=False).order_by("id"):
        hours.setdefault(h.address_id, []).append(
            {
                "address_id": h.address_id,
                "day": h.day,
                "opening_time": h.opening_time.strftime("%H:%M:%S") if h.opening_time else None,
                "closing_time": h.closing_time.strftime("%H:%M:%S") if h.closing_time else None,
                "status": h.status in ("true", "1"),
            }
        )
    out = []
    for row in rows:
        row = dict(row)
        row.pop("availablity", None)
        row["availability"] = hours.get(row["id"], [])
        row["country_name"] = "India" if row.get("country_id") == 1 else "Panama"  # Laravel's two-country shortcut
        out.append(row)
    return out


def own_address(user: User, address_id) -> Address | None:
    text = str(address_id or "").strip()
    if not (text.isascii() and text.isdigit() and 0 < len(text) <= 9):
        return None
    return Address.objects.filter(pk=int(text), user=user, is_deleted=False).first()
