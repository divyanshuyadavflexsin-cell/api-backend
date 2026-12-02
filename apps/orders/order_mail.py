"""The mails of a new order (storefront Phase A), in the same branded design as every other mail.

- the pickup code mail (Laravel `SelfPickupOtp`): order, who picks up and when, the code as text and as a QR picture,
  the products with their prices, the totals and the stores to pick up from;
- the "New Products Ordered" mail to each store's e-mail address (Laravel `OrderNotify`).

Laravel sent plain text from here after the first rewrite; the look of the old mails is back. A mail that cannot go
never undoes the order: the caller catches everything."""

# ruff: noqa: E501

import logging
from collections import Counter
from html import escape
from io import BytesIO

import segno

from apps.catalog.models import Product, ProductDescription
from apps.common import branded_mail as mail
from apps.vendors.models import Store, StoreAddress

from . import pickup_services
from .models import Order, OrderItem

log = logging.getLogger(__name__)
QR_CID = "pickup-otp-qr"

TEXT = {
    "en": {
        "subject": "Your pickup OTP for order",
        "hello": "Hello",
        "intro": "Your order has been placed for self pickup. Show the OTP or the QR code below at the pickup counter "
        "to collect your order.",
        "order_id": "Order ID",
        "order_date": "Order date",
        "pickup_by": "Pickup person",
        "identification_no": "ID number",
        "pickup_on": "Pickup date",
        "pickup_time": "Pickup time",
        "otp": "Pickup OTP",
        "scan": "Or let our staff scan this QR code",
        "warning": "Do not share this OTP with anyone other than the pickup staff.",
        "items": "Your order",
        "product": "Product",
        "qty": "Qty",
        "unit_price": "Unit price",
        "price": "Price",
        "item_id": "Item ID",
        "sold_by": "Sold by",
        "sub_total": "Subtotal",
        "discounts": "Discounts",
        "tax": "Tax",
        "total": "Total paid",
        "pickup_from": "Pick up from",
        "phone": "Phone",
        "vendor_subject": "New Products Ordered",
        "vendor_hello": "Hello,",
        "vendor_body": "You have {what} ordered on Pantheia. Please sign in to see the order and prepare it.",
        "one": "1 new product",
        "many": "{n} new products",
    },
    "es": {
        "subject": "Tu OTP de recogida para el pedido",
        "hello": "Hola",
        "intro": "Tu pedido ha sido realizado para recogida en tienda. Muestra el OTP o el código QR a continuación en "
        "el mostrador de recogida para retirar tu pedido.",
        "order_id": "ID del pedido",
        "order_date": "Fecha del pedido",
        "pickup_by": "Persona que recoge",
        "identification_no": "Número de identificación",
        "pickup_on": "Fecha de recogida",
        "pickup_time": "Horario de recogida",
        "otp": "OTP de recogida",
        "scan": "O deja que nuestro personal escanee este código QR",
        "warning": "No compartas este OTP con nadie más que el personal de recogida.",
        "items": "Tu pedido",
        "product": "Producto",
        "qty": "Cant.",
        "unit_price": "Precio unitario",
        "price": "Precio",
        "item_id": "ID del artículo",
        "sold_by": "Vendido por",
        "sub_total": "Subtotal",
        "discounts": "Descuentos",
        "tax": "Impuestos",
        "total": "Total pagado",
        "pickup_from": "Recoger en",
        "phone": "Teléfono",
        "vendor_subject": "Nuevos productos pedidos",
        "vendor_hello": "Hola,",
        "vendor_body": "Tienes {what} pedidos en Pantheia. Inicia sesión para ver el pedido y prepararlo.",
        "one": "1 producto nuevo",
        "many": "{n} productos nuevos",
    },
}
CELL = "border-top:1px solid #e5e5e5;padding:6px;"
LABEL = "color:#767676;padding:6px;"


def _text(language: str) -> dict:
    return TEXT.get(language, TEXT["en"])


def qr_png(code: str) -> bytes:
    """The code as a QR picture (high error correction, as in Laravel)."""
    out = BytesIO()
    segno.make(str(code), error="h").save(out, kind="png", scale=8, border=4)
    return out.getvalue()


def _money(value) -> str:
    return f"${float(value or 0):,.2f}"


