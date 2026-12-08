from dataclasses import replace

from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView

from apps.authn.policy import can, requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import attribute_product_services as services

MAX_SUGGESTIONS = 20


def _int(value) -> int | None:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


class _AssignAttribute(APIView):
    """Changing which products have an attribute needs the right to edit attributes AND to edit products (the products
    it touches are still only the ones the user may see)."""

    policy = requires("Product Attribute", "EDIT")
    product_action = "EDIT"

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not can(request.user, "Product", self.product_action):
            raise PermissionDenied


class AttributeProductSearchView(_AssignAttribute):
    """GET product/attribute/products/search: products to pick from, marked when the attribute is already on them."""

    product_action = "VIEW"

    def get(self, request):
        attribute_id = _int(request.query_params.get("attribute_id"))
        if not attribute_id:
            return fail("The attribute id field is required.")
        # with lakhs of products nothing is listed until something is typed, and a page is never large
        if not str(request.query_params.get("keyword") or "").strip():
            return list_response([], 0)
        params = ListParams.from_request(request)
        params = replace(params, per_page=min(params.per_page, MAX_SUGGESTIONS))
        try:
            records, total = services.search(
                request.user,
                attribute_id=attribute_id,
                country_id=country_id_from(request),
                params=params,
            )
        except services.AttributeProductError as error:
            return fail(str(error))
        return list_response(records, total)


class AttributeProductAddView(_AssignAttribute):
    """POST product/attribute/products/add: puts the attribute on one product or several (`product_ids`)."""

    def post(self, request):
        attribute_id = _int(request.data.get("attribute_id"))
        raw = request.data.get("product_ids")
        ids = [_int(x) for x in raw] if isinstance(raw, list) else [_int(request.data.get("product_id"))]
        if not attribute_id:
            return fail("The attribute id field is required.")
        if not ids or not all(ids):
            return fail("The product id field is required.")
        try:
            added = services.add_many(
                request.user, attribute_id=attribute_id, product_ids=ids, country_id=country_id_from(request)
            )
        except services.AttributeProductError as error:
            return fail(str(error))
        return ok("Product added to the attribute." if added == 1 else f"{added} products added to the attribute.")


class AttributeProductRemoveView(_AssignAttribute):
    """POST product/attribute/products/remove: takes the attribute (and its picked values) off a product."""

    def post(self, request):
        attribute_id, product_id = _int(request.data.get("attribute_id")), _int(request.data.get("product_id"))
        if not attribute_id:
            return fail("The attribute id field is required.")
        if not product_id:
            return fail("The product id field is required.")
        try:
            services.remove(
                request.user, attribute_id=attribute_id, product_id=product_id, country_id=country_id_from(request)
            )
        except services.AttributeProductError as error:
            return fail(str(error))
        return ok("Product removed from the attribute.")
