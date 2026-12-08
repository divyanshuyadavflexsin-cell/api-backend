from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, ok
from apps.common.files import stored_file_url
from apps.payments.models import Discount

from . import bulk_file, bulk_services, inventory_selectors, inventory_services
from . import product_attribute_selectors as attribute_selectors
from . import product_selectors as selectors
from . import product_services as services
from .models import Product
from .product_input import parse_product_input
from .product_scopes import products_visible_to


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


class ProductListView(APIView):
    """GET product/list: the admin's product list. Keeps the old `data` and `pagination` answer."""

    policy = requires("Product", "VIEW", ("Product", "EDIT"))

    def get(self, request):
        q = request.query_params
        records, total = selectors.list_products(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request, default_desc=True),
            store_id=_int(q.get("store_id")),
            product_id=_int(q.get("product_id")),
            attribute_id=_int(q.get("attribute_id")),
        )
        params = ListParams.from_request(request)
        last_page = max(1, -(-total // params.per_page))
        return Response(
            {
                "status": True,
                "message": "Products fetched successfully.",
                "data": records,
                "pagination": {
                    "current_page": params.page,
                    "last_page": last_page,
                    "per_page": params.per_page,
                    "total": total,
                },
                "code": 200,
            }
        )


class ProductDeleteView(APIView):
    policy = requires("Product", "DELETE")

    def delete(self, request, product_id: int):
        if not services.delete_product(request.user, product_id):
            return fail("Product not found.")
        return ok("product has been deleted sucessfully.")


class ProductEditView(APIView):
    """GET product/edit?product_id=: one product with everything the edit form needs."""

    policy = requires("Product", "EDIT", ("Product", "VIEW"))

    def get(self, request):
        product_id = _int(request.query_params.get("product_id"))
        record = selectors.product_for_edit(user=request.user, product_id=product_id) if product_id else None
        if record is None:
            return fail("Product not found.")
        return ok(records=[record])


class ProductCreateView(APIView):
    policy = requires("Product", "ADD")

    def post(self, request):
        data = parse_product_input(request.data, creating=True)
        if isinstance(data, str):
            return fail(data)
        try:
            services.create_product(user=request.user, country_id=country_id_from(request), data=data.as_dict())
        except services.ProductError as error:
            return fail(str(error))
        return ok("Product has been created successfully.")


class ProductUpdateView(APIView):
    policy = requires("Product", "EDIT")

    def post(self, request, product_id: int):
        data = parse_product_input(request.data, creating=False)
        if isinstance(data, str):
            return fail(data)
        try:
            product = services.update_product(user=request.user, product_id=product_id, data=data.as_dict())
        except services.ProductError as error:
            return fail(str(error))
        if product is None:
            return fail("Product not found.")
        return ok("Product has been updated successfully.")


class CategoryAttributesView(APIView):
    """POST category/attributes: the attributes (with values) the product form offers for a category."""

    policy = requires("Product", "ADD", ("Product", "EDIT"), ("Category", "VIEW"))

    def post(self, request):
        category_id = _int(request.data.get("category_id"))
        if not category_id:
            return fail("The category id field is required.")
        found = attribute_selectors.attributes_for_category(
            category_id=category_id,
            language_id=language_id_from(request),
            product_id=_int(request.data.get("product_id")),
        )
        if found is None:
            return fail("Category not found")
        return ok(**found)


class UnlinkAttributeView(APIView):
    """POST product/attribute/unlink: removes an attribute and its values from a product and/or a category."""

    policy = requires("Product", "EDIT")

    def post(self, request):
        attribute_id = _int(request.data.get("attribute_id"))
        product_id, category_id = _int(request.data.get("product_id")), _int(request.data.get("category_id"))
        if not attribute_id:
            return fail("The attribute id field is required.")
        if not product_id and not category_id:
            return fail("product_id or category_id is required.")
        try:
            services.unlink_attribute(
                request.user, attribute_id=attribute_id, product_id=product_id, category_id=category_id
            )
        except services.ProductError as error:
            return fail(str(error))
        return ok("Attribute unlinked successfully.")


class DiscountTypesView(APIView):
    """GET discount/type/list: the discount kinds (percent, fixed) in the chosen language."""

    policy = requires("Product", "ADD", ("Product", "EDIT"))

    def get(self, request):
        rows = Discount.objects.filter(language_id=language_id_from(request), is_deleted=False).order_by("id")
        return ok(records=[{"id": d.pk, "discount_type": d.discount_type, "language_id": d.language_id} for d in rows])


class InventoryListView(APIView):
    """GET product/inventory/list?product_id=: a line for each combination of the product's attribute values."""

    policy = requires("Product", "EDIT", ("Product", "VIEW"))

    def get(self, request):
        product_id = _int(request.query_params.get("product_id"))
        product = (
            Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(request.user)).first()
            if product_id
            else None
        )
        if product is None:
            return fail("Product not found.")
        try:
            overview = inventory_selectors.inventory_overview(
                product=product, country_id=country_id_from(request), language_id=language_id_from(request)
            )
        except inventory_selectors.TooManyCombinations as error:
            return fail(str(error))
        return ok(**overview)


class InventoryManageView(APIView):
    """POST product/inventory/manage: saves the lines of the inventory form."""

    policy = requires("Product", "EDIT")

    def post(self, request):
        product_id = _int(request.data.get("product_id"))
        if not product_id:
            return fail("The product id field is required.")
        items = request.data.get("inventories")
        if not isinstance(items, list) or not items:
            return fail("The inventories field is required.")
        try:
            inventory_services.save_inventory(
                user=request.user, product_id=product_id, country_id=country_id_from(request), items=items
            )
        except inventory_services.InventoryError as error:
            return fail(str(error))
        return ok("Inventory has been saved successfully.")


class ProductDraftView(APIView):
    """POST product/save-in-draft: "save for later". Needs only a name and a store; saving again with the
    `product_id` it returned updates the same draft."""

    policy = requires("Product", "ADD", ("Product", "EDIT"))

    def post(self, request):
        data = parse_product_input(request.data, creating=True, draft=True)
        if isinstance(data, str):
            return fail(data)
        try:
            product = services.save_draft(
                user=request.user,
                country_id=country_id_from(request),
                data=data.as_dict(),
                product_id=_int(request.data.get("product_id")),
            )
        except services.ProductError as error:
            return fail(str(error))
        return ok("Product has been saved as a draft.", product_id=product.pk)


class ProductImportView(APIView):
    """POST import/product (multipart: `store_id` and the file as `excel` or `file`): creates or updates a product
    for every line of a CSV or Excel file."""

    policy = requires("Product", "ADD", ("Product", "EDIT"))
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        store_id = _int(request.data.get("store_id"))
        if not store_id:
            return fail("The store id field is required.")
        upload = request.FILES.get("excel") or request.FILES.get("file")
        if upload is None:
            return fail(
                'The excel file is required. Send it as multipart form-data with field name "excel" (or "file").'
            )
        try:
            rows = bulk_file.read_rows(upload)
            result = bulk_services.import_products(
                user=request.user, store_id=store_id, header_country_id=country_id_from(request), rows=rows
            )
        except (bulk_file.FileProblem, bulk_services.BulkError) as error:
            return fail(str(error))
        done, errors, duplicates = result["imported"], result["errors"], result["duplicates"]
        if not (done or errors or duplicates):
            return fail("No products found in the file. The sample line is ignored: add your products below it.")
        message = f"{len(done)} product(s) processed successfully."
        if errors:
            message += f" {len(errors)} row(s) skipped due to validation errors."
        if duplicates:
            message += f" {len(duplicates)} duplicate SKU row(s) skipped."
        return Response(
            {
                "status": bool(done),
                "code": 200,
                "message": message,
                "data": done,
                "summary": {
                    "total_processed": len(done),
                    "total_errors": len(errors),
                    "total_duplicates": len(duplicates),
                },
                "validation_errors": errors + duplicates,
            }
        )


class BulkTemplateView(APIView):
    """POST product/bulk-upload/template: writes the sample file and answers with its address."""

    policy = requires("Product", "ADD", ("Product", "EDIT"))

    def post(self, request):
        kind = str(request.data.get("type") or "csv").lower()
        if kind not in ("csv", "excel"):
            return fail("Invalid type. Allowed: csv, excel", http_status=422)
        name, path = bulk_file.build_template(kind)
        return ok(
            "Template generated successfully.", data={"download_url": stored_file_url(path, ""), "filename": name}
        )


class ProductImagesView(APIView):
    """POST update/product/images: gives imported products their pictures."""

    policy = requires("Product", "ADD", ("Product", "EDIT"))

    def post(self, request):
        products = request.data.get("products")
        if not isinstance(products, list) or not products:
            return fail("The products field is required.")
        result = bulk_services.update_images(user=request.user, products=products)
        done = result["updated"]
        return Response(
            {
                "status": bool(done),
                "code": 200,
                "message": f"{len(done)} product(s) updated successfully.",
                "data": result,
                "summary": {
                    "total_processed": len(products),
                    "total_updated": len(done),
                    "total_failed": len(result["failed"]),
                },
            }
        )
