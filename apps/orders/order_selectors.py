"""Reading orders for the admin: the list of order items and the details of one order.

Laravel joined five tables and then ran about ten more queries for every row (the product, the store, the attributes
one by one, the customer, the address, the payment, an order summary). Here a page of items is read first, then the
products, stores, customers, addresses, payments and attribute names in one query each."""

from datetime import timedelta
from decimal import Decimal

from django.db.models import OuterRef, Q, QuerySet
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.category_selectors import clean_image_name
from apps.catalog.models import AttributeDescription, AttributeValueDescription, ProductDescription
from apps.catalog.product_selectors import english_first
from apps.common.api import ListParams, laravel_datetime
from apps.common.files import stored_file_url
from apps.common.php_serialize import read_attribute_choices
from apps.locations.models import Address, Language
from apps.payments.models import Payment
from apps.vendors.models import StoreAddress

from .models import OrderItem, SelfPickup
from .order_scopes import order_items_visible_to

# What the status filter chips send, and the groups the old API also understood.
STATUS_GROUPS = {
    "open": ("ordered", "packed", "shipped"),
    "close": ("delivered",),
    "cancel": ("cancelled",),
}


def english_id() -> int:
    language = Language.objects.filter(language_code="en").only("id").first()
    return language.id if language else 1


def money(value) -> str | None:
    return None if value is None else f"{Decimal(value):.2f}"


def unit_price(item) -> str:
    """The price of one unit. Laravel stores the price of the whole line on an order item (an order's total is the sum
    of them), so a unit costs the line divided by the quantity."""
    return money(item.price / item.quantity if item.quantity else item.price)


def visible_items(user, country_id: int, language_id: int) -> QuerySet:
    product_name = english_first(ProductDescription, language_id, "product_name", product=OuterRef("product_id"))
    store_name = english_first(StoreAddress, language_id, "store_name", store=OuterRef("product__store_id"))
    return (
        order_items_visible_to(user, country_id)
        .select_related("order", "product")
        .annotate(product_name=product_name, store_name=store_name)
    )


def list_order_items(
    *, user, country_id: int, params: ListParams, status: str = "", store_id: int | None = None, days: int = 0
) -> tuple[list[dict], int]:
    language_id = english_id()
    qs = visible_items(user, country_id, language_id)
    if status in STATUS_GROUPS:
        qs = qs.filter(status__in=STATUS_GROUPS[status])
    elif status:
        qs = qs.filter(status=status)
    if store_id:
        qs = qs.filter(product__store_id=store_id)
    if days:
        qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=days))
    if params.keyword:
        qs = qs.filter(
            Q(order__custom_order_id__icontains=params.keyword)
            | Q(product_name__icontains=params.keyword)
            | Q(store_name__icontains=params.keyword)
        )
    total = qs.count()
    page = list(qs.order_by("-id")[params.offset : params.offset + params.per_page])
    return _records(page, language_id), total


def _images(product_ids: set[int], language_id: int) -> dict[int, dict]:
    out: dict[int, dict] = {}
    rows = ProductDescription.objects.filter(product_id__in=product_ids).order_by("id")
    for d in rows:
        if d.product_id not in out or d.language_id == language_id:
            image = clean_image_name(d.featured_image_name)
            out[d.product_id] = {"image": image, "dir": d.featured_dir_name}
    return {pid: {"url": stored_file_url(v["image"], v["dir"] or "store_documents")} for pid, v in out.items()}


def _customers(user_ids: set[int]) -> dict[int, User]:
    return {u.pk: u for u in User.objects.filter(pk__in=user_ids)}


def _payments(ids: set[int]) -> dict[int, Payment]:
    return {p.pk: p for p in Payment.objects.filter(pk__in=ids)}


def full_name(user: User | None) -> str:
    return f"{user.first_name or ''} {user.last_name or ''}".strip() if user else ""


def _records(items: list[OrderItem], language_id: int) -> list[dict]:
    images = _images({i.product_id for i in items}, language_id)
    customers = _customers({i.order.user_id for i in items})
    payments = _payments({i.order.payment_id for i in items})
    out = []
    for item in items:
        order = item.order
        payment = payments.get(order.payment_id)
        out.append(
            {
                "id": item.pk,
                "custom_order_item_id": item.custom_order_item_id,
                "order_id": order.pk,
                "custom_order_id": order.custom_order_id,
                "status": item.status,
                "is_self_pickup": bool(order.is_self_pickup),
                "quantity": item.quantity,
                "price": unit_price(item),
                "line_total": money(item.price),
                "currency": item.currency,
                "product": {
                    "id": item.product_id,
                    "name": item.product_name,
                    "sku": item.product.product_sku,
                    "image_url": (images.get(item.product_id) or {}).get("url"),
                },
                "store_name": item.store_name or "",
                "customer_name": full_name(customers.get(order.user_id)),
                "payment_type": payment.payment_type if payment else None,
                "ordered_at": laravel_datetime(order.created_at),
            }
        )
    return out


