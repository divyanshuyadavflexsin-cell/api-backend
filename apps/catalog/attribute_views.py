from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import attribute_selectors as selectors
from . import attribute_services as services


def _missing(data, *fields: tuple[str, str]) -> str | None:
    """Laravel's `required` rule and its message ("The attribute name field is required.")."""
    for key, label in fields:
        if not str(data.get(key) or "").strip():
            return f"The {label} field is required."
    return None


class AttributeListView(APIView):
    """GET product/attribute/list: attributes with their values and the product they belong to."""

    # Called by the attribute list, and by the category add and category tree screens (they list attributes too).
    policy = requires("Product Attribute", "VIEW", ("Category", "VIEW"), ("Category", "ADD"), ("Category", "EDIT"))

    def get(self, request, attribute_id: int | None = None):
        wanted = attribute_id or int(request.query_params.get("attribute_id") or 0) or None
        records, total = selectors.list_attributes(
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            attribute_id=wanted,
        )
        return list_response(records, total)


class AttributeCreateView(APIView):
    policy = requires("Product Attribute", "ADD")

    def post(self, request):
        if error := _missing(request.data, ("type", "type"), ("attribute_name", "attribute name")):
            return fail(error)
        services.create_attribute(
            user=request.user,
            type=request.data["type"],
            name=request.data["attribute_name"],
            country_id=country_id_from(request),
            from_language=request.data.get("from_language") or "en",
            product_id=int(request.data["product_id"]) if str(request.data.get("product_id") or "").isdigit() else None,
        )
        return ok("Product attribute has been created successfully.")


class AttributeUpdateView(APIView):
    policy = requires("Product Attribute", "EDIT")

    def post(self, request, attribute_id: int):
        if error := _missing(request.data, ("type", "type"), ("attribute_name", "attribute name")):
            return fail(error)
        attribute = services.update_attribute(
            user=request.user,
            attribute_id=attribute_id,
            type=request.data["type"],
            name=request.data["attribute_name"],
            country_id=country_id_from(request),
            from_language=request.data.get("from_language") or "en",
        )
        if attribute is None:  # Laravel crashed here ("Something went wrong")
            return fail("Product attribute not found.")
        return ok("Product attribute has been updated successfully.")


class AttributeDeleteView(APIView):
    policy = requires("Product Attribute", "DELETE")

    def delete(self, request, attribute_id: int):
        if attribute_id <= 0:
            return fail("Invalid attribute id.")
        if not services.delete_attribute(attribute_id):
            return fail("Product attribute not found.")
        return ok("Product attribute has been deleted successfully.")
