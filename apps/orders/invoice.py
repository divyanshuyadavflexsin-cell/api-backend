"""`GET order/invoice/<custom order id>`: the shopper's own order as a PDF (storefront Phase A).

Laravel built the PDF from `invoice.blade.php`, saved it under one fixed file name, pushed it to S3 and returned the
link. Differences, on purpose:
- only the shopper's own order is found (Laravel found any order by its id);
- the totals are the ones stored with the order (what was paid), not a sum of quantity x price that ignored the
  discount, the tax and the delivery fee;
- every PDF has its own random file name, and an older PDF of the same order is replaced, so nothing piles up and
  nobody can guess another shopper's link.
"""

import re
import uuid
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.catalog.models import ProductDescription
from apps.common.files import stored_file_url
from apps.locations.models import Address

from . import pickup_services
from .models import Order, OrderItem

INVOICE_DIR_NAME = "invoices"
SAFE_ID = re.compile(r"[^A-Za-z0-9_-]+")
LABELS = {
    "en": {
        "title": "Invoice",
        "order": "Order ID",
        "date": "Date",
        "item": "Item",
        "qty_price": "Quantity x Price",
        "sub_total": "Sub-total",
        "discount": "Discount",
        "tax": "Estimated tax",
        "delivery": "Delivery",
        "free": "Free",
        "total": "Total",
        "pickup": "Self pickup",
        "receiver": "Receiver",
        "id_no": "Identification No.",
        "pickup_date": "Date",
        "pickup_from": "From",
        "pickup_to": "To",
    },
    "es": {
        "title": "Factura",
        "order": "Pedido",
        "date": "Fecha",
        "item": "Artículo",
        "qty_price": "Cantidad x Precio",
        "sub_total": "Subtotal",
        "discount": "Descuento",
        "tax": "Impuesto estimado",
        "delivery": "Envío",
        "free": "Gratis",
        "total": "Total",
        "pickup": "Retiro en tienda",
        "receiver": "Receptor",
        "id_no": "N.º de identificación",
        "pickup_date": "Fecha",
        "pickup_from": "Desde",
        "pickup_to": "Hasta",
    },
}


def find_order(user, custom_order_id: str) -> Order | None:
    """The shopper's own order by its public id; an unknown id and somebody else's order look the same."""
    text = str(custom_order_id or "").strip()[:100]
    if not text:
        return None
    return Order.objects.filter(custom_order_id=text, user=user, is_deleted=False).first()


def _money(value, currency: str) -> str:
    return f"{float(value or 0):,.2f} {(currency or '').upper()}".strip()


def _names(item_rows: list[OrderItem], language_id: int) -> dict[int, str]:
    """Product name in the shopper's language, any other language when that one is missing."""
    found: dict[int, str] = {}
    rows = ProductDescription.objects.filter(product_id__in={i.product_id for i in item_rows}).order_by("id")
    for row in rows:
        if row.product_name and (row.product_id not in found or row.language_id == language_id):
            found[row.product_id] = row.product_name
    return found


def _lines(*parts: str | None) -> str:
    return "<br/>".join(escape(p) for p in parts if p and str(p).strip())


def _place(order: Order, user, labels: dict) -> tuple[str, str]:
    """Left and right blocks above the table: the delivery address, or the self pickup person and time."""
    if order.is_self_pickup == 1:
        pickup = pickup_services.mine(user)
        if pickup is None:
            return escape(labels["pickup"]), ""
        left = _lines(
            labels["pickup"],
            pickup.receiver,
            pickup.receiver_email,
            f"{labels['id_no']}: {pickup.identification_no}" if pickup.identification_no else None,
        )
        right = _lines(
            f"{labels['pickup_date']}: {pickup.pickup_date}" if pickup.pickup_date else None,
            f"{labels['pickup_from']}: {pickup.pickup_from}" if pickup.pickup_from else None,
            f"{labels['pickup_to']}: {pickup.pickup_to}" if pickup.pickup_to else None,
        )
        return left, right
    address = (
        Address.objects.select_related("country", "state").filter(pk=order.address_id, user=user).first()
        if order.address_id
        else None
    )
    if address is None:
        return "", ""
    state = address.state.name if address.state_id else address.state_name
    left = _lines(
        address.address,
        ", ".join(p for p in (address.city, state) if p),
        ", ".join(p for p in (address.country.name if address.country_id else None, address.zip_code) if p),
    )
    return left, _lines(address.full_name, address.mobile)


