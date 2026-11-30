"""Shopping-list endpoints of the storefront (Phase 3).

Everything here is for a signed-in shopper acting on their own lists, except `shopping/list/product/create`: a guest
may add to their guest list too (their `unique_id` names it), as in Laravel."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail, ok
from apps.common.messages import language_of, required, say
from apps.common.storefront import (
    PublicStorefrontView,
    ascii_int,
    body,
    country_id,
    int_list,
    language_id,
    location,
    page_params,
    value,
)

from . import list_reads
from . import list_services as service
from .identity import Owner, owner_of

MAX_NAME = 255
MAX_COMMENT = 1000
MAX_COUNTER = 1_000_000
MAX_PRODUCT_TEXT = 8000  # 500 ids of up to 10 digits and a comma each


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class _List(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"

    def owner(self, request) -> Owner:
        return Owner(user=request.user)


def _name(data, language: str) -> tuple[str | None, str | None]:
    """(name, error message) of the `name` field."""
    raw = data.get("name")
    if raw in (None, ""):
        return None, required("name", language)
    if not isinstance(raw, str):
        return None, say("The name must be a string.", language)
    name = service.text_or_none(raw, MAX_NAME + 1)
    if not name:
        return None, required("name", language)
    if len(name) > MAX_NAME:
        return None, say("The name may not be greater than 255 characters.", language)
    return name, None


class ShoppingListView(_List):
    """GET shopping/list?search=&sort_by=&order_by="""

    def get(self, request):
        keyword = value(request, "search") or value(request, "keyword") or ""
        records = list_reads.lists_of(
            request.user,
            keyword=str(keyword),
            sort_by=str(value(request, "sort_by", "created_at")),
            order_by=str(value(request, "order_by", "desc")),
            language_id=language_id(request),
        )
        return Response({"status": True, "records": records, "code": 200})


class ShoppingListCreateView(_List):
    """POST shopping/list/create {name, is_primary?}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        name, problem = _name(data, language)
        if problem:
            return fail(problem)
        try:
            created = service.create_list(
                self.owner(request),
                name=name,
                primary=service.is_one(data.get("is_primary")),
                country_id=country_id(request),
                language_id=language_id(request),
            )
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(say("List has been created successfully.", language), shopping_list_id=created.pk)


class ShoppingListUpdateView(_List):
    """POST shopping/list/update/{id} {name, is_primary?}"""

    def post(self, request, list_id: int):
        data, language = body(request), _lang(request)
        name, problem = _name(data, language)
        if problem:
            return fail(problem)
        try:
            service.update_list(self.owner(request), list_id, name=name, primary=service.is_one(data.get("is_primary")))
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(say("List has been updated successfully.", language))


class ShoppingListDeleteView(_List):
    """DELETE shopping/list/delete/{id}"""

    def delete(self, request, list_id: int):
        language = _lang(request)
        try:
            service.delete_list(self.owner(request), list_id)
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(say("List has been deleted successfully.", language))


class ShoppingListProductCreateView(PublicStorefrontView):
    """POST shopping/list/product/create {product_id, shopping_list_id?, keyword?, unique_id? (guests)}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        if data.get("product_id") in (None, ""):
            return fail(required("product id", language))
        owner = owner_of(self, request)
        if owner is None:
            return fail(say("unique id field is required", language))
        product_id = ascii_int(data.get("product_id"))
        wanted = data.get("shopping_list_id")
        list_id = ascii_int(wanted) if wanted not in (None, "", 0, "0") else None
        try:
            if product_id is None:
                raise service.ListError("Product not found.")
            if wanted not in (None, "", 0, "0") and list_id is None:
                raise service.ListError("Shopping list not found.")
            shopping_list, product_name = service.add_product(
                owner,
                product_id=product_id,
                list_id=list_id,
                keyword=service.text_or_none(data.get("keyword"), 255),
                country_id=country_id(request),
                language_id=language_id(request),
            )
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(
            say("Product has been added into your shopping list.", language),
            shopping_list_name=shopping_list.name,
            product_name=product_name,
        )


class ShoppingListProductListView(_List):
    """POST shopping/list/product/list {shopping_list_id, keyword?, page?, per_page?, sort_by?, order_by?, lat?}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        if data.get("shopping_list_id") in (None, ""):
            return fail(required("shopping list id", language))
        list_id = ascii_int(data.get("shopping_list_id"))
        try:
            if list_id is None:
                raise service.ListError("Shopping list not found.")
            shopping_list = list_reads.readable_list(request.user, list_id)
        except service.ListError as error:
            return fail(say(str(error), language))
        page, per_page, _ = page_params(request)
        lat, lng = location(request)
        result = list_reads.products_in(
            request.user,
            shopping_list,
            keyword=str(value(request, "keyword", "")),
            sort_by=str(value(request, "sort_by", "created_at")),
            order_by=str(value(request, "order_by", "desc")),
            page=page,
            per_page=per_page,
            country_id=country_id(request),
            language_id=language_id(request),
            lat=lat,
            lng=lng,
        )
        return Response({"status": True, **result, "code": 200})


class RemoveItemView(_List):
    """DELETE remove_item_from_shopping_list/{product id}[/{list id}]: no list id means the primary list."""

    def delete(self, request, product_id: int, list_id: int | None = None):
        language = _lang(request)
        try:
            shopping_list, name = service.remove_product(self.owner(request), product_id=product_id, list_id=list_id)
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(
            say("Product has been deleted successfully from Shopping list.", language),
            shopping_list_name=shopping_list.name,
            product_name=name,
        )


class SetDetailsView(_List):
    """POST shopping/list/set_comment_proirity_needs_has {shopping_list_id, product_id, priority, comment?, ...}
    (the misspelt "proirity" is the Laravel route, kept)."""

    def post(self, request):
        data, language = body(request), _lang(request)
        for field, label in (
            ("shopping_list_id", "shopping list id"),
            ("product_id", "product id"),
            ("priority", "priority"),
        ):
            if data.get(field) in (None, ""):
                return fail(required(label, language))
        list_id, product_id = ascii_int(data.get("shopping_list_id")), ascii_int(data.get("product_id"))
        if list_id is None or product_id is None:
            return fail(say("The shopping list id must be an integer.", language))
        priority = service.PRIORITIES.get(str(data.get("priority")).strip().lower(), "4")
        needs, has = (min(ascii_int(data.get(k)) or 0, MAX_COUNTER) for k in ("needs", "has"))
        try:
            service.set_details(
                self.owner(request),
                list_id=list_id,
                product_id=product_id,
                comment=service.text_or_none(data.get("comment"), MAX_COMMENT),
                priority=priority,
                needs=needs,
                has=has,
            )
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(say("List has been updated successfully.", language))


class ReorderView(_List):
    """POST shopping/list/reorder {shopping_list_id, products: "5,2,9"}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        list_id = ascii_int(data.get("shopping_list_id"))
        if list_id is None:
            return fail(required("shopping list id", language))
        try:
            service.reorder(
                self.owner(request),
                list_id=list_id,
                product_ids=int_list(str(data.get("products") or "")[:MAX_PRODUCT_TEXT], limit=service.MAX_PRODUCTS),
            )
        except service.ListError as error:
            return fail(say(str(error), language))
        return ok(say("Shopping list reordered successfully", language))