def _attributes(choices: list[tuple[int, int]], language_id: int) -> list[dict]:
    """The name and value of each attribute the item was bought with, in the wanted language (else any)."""
    if not choices:
        return []
    attribute_ids = {a for a, _ in choices}
    names: dict[int, str] = {}
    for d in AttributeDescription.objects.filter(attribute_id__in=attribute_ids).order_by("id"):
        if d.attribute_id not in names or d.language_id == language_id:  # the wanted language wins, else any
            names[d.attribute_id] = d.attribute_name
    values: dict[tuple[int, int], str] = {}
    for d in AttributeValueDescription.objects.filter(attribute_id__in=attribute_ids).order_by("id"):
        key = (d.attribute_id, d.attribute_value_id)
        if key not in values or d.language_id == language_id:
            values[key] = d.attribute_value_name
    return [
        {"attribute_name": names.get(a, ""), "attribute_value": values.get((a, v), "")}
        for a, v in choices
        if a in names
    ]


def _pickup(order) -> dict | None:
    """The receiver of a self pickup order. The old table does not point at the order, so it is the customer's
    latest pickup record made before the order (Laravel took their FIRST one ever, whatever the order)."""
    row = (
        SelfPickup.objects.filter(user_id=order.user_id)
        .filter(Q(created_at__lte=order.created_at) | Q(created_at__isnull=True))
        .order_by("-created_at", "-id")
        .first()
    ) or SelfPickup.objects.filter(user_id=order.user_id).order_by("-id").first()
    if row is None:
        return None
    return {
        "receiver": row.receiver,
        "receiver_email": row.receiver_email,
        "identification_no": row.identification_no,
        "calling_code": row.calling_code,
        "phone_number": row.phone_number,
        "pickup_date": row.pickup_date.isoformat() if row.pickup_date else None,
        "pickup_from": row.pickup_from.strftime("%H:%M") if row.pickup_from else None,
        "pickup_to": row.pickup_to.strftime("%H:%M") if row.pickup_to else None,
    }


def _delivery_address(order) -> dict | None:
    address = Address.objects.filter(pk=order.address_id).select_related("country", "state").first()
    if address is None:
        return None
    return {
        "full_name": address.full_name,
        "address": address.address,
        "address_1": address.address_1,
        "landmark": address.landmark,
        "neighborhood": address.neighborhood,
        "township": address.township,
        "city": address.city,
        "state_name": address.state.name if address.state_id else address.state_name,
        "country_name": address.country.name if address.country_id else "",
        "zip_code": address.zip_code,
        "calling_code": address.calling_code,
        "mobile": address.mobile,
    }


def order_detail(*, user, country_id: int, custom_order_id: str) -> dict | None:
    """One order with the items the user may see, or None when there is none (not found, or not theirs)."""
    language_id = english_id()
    items = list(
        visible_items(user, country_id, language_id).filter(order__custom_order_id=custom_order_id).order_by("id")
    )
    if not items:
        return None
    order = items[0].order
    customer = User.objects.filter(pk=order.user_id).first()
    payment = Payment.objects.filter(pk=order.payment_id).first()
    images = _images({i.product_id for i in items}, language_id)
    self_pickup = bool(order.is_self_pickup)
    return {
        "order": {
            "id": order.pk,
            "custom_order_id": order.custom_order_id,
            "ordered_at": laravel_datetime(order.created_at),
            "amount": money(order.amount),
            "discount_price": money(order.discount_price),
            "estimated_tax": money(order.estimated_tax),
            "delivery_fee": money(order.delivery_fee),
            "total_amount": money(order.total_amount),
            "currency": order.currency,
            "payment_type": payment.payment_type if payment else None,
            "payment_status": payment.status if payment else None,
            "is_self_pickup": self_pickup,
            "store_name": items[0].store_name or "",
        },
        "items": [
            {
                "id": i.pk,
                "custom_order_item_id": i.custom_order_item_id,
                "product_id": i.product_id,
                "product_name": i.product_name,
                "sku": i.product.product_sku or i.product.gtin,
                "image_url": (images.get(i.product_id) or {}).get("url"),
                "store_name": i.store_name or "",
                "quantity": i.quantity,
                "price": unit_price(i),
                "line_total": money(i.price),
                "currency": i.currency,
                "status": i.status,
                "attributes": _attributes(read_attribute_choices(i.order_storage), language_id),
                "dates": {
                    "packed": laravel_datetime(i.packedDate),
                    "shipped": laravel_datetime(i.shipDate),
                    "in_transit": laravel_datetime(i.inTransitDate),
                    "delivered": laravel_datetime(i.deliveredDate),
                    "cancelled": laravel_datetime(i.cancelDate),
                },
            }
            for i in items
        ],
        "customer": {
            "first_name": customer.first_name if customer else "",
            "last_name": customer.last_name if customer else "",
            "email": customer.email if customer else "",
            "calling_code": customer.calling_code if customer else "",
            "mobile": customer.mobile if customer else "",
            "address": None if self_pickup else _delivery_address(order),
            "self_pickup": _pickup(order) if self_pickup else None,
        },
    }
