from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Product, ProductDescription
from apps.common.api import ListParams, laravel_datetime
from apps.vendors.models import StoreAddress

from .models import PromoCode, PromoCodeProduct, Recurrence
from .schedules import next_schedules
from .scopes import promo_codes_visible_to

SORTABLE = {"id", "name", "coupon_code", "start_date", "end_date", "value", "status", "created_at", "type"}


def _products(promo_ids: list[int], language_id: int) -> dict[int, list[dict]]:
    """The products of each promo code, with their name, SKU and store name."""
    links = list(
        PromoCodeProduct.objects.filter(promo_code_id__in=promo_ids).values_list("promo_code_id", "product_id")
    )
    product_ids = {p for _, p in links}
    products = {p.pk: p for p in Product.objects.filter(pk__in=product_ids)}
    names = dict(
        ProductDescription.objects.filter(product_id__in=product_ids, language_id=language_id).values_list(
            "product_id", "product_name"
        )
    )
    stores = dict(
        StoreAddress.objects.filter(
            store_id__in={p.store_id for p in products.values()}, language_id=language_id
        ).values_list("store_id", "store_name")
    )
    out: dict[int, list[dict]] = {}
    for promo_id, product_id in sorted(links, key=lambda link: link[1]):
        product = products.get(product_id)
        if product is None:
            continue
        out.setdefault(promo_id, []).append(
            {
                "id": product.pk,
                "product_id": product.pk,
                "sku": product.product_sku,
                "product_name": names.get(product.pk),
                "store_id": product.store_id,
                "store_name": stores.get(product.store_id),
            }
        )
    return out


def custom_recurrence_days() -> dict[str, int]:
    return {r.title.strip().lower(): r.days for r in Recurrence.objects.all()}


def records(promos: list[PromoCode], language_id: int, *, schedule_count: int = 50) -> list[dict]:
    products = _products([p.pk for p in promos], language_id)
    custom = custom_recurrence_days()
    today = timezone.localdate()
    out = []
    for p in promos:
        items = products.get(p.pk, [])
        out.append(
            {
                "id": p.pk,
                "user_id": p.user_id,
                "name": p.name,
                "coupon_code": p.coupon_code,
                "description": p.description,
                "type": p.type,
                "value": str(p.value),
                "max_value": str(p.max_value) if p.max_value is not None else None,
                "max_frequency": p.max_frequency,
                "max_user_frequency": p.max_user_frequency,
                "start_date": laravel_datetime(p.start_date),
                "end_date": laravel_datetime(p.end_date),
                "recurrence": p.recurrence,
                "recurring_days": p.recurring_days,
                "country_id": p.country_id,
                "language_id": p.language_id,
                "product_ids": [i["id"] for i in items],
                "products": items,
                "status": bool(p.status),
                "next_schedules": next_schedules(p, custom, today, schedule_count),
                "created_at": laravel_datetime(p.created_at),
                "updated_at": laravel_datetime(p.updated_at),
            }
        )
    return out


def list_promo_codes(*, user, params: ListParams, language_id: int) -> tuple[list[dict], int]:
    qs = promo_codes_visible_to(user)
    if params.keyword:
        word = params.keyword
        qs = qs.filter(Q(name__icontains=word) | Q(coupon_code__icontains=word) | Q(description__icontains=word))
    if params.alphabet:
        qs = qs.filter(name__istartswith=params.alphabet)
    total = qs.count()
    column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    return records(page, language_id, schedule_count=5), total


def get_promo_code(*, user, promo_id: int, language_id: int) -> dict | None:
    promo = promo_codes_visible_to(user).filter(pk=promo_id).first()
    return records([promo], language_id)[0] if promo else None


def recurrence_options() -> list[dict]:
    return [{"id": r.pk, "title": r.title, "days": r.days} for r in Recurrence.objects.order_by("id")]