def build_pdf(order: Order, user, *, language: str, language_id: int) -> bytes:
    labels = LABELS.get(language, LABELS["en"])
    items = list(OrderItem.objects.filter(order=order).order_by("id"))
    names = _names(items, language_id)
    currency = order.currency or ""

    base = getSampleStyleSheet()["Normal"]
    body = ParagraphStyle("body", parent=base, fontName="Helvetica", fontSize=10, leading=14)
    head = ParagraphStyle("head", parent=body, fontName="Helvetica-Bold")
    title = ParagraphStyle("title", parent=head, fontSize=22, leading=26, textColor=colors.HexColor("#232f3f"))
    right = ParagraphStyle("right", parent=body, alignment=2)

    created = order.created_at.strftime("%B %d, %Y") if order.created_at else ""
    story = [
        Paragraph(escape(labels["title"]), title),
        Spacer(1, 4 * mm),
        Paragraph(f"{escape(labels['order'])}: {escape(order.custom_order_id or '')}", body),
        Paragraph(f"{escape(labels['date'])}: {escape(created)}", body),
        Spacer(1, 6 * mm),
    ]
    left_block, right_block = _place(order, user, labels)
    story.append(Table([[Paragraph(left_block, body), Paragraph(right_block, right)]], colWidths=[95 * mm, 85 * mm]))
    story.append(Spacer(1, 8 * mm))

    rows = [[Paragraph(labels["item"], head), Paragraph(labels["qty_price"], head), Paragraph(labels["total"], head)]]
    for item in items:
        quantity = max(1, int(item.quantity or 0))
        line = float(item.price or 0)  # what was paid for the line, as stored with the order
        rows.append(
            [
                Paragraph(escape(names.get(item.product_id) or f"#{item.product_id}"), body),
                Paragraph(f"{int(item.quantity or 0)} x {line / quantity:,.2f}", body),
                Paragraph(_money(line, currency), right),
            ]
        )
    paid = order.total_amount if order.total_amount is not None else order.amount
    fee = float(order.delivery_fee or 0)
    summary = [
        (labels["sub_total"], _money(order.amount, currency)),
        (labels["discount"], _money(order.discount_price, currency)),
        (labels["tax"], _money(order.estimated_tax, currency)),
        (labels["delivery"], _money(fee, currency) if fee > 0 else labels["free"]),
    ]
    for name, amount in summary:
        rows.append(["", Paragraph(escape(name), body), Paragraph(escape(amount), right)])
    rows.append(["", Paragraph(escape(labels["total"]), head), Paragraph(escape(_money(paid, currency)), right)])

    table = Table(rows, colWidths=[90 * mm, 50 * mm, 40 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                ("LINEBELOW", (0, 0), (-1, len(items)), 0.5, colors.HexColor("#dddddd")),
                ("LINEABOVE", (1, -1), (-1, -1), 1.2, colors.HexColor("#999999")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(table)

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm).build(story)
    return buffer.getvalue()


def save_pdf(order: Order, pdf: bytes) -> str:
    """Stores the PDF and returns its public URL. An older PDF of the same order is removed first."""
    stem = SAFE_ID.sub("_", order.custom_order_id or str(order.pk))[:60]
    folder = settings.UPLOAD_ROOT / INVOICE_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"invoice-{stem}-*.pdf"):
        old.unlink(missing_ok=True)
    name = f"invoice-{stem}-{uuid.uuid4().hex}.pdf"
    (folder / name).write_bytes(pdf)
    return stored_file_url(name, INVOICE_DIR_NAME) or ""


def create(user, custom_order_id: str, *, language: str, language_id: int) -> str | None:
    """The link of a fresh invoice PDF, or None when the shopper has no such order."""
    order = find_order(user, custom_order_id)
    if order is None:
        return None
    return save_pdf(order, build_pdf(order, user, language=language, language_id=language_id))
