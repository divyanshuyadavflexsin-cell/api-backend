"""Reading products for the admin list (Laravel `NewProductController@GetProducts`).

Laravel built a 25 column query with three description joins and six address joins, then ran about six more queries
for every product (category, breadcrumb, attributes, one for each attribute and each value). Here the page of
products is read first, then categories, attributes, galleries and prices in one query each.
"""

from django.db.models import Case, IntegerField, OuterRef, Q, QuerySet, Subquery, Value, When

from apps.common.api import ListParams
from apps.common.files import stored_file_url
from apps.common.search import words_match
from apps.locations.models import Language
from apps.vendors.models import StoreAddress

from .category_selectors import clean_image_name
from .models import (
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Category,
    CategoryDescription,
    Product,
    ProductAttribute,
    ProductAttributeInventory,
    ProductAttributeLink,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
    ProductInventoryValue,
)
from .product_scopes import products_visible_to

# The admin sorts by these. Laravel only honoured the first four (the name and store columns did nothing).
SORTABLE = {"id", "price", "quantity", "special_price", "product_name", "store_name"}


def english_first(model, language_id: int, column: str, **link):
    """The value in the wanted language, else in any other (Laravel's COALESCE of three joins, as one subquery)."""
    prefer = Case(When(language_id=language_id, then=Value(0)), default=Value(1), output_field=IntegerField())
    return Subquery(model.objects.filter(**link).order_by(prefer, "id").values(column)[:1])


def product_queryset(*, user, country_id: int, language_id: int) -> QuerySet:
    qs = Product.objects.filter(is_deleted=False, country_id=country_id).filter(products_visible_to(user))
    name = english_first(ProductDescription, language_id, "product_name", product=OuterRef("pk"))
    store_name = english_first(StoreAddress, language_id, "store_name", store=OuterRef("store_id"))
    return qs.select_related("store").annotate(product_name=name, store_name=store_name)


