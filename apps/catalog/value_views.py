from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import value_selectors as selectors
from . import value_services as services
from .images import ImageError, parse_image
from .models import Product

ATTRIBUTE = "Product Attribute"


def _validate(data) -> tuple[dict | None, str | None]:
    """Laravel's rules for create and update: required fields, an existing product, a valid picture."""
    if not str(data.get("attribute_id") or "").strip():
        return None, "The attribute id field is required."
    if not str(data.get("attribute_value_name") or "").strip():
        return None, "The attribute value name field is required."
    attribute_id = str(data["attribute_id"]).strip()
    if not attribute_id.isdigit() or not services.attribute_exists(int(attribute_id)):
        return None, "The selected attribute id is invalid."
    product_id = None
    if str(data.get("product_id") or "").strip():
        raw = str(data["product_id"]).strip()
        if not raw.isdigit():
            return None, "The product id must be an integer."
        if not Product.objects.filter(pk=int(raw)).exists():
            return None, "The selected product id is invalid."
        product_id = int(raw)
    if data.get("image_extension") and str(data["image_extension"]).lower() not in (
        "jpg",
        "jpeg",
        "png",
        "gif",
        "webp",
    ):
        return None, "The selected image extension is invalid."
    try:
        image = parse_image(data.get("image_base64") or data.get("image"), name=data.get("image_name"))
    except ImageError as error:
        return None, str(error)
    if image is None and data.get("image_name") and str(data.get("image_name")).startswith(("http://", "https://")):
        image = parse_image(data["image_name"])
    return {
        "attribute_id": int(attribute_id),
        "name": str(data["attribute_value_name"]).strip(),
        "product_id": product_id,
        "image": image,
        "from_language": data.get("from_language") or "en",
    }, None


class AttributeValueListView(APIView):
    policy = requires(ATTRIBUTE, "VIEW")

    def get(self, request):
        attribute_id = request.query_params.get("attribute_id", "")
        records, total = selectors.list_values(
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            attribute_id=int(attribute_id) if attribute_id.isdigit() else None,
        )
        return list_response(records, total)


class AttributeValueCreateView(APIView):
    policy = requires(ATTRIBUTE, "ADD")

    def post(self, request):
        clean, error = _validate(request.data)
        if error:
            return fail(error)
        value = services.create_value(country_id=country_id_from(request), **clean)
        return Response(
            {
                "status": True,
                "message": "Attribute value has been created successfully.",
                "code": 200,
                "attribute_value_id": value.pk,
                "product_id": value.product_id,
                "image_name": value.image_name,
                "dir_name": value.dir_name,
            }
        )


class AttributeValueUpdateView(APIView):
    policy = requires(ATTRIBUTE, "EDIT")

    def post(self, request, value_id: int):
        clean, error = _validate(request.data)
        if error:
            return fail(error)
        value = services.update_value(value_id=value_id, set_product="product_id" in request.data, **clean)
        if value is None:
            return fail("Attribute value not found.")
        return ok("Attribute value has been updated successfully.")


class AttributeValueDeleteView(APIView):
    policy = requires(ATTRIBUTE, "DELETE")

    def delete(self, request, value_id: int):
        if not services.delete_value(value_id):
            return fail("Attribute value not found.")
        return ok("Attribute Value has been deleted sucessfully.")  # sic: Laravel's spelling, kept


class ProductBasicListView(APIView):
    """GET product/basic/list: id, gtin and name of the country's products (a picker, not a page)."""

    policy = requires(
        ATTRIBUTE,
        "VIEW",
        (ATTRIBUTE, "ADD"),
        (ATTRIBUTE, "EDIT"),
        ("Product", "VIEW"),
        ("Product", "ADD"),
        ("Product", "EDIT"),
    )

    def get(self, request):
        records = selectors.basic_products(
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            keyword=request.query_params.get("keyword", "").strip(),
        )
        return ok(records=records)
