"""The reminder mail of a recurring order (Laravel `RecurringOrderReminder`), in the branded design."""

from html import escape

from apps.common import branded_mail as mail

TEXT = {
    "en": {
        "subject": "Your next recurring order",
        "hello": "Hello {name},",
        "next": "Your next recurring order will be placed on <strong>{date}</strong>.",
        "product": "Product",
        "quantity": "Quantity",
        "frequency": "Frequency",
        "order_id": "Order ID",
        "skip": "Don't need it this time? You can skip the next order or cancel this recurring order before the date "
        "above.",
        "button": "Skip or Cancel",
        "plain": "Your next recurring order of {product} (order {code}) will be placed on {date}. Skip or cancel it "
        "before then: {url}",
        "your_product": "your product",
    },
    "es": {
        "subject": "Tu próximo pedido recurrente",
        "hello": "Hola {name},",
        "next": "Tu próximo pedido recurrente se realizará el <strong>{date}</strong>.",
        "product": "Producto",
        "quantity": "Cantidad",
        "frequency": "Frecuencia",
        "order_id": "ID del pedido",
        "skip": "¿No lo necesitas esta vez? Puedes omitir el próximo pedido o cancelar este pedido recurrente antes de "
        "la fecha indicada.",
        "button": "Omitir o cancelar",
        "plain": "Tu próximo pedido recurrente de {product} (pedido {code}) se realizará el {date}. Omítelo o "
        "cancélalo antes de esa fecha: {url}",
        "your_product": "tu producto",
    },
}
BUTTON = (
    "background:#c26800;color:#ffffff;padding:10px 22px;text-decoration:none;border-radius:4px;display:inline-block;"
)


def send_reminder(
    *, to: str, language: str, name: str, product: str | None, quantity: int, frequency: str | None, code: str,
    date_text: str, manage_url: str,
) -> None:  # fmt: skip
    t = TEXT.get(language, TEXT["en"])
    product = product or t["your_product"]
    rows = [(t["product"], product), (t["quantity"], str(quantity))]
    if frequency:
        rows.append((t["frequency"], frequency))
    rows.append((t["order_id"], code))
    table = (
        '<table width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e5e5e5;margin:10px 0;">'
        + "".join(
            f'<tr><td style="color:#767676;padding:6px;">{escape(k)}</td><td style="padding:6px;">'
            f"<strong>{escape(v)}</strong></td></tr>"
            for k, v in rows
        )
        + "</table>"
    )
    body = (
        mail.greeting(t["hello"].format(name=name or ""))
        + mail.paragraph(t["next"].format(date=escape(date_text)))
        + table
        + mail.paragraph(escape(t["skip"]))
        + f'<p style="text-align:center;padding:10px 0;"><a href="{escape(manage_url)}" style="{BUTTON}">'
        f"{escape(t['button'])}</a></p>"
    )
    mail.send(
        subject=t["subject"],
        to=to,
        language=language,
        text=t["plain"].format(product=product, code=code, date=date_text, url=manage_url),
        body_html=body,
    )