def list_products(
    *,
    user,
    country_id: int,
    params: ListParams,
    store_id: int | None = None,
    product_id: int | None = None,
    attribute_id: int | None = None,
) -> tuple[list[dict], int]:
    language_id = _english_id()
    qs = product_queryset(user=user, country_id=country_id, language_id=language_id)
    if product_id:
        qs = qs.filter(pk=product_id)
    if store_id:
        qs = qs.filter(store_id=store_id)
    if attribute_id:  # the products an attribute is assigned to (the scope above still decides which ones may be seen)
        qs = qs.filter(
            Q(pk__in=ProductAttribute.objects.filter(attribute_id=attribute_id, is_deleted=False).values("product_id"))
            | Q(pk__in=ProductAttributeLink.objects.filter(attribute_id=attribute_id).values("product_id"))
        )
    if params.alphabet:
        qs = qs.filter(product_name__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(words_match(params.keyword, "product_name", "store_name", "product_sku", "brand"))
    total = qs.count()
    column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    return _records(page, language_id), total


def _english_id() -> int:
    """The admin list always shows the English text (Laravel did the same)."""
    return Language.objects.filter(language_code="en").values_list("id", flat=True).first() or 1


def _records(page: list[Product], language_id: int) -> list[dict]:
    ids = [p.pk for p in page]
    details = _details(ids, language_id)
    categories = _categories(ids, language_id)
    attributes = _attributes(ids, language_id)
    galleries = _galleries(ids)
    addresses = _addresses({p.store_id for p in page}, language_id)

    out = []
    for p in page:
        d = details.get(p.pk, {})
        image = clean_image_name(d.get("featured_image_name"))
        category = categories.get(p.pk)
        out.append(
            {
                "product_id": p.pk,
                "id": p.pk,
                "store_id": p.store_id,
                "product_name": p.product_name,
                "product_code": d.get("product_code") or p.product_code,
                "product_sku": p.product_sku,
                "mpn": p.mpn,
                "gtin": p.gtin,
                "bar_code": d.get("bar_code"),
                "brand": p.brand,
                "product_code_type": p.product_code_type,
                "tax_on_product": p.tax_on_product,
                "price": f"{p.price:.2f}" if p.price is not None else None,
                "special_price": f"{p.special_price:.2f}" if p.special_price is not None else None,
                "quantity": p.quantity,
                "total_quantity": p.total_quantity,
                "status": int(p.status),
                "viewed": p.viewed,
                "created_by": p.created_by,
                "description": d.get("description"),
                "specification": d.get("specification"),
                "keywords": [k.strip() for k in (d.get("product_keyword") or "").split(",") if k.strip()],
                "featured_image_name": image,
                "featured_dir_name": d.get("featured_dir_name"),
                "featured_image_url": stored_file_url(image, d.get("featured_dir_name") or "store_documents"),
                "discount": d.get("discount"),
                "discount_type": d.get("discount_type"),
                "meta_title": d.get("meta_title"),
                "meta_keywords": d.get("meta_keywords"),
                "meta_description": d.get("meta_description"),
                "category_id": category["id"] if category else None,
                "category": {"id": category["id"], "category_name": category["path"][-1] if category["path"] else ""}
                if category
                else None,
                "category_map": category["path"] if category else [],
                "gallery": galleries.get(p.pk, []),
                "attr": attributes.get(p.pk, []),
                "product_store": addresses.get(p.store_id, {})
                | {
                    "id": p.store_id,
                    "email": p.store.email,
                    "website": p.store.website,
                    "calling_code": p.store.calling_code,
                    "mobile": p.store.mobile,
                },
            }
        )
    return out


def _details(product_ids: list[int], language_id: int) -> dict[int, dict]:
    """One description per product: the wanted language first, any other as a fallback."""
    rows = ProductDescription.objects.filter(product_id__in=product_ids).order_by("product_id", "id").values()
    best: dict[int, dict] = {}
    for r in rows:
        current = best.get(r["product_id"])
        if current is None or (r["language_id"] == language_id and current["language_id"] != language_id):
            best[r["product_id"]] = r
    return best


def _categories(product_ids: list[int], language_id: int) -> dict[int, dict]:
    """The product's first category and the names from the top level down to it."""
    first = dict(
        ProductCategoryMapping.objects.filter(product_id__in=product_ids, is_deleted=False)
        .order_by("product_id", "category_id")
        .distinct("product_id")
        .values_list("product_id", "category_id")
    )
    if not first:
        return {}
    parents = dict(Category.objects.filter(is_deleted=False).values_list("id", "parent_id"))
    names: dict[int, str] = {}
    for cid, lang, name in CategoryDescription.objects.order_by("category_id", "language_id").values_list(
        "category_id", "language_id", "category_name"
    ):
        if cid not in names or lang == language_id:
            names[cid] = name
    out = {}
    for product_id, category_id in first.items():
        chain, node = [], category_id
        while node and node in parents and node not in chain and len(chain) < 100:
            chain.append(node)
            node = parents[node]
        out[product_id] = {"id": category_id, "path": [names[c] for c in reversed(chain) if c in names]}
    return out


def _attribute_links(product_ids: list[int]) -> list[dict]:
    """The (attribute, value) pairs of each product: the ones chosen on the product, then the ones its inventory
    lines are made of (a shoe's colours are chosen, its sizes only exist in the inventory). The old product list
    showed both; Laravel's copy of this code in the repository showed only the first."""
    seen: set[tuple[int, int, int]] = set()
    links: list[dict] = []

    def add(product_id: int, attribute_id: int | None, value_id: int | None) -> None:
        if attribute_id and value_id and (product_id, attribute_id, value_id) not in seen:
            seen.add((product_id, attribute_id, value_id))
            links.append({"product_id": product_id, "attribute_id": attribute_id, "attribute_value_id": value_id})

    for row in (
        ProductAttribute.objects.filter(product_id__in=product_ids, is_deleted=False)
        .order_by("id")
        .values("product_id", "attribute_id", "attribute_value_id")
    ):
        add(row["product_id"], row["attribute_id"], row["attribute_value_id"])
    inventories = ProductAttributeInventory.objects.filter(product_id__in=product_ids, is_deleted=False)
    owner = dict(inventories.values_list("pk", "product_id"))
    for row in inventories.order_by("id").values("product_id", "attribute_id", "attribute_value_id"):
        add(row["product_id"], row["attribute_id"], row["attribute_value_id"])
    for row in (
        ProductInventoryValue.objects.filter(inventory_id__in=owner)
        .order_by("id")
        .values("inventory_id", "attribute_id", "attribute_value_id")
    ):
        add(owner[row["inventory_id"]], row["attribute_id"], row["attribute_value_id"])
    return links


def _attributes(product_ids: list[int], language_id: int) -> dict[int, list[dict]]:
    links = _attribute_links(product_ids)
    attribute_ids = {link["attribute_id"] for link in links}
    value_ids = {link["attribute_value_id"] for link in links}
    attribute_names: dict[int, str] = {}
    for aid, lang, name in (
        AttributeDescription.objects.filter(attribute_id__in=attribute_ids)
        .order_by("attribute_id", "language_id")
        .values_list("attribute_id", "language_id", "attribute_name")
    ):
        if aid not in attribute_names or lang == language_id:
            attribute_names[aid] = name
    value_names: dict[int, str] = {}
    for vid, lang, name in (
        AttributeValueDescription.objects.filter(attribute_value_id__in=value_ids)
        .order_by("attribute_value_id", "language_id")
        .values_list("attribute_value_id", "language_id", "attribute_value_name")
    ):
        if vid not in value_names or lang == language_id:
            value_names[vid] = name
    live_values = set(AttributeValue.objects.filter(pk__in=value_ids).values_list("pk", flat=True))
    out: dict[int, list[dict]] = {}
    for link in links:
        if link["attribute_id"] not in attribute_names:
            continue  # Laravel skipped attributes that no longer exist
        value_id = link["attribute_value_id"]
        out.setdefault(link["product_id"], []).append(
            {
                "id": link["attribute_id"],
                "attribute_name": attribute_names[link["attribute_id"]],
                "attribute_value": {
                    "id": value_id,
                    "attribute_value_name": value_names.get(value_id),
                }
                if value_id in live_values
                else None,
            }
        )
    return out


def _galleries(product_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for g in ProductGallery.objects.filter(product_id__in=product_ids, is_deleted=False).order_by("id"):
        name = clean_image_name(g.image_name)
        out.setdefault(g.product_id, []).append(
            {
                "id": g.pk,
                "image_name": name,
                "dir_name": g.dir_name,
                "image_url": stored_file_url(name, g.dir_name or "store_documents"),
            }
        )
    return out


def _addresses(store_ids: set[int], language_id: int) -> dict[int, dict]:
    rows = (
        StoreAddress.objects.filter(store_id__in=store_ids)
        .select_related("state", "country")
        .order_by("store_id", "id")
    )
    best: dict[int, StoreAddress] = {}
    for a in rows:
        if a.store_id not in best or a.language_id == language_id:
            best[a.store_id] = a
    return {
        sid: {
            "store_name": a.store_name,
            "address_1": a.address_1,
            "address_2": a.address_2,
            "city": a.city,
            "township": a.township,
            "neighborhood": a.neighborhood,
            "state_name": a.state.name if a.state else None,
            "country_name": a.country.name if a.country else None,
        }
        for sid, a in best.items()
    }


def product_for_edit(*, user, product_id: int) -> dict | None:
    """One product with everything the edit form needs, if the user may see it."""
    qs = Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(user))
    product = (
        qs.select_related("store")
        .annotate(
            product_name=english_first(ProductDescription, _english_id(), "product_name", product=OuterRef("pk")),
            store_name=english_first(StoreAddress, _english_id(), "store_name", store=OuterRef("store_id")),
        )
        .first()
    )
    return _records([product], _english_id())[0] if product else None
