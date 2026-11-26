from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.views import APIView

from apps.authn.policy import can, requires
from apps.catalog.product_scopes import stores_visible_to
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import store_detail, store_documents, store_services
from . import store_selectors as selectors
from .store_input import StoreInputError, parse_store_input


class StoreListView(APIView):
    """GET store/list: the stores of the selected country the user may see (page, per_page, keyword, orderby, orderto,
    alphabetic_search, supplier_id). With `store_id` it answers that one store in full instead. `is_limit=0` gives
    every store (the pickers). `named=1` leaves out stores that have no name yet."""

    policy = requires("Store", "VIEW", ("Product", "ADD"), ("Product", "EDIT"))

    def get(self, request):
        country_id, language_id = country_id_from(request), language_id_from(request)
        store_id = request.query_params.get("store_id", "")
        if store_id:
            store = (
                stores_visible_to(request.user).filter(pk=store_id, country_id=country_id).first()
                if store_id.isdigit()
                else None
            )
            if store is None:
                return fail("Store not found")
            return ok(records=[store_detail.store_detail(store, language_id)])
        supplier = request.query_params.get("supplier_id", "")
        records, total = selectors.list_stores(
            user=request.user,
            country_id=country_id,
            language_id=language_id,
            params=ListParams.from_request(request),
            supplier_id=int(supplier) if supplier.isdigit() else None,
            named=request.query_params.get("named") == "1",
        )
        return list_response(records, total)


class StoreDeleteView(APIView):
    policy = requires("Store", "DELETE")

    def delete(self, request, store_id: int):
        if not store_services.delete_store(user=request.user, store_id=store_id, country_id=country_id_from(request)):
            return fail("Store not found")
        return ok("Store has been deleted sucessfully.")


class _StoreSaveView(APIView):
    """The create, draft and update calls share one body: what the form sends."""

    def save(self, request, *, store_id=None, draft=False):
        country_id = country_id_from(request)
        if store_id is not None:  # a store is checked by the rules of its own country, whatever country is selected
            own = stores_visible_to(request.user).filter(pk=store_id).values_list("country_id", flat=True).first()
            country_id = own or country_id
        try:
            data = parse_store_input(request.data, country_id=country_id, draft=draft)
            store = store_services.save_store(
                user=request.user,
                country_id=country_id,
                data=data,
                store_id=store_id,
                draft=draft,
            )
        except (StoreInputError, store_services.StoreError, store_documents.DocumentError) as error:
            return fail(str(error))
        return ok(self.message(store_id, draft), store_id=store.pk)

    @staticmethod
    def message(store_id, draft) -> str:
        if store_id is not None:
            return "Store has been updated successfully."
        return "Store has been added in draft successfully." if draft else "Store has been created successfully."


class StoreCreateView(_StoreSaveView):
    policy = requires("Store", "ADD")

    def post(self, request):
        return self.save(request)


class StoreUpdateView(_StoreSaveView):
    policy = requires("Store", "EDIT")

    def post(self, request, store_id: int):
        return self.save(request, store_id=store_id)


class StoreDraftView(_StoreSaveView):
    """POST store/add-in-draft. With a `store_id` it changes that store, which needs the EDIT permission."""

    policy = requires("Store", "ADD", ("Store", "EDIT"))

    def post(self, request):
        store_id = request.data.get("store_id")
        if store_id not in (None, ""):
            if not can(request.user, "Store", "EDIT"):
                return fail("You do not have permission to do this.", code=403, http_status=403)
            return self.save(request, store_id=int(store_id) if str(store_id).isdigit() else 0, draft=True)
        if not can(request.user, "Store", "ADD"):
            return fail("You do not have permission to do this.", code=403, http_status=403)
        return self.save(request, draft=True)


_DOCUMENT_POLICY = requires("Store", "ADD", ("Store", "EDIT"))


class StoreDocumentUploadView(APIView):
    """POST store/upload-document (multipart: document, increment_id, document_type)."""

    policy = _DOCUMENT_POLICY
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        file = request.FILES.get("document")
        if file is None:
            return fail("The document field is required.")
        try:
            saved = store_documents.upload(
                user=request.user,
                increment_id=request.data.get("increment_id", ""),
                kind=request.data.get("document_type", ""),
                file=file,
            )
        except store_documents.DocumentError as error:
            return fail(str(error))
        return ok("Document uploaded successfully.", document=saved, url=saved["url"])


class StoreDocumentListView(APIView):
    policy = _DOCUMENT_POLICY

    def get(self, request):
        try:
            documents = store_documents.listing(
                user=request.user,
                store_id=request.query_params.get("store_id", ""),
                increment_id=request.query_params.get("increment_id", ""),
            )
        except store_documents.DocumentError as error:
            return fail(str(error))
        return ok("Documents fetched successfully.", documents=documents)


class StoreDocumentDeleteView(APIView):
    policy = _DOCUMENT_POLICY

    def post(self, request):
        try:
            store_documents.remove(user=request.user, document_id=request.data.get("id"))
        except store_documents.DocumentError as error:
            return fail(str(error))
        return ok("Document deleted and positions updated.")


class StoreDocumentReorderView(APIView):
    policy = _DOCUMENT_POLICY

    def post(self, request):
        try:
            store_documents.reorder(
                user=request.user, increment_id=request.data.get("increment_id", ""), items=request.data.get("images")
            )
        except store_documents.DocumentError as error:
            return fail(str(error))
        return ok("Document positions updated successfully.")
