import json

from django.db.models import Q

from apps.accounts.models import User
from apps.accounts.role_selectors import owner_ids_named, person_names
from apps.catalog.models import Product, ProductDescription
from apps.common.api import ListParams, laravel_datetime
from apps.common.search import each_word
from apps.vendors.models import StoreAddress, UserBusinessDetail

from .models import Recurrence, RecurringPromo
from .recurring import ids_in
from .recurring_scopes import recurring_promos_visible_to

SORTABLE = {"id", "name", "start_date", "value", "type", "status", "created_at"}


def _stored(promo: RecurringPromo) -> dict[str, list[int]]:
    """{"store id": [product ids]}, as saved. Laravel saved most rows twice-encoded (a JSON text inside JSON), so a
    text that decodes to a text is decoded once more. New rows are saved plainly; Laravel reads both."""
    try:
        data = json.loads(promo.product_json or "{}")
        if isinstance(data, str):
            data = json.loads(data)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): [int(i) for i in v if str(i).isdigit()] for k, v in data.items() if isinstance(v, list)}


def product_ids_of(promo: RecurringPromo) -> list[int]:
    return [i for ids in _stored(promo).values() for i in ids]


class _Lookups:
    """Everything the rows of one page need, read in a few queries instead of a few per row."""

    def __init__(self, promos: list[RecurringPromo], language_id: int):
        self.recurrences = {r.pk: {"id": r.pk, "title": r.title, "days": r.days} for r in Recurrence.objects.all()}
        product_ids = {i for p in promos for i in product_ids_of(p)}
        names = dict(
            ProductDescription.objects.filter(product_id__in=product_ids, language_id=language_id).values_list(
                "product_id", "product_name"
            )
        )
        self.products = {
            pk: (names.get(pk), sku)
            for pk, sku in Product.objects.filter(pk__in=product_ids).values_list("pk", "product_sku")
        }
        store_ids = {int(s) for p in promos for s in _stored(p)}
        self.stores = dict(
            StoreAddress.objects.filter(store_id__in=store_ids, language_id=language_id).values_list(
                "store_id", "store_name"
            )
        )
        owner_ids = [p.user_id for p in promos if p.user_id]
        self.owners = {u.pk: u for u in User.objects.filter(pk__in=owner_ids)}
        self.names = person_names(owner_ids)
        self.business = {
            b.user_id: b for b in UserBusinessDetail.objects.filter(user_id__in=owner_ids, is_deleted=False)
        }


def _record(promo: RecurringPromo, look: _Lookups) -> dict:
    ids = [i for i in ids_in(promo.recurrence) if i in look.recurrences]  # one that was deleted is not shown
    owner = look.owners.get(promo.user_id)
    business = look.business.get(promo.user_id)
    return {
        "id": promo.pk,
        "name": promo.name,
        "start_date": promo.start_date.isoformat() if promo.start_date else None,
        "value": str(promo.value),
        "type": promo.type,
        "firstvalue": str(promo.firstvalue),
        "firsttype": promo.firsttype,
        "recurrence": ",".join(str(i) for i in ids),
        "recurrence_ids": ids,
        "recurrence_details": [look.recurrences[i] for i in ids if i in look.recurrences],
        "status": promo.status,
        "product_ids": product_ids_of(promo),
        "product_json": [
            {
                "store_id": int(store_id),
                "store_name": look.stores.get(int(store_id)),
                "products": [
                    {
                        "product_id": i,
                        "product_name": look.products.get(i, (None, None))[0],
                        "product_sku": look.products.get(i, (None, None))[1],
                    }
                    for i in product_ids
                ],
            }
            for store_id, product_ids in _stored(promo).items()
        ],
        "vendor": {
            "vendor_id": promo.user_id,
            "vendor_name": look.names.get(str(promo.user_id), ""),
            "user_type": ("vendor" if owner.user_type == "supplier" else owner.user_type) if owner else None,
            "email": owner.email if owner else None,
            "business_name": business.business_name if business else None,
            "store_name": business.store_name if business else None,
        },
        "created_at": laravel_datetime(promo.created_at),
    }


def records(promos: list[RecurringPromo], language_id: int) -> list[dict]:
    look = _Lookups(promos, language_id)
    return [_record(p, look) for p in promos]


def list_recurring_promos(*, user, params: ListParams, language_id: int) -> tuple[list[dict], int]:
    qs = recurring_promos_visible_to(user).filter(
        user__is_deleted=False, user__user_type__in=["admin", "sub_admin", "supplier"]
    )
    if params.keyword:

        def one(word: str) -> Q:
            owners = [int(i) for i in owner_ids_named(word)]
            by_business = UserBusinessDetail.objects.filter(
                Q(business_name__icontains=word) | Q(store_name__icontains=word)
            ).values("user_id")
            return (
                Q(name__icontains=word)
                | Q(user_id__in=owners)
                | Q(user__email__icontains=word)
                | Q(user_id__in=by_business)
            )

        qs = qs.filter(each_word(params.keyword, one))
    total = qs.count()
    column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    return records(page, language_id), total


def get_recurring_promo(*, user, promo_id: int, language_id: int) -> dict | None:
    promo = recurring_promos_visible_to(user).filter(pk=promo_id).first()
    return records([promo], language_id)[0] if promo else None