def _names(item_rows: list[OrderItem], language_id: int | None) -> dict[int, str]:
    found: dict[int, str] = {}
    rows = ProductDescription.objects.filter(product_id__in={i.product_id for i in item_rows}).order_by("id")
    for row in rows:
        if row.product_name and (row.product_id not in found or row.language_id == language_id):
            found[row.product_id] = row.product_name
    return found


def _stores(store_ids: set[int], language_id: int | None) -> dict[int, dict]:
    """Name, address and phone of each store, the name in the shopper's language when there is one."""
    out: dict[int, dict] = {}
    for sid, mobile in Store.objects.filter(pk__in=store_ids).values_list("pk", "mobile"):
        out[sid] = {"name": "", "address": "", "mobile": mobile or ""}
    rows = StoreAddress.objects.filter(store_id__in=store_ids, is_deleted=False).order_by("id")
    for row in rows:
        entry = out.get(row.store_id)
        if entry is None or (entry["name"] and row.language_id != language_id):
            continue
        entry["name"] = row.store_name or entry["name"]
        entry["address"] = ", ".join(
            p for p in (row.address_line_1 or row.address_1, row.address_2, row.city, row.township) if p
        )
    return out


def _row(label: str, value: str, strong: bool = False) -> str:
    shown = f"<strong>{escape(value)}</strong>" if strong else escape(value)
    return f'<tr><td style="{LABEL}">{escape(label)}</td><td style="padding:6px;">{shown}</td></tr>'


def pickup_mail_parts(order: Order, user, language: str, language_id: int | None) -> tuple[str, str, str]:
    """(subject, plain text, HTML body) of the pickup code mail."""
    t = _text(language)
    pickup = pickup_services.mine(user)
    items = list(OrderItem.objects.filter(order=order).order_by("id"))
    names = _names(items, language_id)
    products = Product.objects.in_bulk({i.product_id for i in items})
    stores = _stores({p.store_id for p in products.values() if p.store_id}, language_id)

    who = (pickup.receiver if pickup and pickup.receiver else None) or user.first_name or ""
    facts = ""
    if order.created_at:
        facts += _row(t["order_date"], order.created_at.strftime("%d %b %Y, %I:%M %p"))
    if pickup:
        if pickup.receiver:
            facts += _row(t["pickup_by"], pickup.receiver)
        if pickup.identification_no:
            facts += _row(t["identification_no"], pickup.identification_no)
        if pickup.pickup_date:
            facts += _row(t["pickup_on"], str(pickup.pickup_date), strong=True)
        if pickup.pickup_from or pickup.pickup_to:
            facts += _row(t["pickup_time"], f"{pickup.pickup_from or ''} - {pickup.pickup_to or ''}", strong=True)

    lines = ""
    for item in items:
        quantity = max(1, int(item.quantity or 0))
        shop = stores.get(getattr(products.get(item.product_id), "store_id", None), {}).get("name")
        details = f"<br/>{escape(t['item_id'])}: {escape(str(item.custom_order_item_id or item.pk))}"
        if shop:
            details = f"<br/>{escape(t['sold_by'])}: {escape(shop)}" + details
        lines += (
            f'<tr><td style="{CELL}"><strong>{escape(names.get(item.product_id) or "#" + str(item.product_id))}'
            f'</strong><span style="color:#767676;font-size:12px;line-height:18px;">{details}</span></td>'
            f'<td align="center" valign="top" style="{CELL}">{int(item.quantity or 0)}</td>'
            f'<td align="right" valign="top" style="{CELL}">{_money(float(item.price or 0) / quantity)}</td>'
            f'<td align="right" valign="top" style="{CELL}">{_money(item.price)}</td></tr>'
        )
    head = "".join(
        f'<td style="color:#767676;padding:6px;" align="{a}">{escape(t[k])}</td>'
        for k, a in (("product", "left"), ("qty", "center"), ("unit_price", "right"), ("price", "right"))
    )
    paid = order.total_amount if order.total_amount is not None else order.amount
    totals = "".join(
        f'<tr><td align="right" style="color:#767676;padding:4px;">{escape(t[k])}</td>'
        f'<td align="right" width="110" style="padding:4px;">{v}</td></tr>'
        for k, v in (
            ("sub_total", _money(order.amount)),
            ("discounts", "-" + _money(order.discount_price)),
            ("tax", _money(order.estimated_tax)),
        )
    ) + (
        f'<tr><td align="right" style="padding:4px;"><strong>{escape(t["total"])}</strong></td>'
        f'<td align="right" style="padding:4px;"><strong>{_money(paid)}</strong></td></tr>'
    )
    places = "".join(
        f'<tr><td style="{CELL if n else "padding:6px;"}"><strong>{escape(s["name"])}</strong>'
        + (f"<br/>{escape(s['address'])}" if s["address"] else "")
        + (f"<br/>{escape(t['phone'])}: {escape(s['mobile'])}" if s["mobile"] else "")
        + "</td></tr>"
        for n, s in enumerate(v for v in stores.values() if v["name"])
    )

    box = 'width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e5e5e5;margin:10px 0;"'
    body = (
        mail.greeting(f"{t['hello']} {who},".replace(" ,", ","))
        + mail.paragraph(escape(t["intro"]))
        + f"<table {box}>{_row(t['order_id'], order.custom_order_id or '', strong=True)}{facts}</table>"
        f'<p style="text-align:center;color:#767676;margin:20px 0 5px;">{escape(t["otp"])}</p>'
        '<p style="text-align:center;font-size:32px;font-weight:bold;letter-spacing:8px;color:#c26800;margin:0 0 20px;">'
        f"{escape(str(order.pickup_otp))}</p>"
        f'<p style="text-align:center;color:#767676;margin:0 0 5px;">{escape(t["scan"])}</p>'
        f'<p style="text-align:center;margin:0 0 20px;"><img src="cid:{QR_CID}" width="220" height="220" '
        f'alt="{escape(str(order.pickup_otp))}" style="display:inline-block;" /></p>'
        f'<p style="color:#767676;font-size:12px;">{escape(t["warning"])}</p>'
        + (
            f'<p style="font-size:16px;margin:25px 0 5px;"><strong>{escape(t["items"])}</strong></p>'
            f"<table {box.replace('margin:10px 0', 'margin:0 0 10px;font-size:13px')}>"
            f'<tr bgcolor="#f5f5f5">{head}</tr>{lines}</table>'
            f'<table width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;margin:0 0 10px;">{totals}</table>'
            if items
            else ""
        )
        + (
            f'<p style="font-size:16px;margin:25px 0 5px;"><strong>{escape(t["pickup_from"])}</strong></p>'
            f"<table {box.replace('margin:10px 0', 'margin:0 0 10px;font-size:13px')}>{places}</table>"
            if places
            else ""
        )
    )
    subject = f"{t['subject']} {order.custom_order_id}"
    plain = (
        f"{t['intro']}\n\n{t['order_id']}: {order.custom_order_id}\n{t['otp']}: {order.pickup_otp}\n\n{t['warning']}"
    )
    return subject, plain, body


