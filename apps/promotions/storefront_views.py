from rest_framework.response import Response

from apps.catalog.models import Product
from apps.common.storefront import PublicStorefrontView, ascii_int, body
from apps.vendors.models import Store

from .recurring_selectors import offers_for

MAX_PRODUCTS = 50


def _failed(message: str, code: int = 422) -> Response:
    """This endpoint has always answered `{status, message, data}` with the real HTTP code (Laravel RecurringPromo)."""
    return Response({"status": False, "message": message, "data": None, "error": None}, status=code)


class PromosByProductsView(PublicStorefrontView):
    """POST recurring-promos/by-products {product_id | product_ids: []}: the membership offers of those products.

    Public, as on the product page. Only products that are on sale are accepted, so a draft cannot be probed."""

    def post(self, request):
        data = body(request)
        raw = data.get("product_ids") if data.get("product_ids") not in (None, "") else None
        if raw is None and data.get("product_id") in (None, ""):
            return _failed("The product id field is required when product ids is not present.")
        if raw is not None and (not isinstance(raw, list) or not raw):
            return _failed("The product ids must be an array with at least 1 item.")
        items = raw if raw is not None else [data.get("product_id")]
        ids = [ascii_int(i) for i in items]
        if any(i is None or i < 1 for i in ids):
            return _failed("The selected product ids are invalid.")
        ids = list(dict.fromkeys(ids))[:MAX_PRODUCTS]  # a longer cart is cut, not refused (a cart is never this long)

        # A cart may hold a product that is no longer on sale: it simply has no offers. It must not hide the offers of
        # the others (and a draft still reveals nothing: only live products are looked at).
        live = dict(
            Product.objects.filter(
                pk__in=ids, is_deleted=False, status=True, store__is_deleted=False, store__status=True
            ).values_list("pk", "store_id")
        )
        ids = [i for i in ids if i in live]
        if not ids:
            return Response({"status": True, "message": "Recurring promo offers fetched successfully", "data": []})
        vendors = list(
            Store.objects.filter(pk__in=set(live.values()))
            .exclude(created_by=0)
            .values_list("created_by", flat=True)
            .distinct()
        )
        return Response(
            {
                "status": True,
                "message": "Recurring promo offers fetched successfully",
                "data": offers_for(ids, vendors),
            }
        )