def send_pickup_code(order: Order, user, language: str, language_id: int | None) -> None:
    """The pickup code goes to the pickup person's address when it is a real one, else to the account holder."""
    pickup = pickup_services.mine(user)
    to = pickup.receiver_email if pickup and "@" in (pickup.receiver_email or "") else user.email
    if not to or not order.pickup_otp:
        return
    subject, plain, body = pickup_mail_parts(order, user, language, language_id)
    mail.send(
        subject=subject,
        to=to,
        language=language,
        text=plain,
        body_html=body,
        inline_images={QR_CID: qr_png(order.pickup_otp)},
    )


def send_to_stores(order: Order, language: str = "en") -> None:
    """One "New Products Ordered" mail for each store of the order, saying how many of its products were ordered."""
    t = _text(language)
    counts = Counter(
        Product.objects.filter(orderitem__order=order, store_id__isnull=False).values_list("store_id", flat=True)
    )
    for store in Store.objects.filter(pk__in=list(counts)).exclude(email__isnull=True).exclude(email=""):
        n = counts[store.pk]
        what = t["one"] if n == 1 else t["many"].format(n=n)
        sentence = t["vendor_body"].format(what=what)
        try:
            mail.send(
                subject=t["vendor_subject"],
                to=store.email,
                language=language,
                text=f"{t['vendor_hello']} {sentence}",
                body_html=mail.greeting(t["vendor_hello"]) + mail.paragraph(escape(sentence)),
            )
        except Exception:  # noqa: BLE001 - one store's bad address must not stop the other stores
            log.exception("new-order mail to store %s failed (order %s)", store.pk, order.pk)
