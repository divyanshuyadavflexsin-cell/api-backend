"""Reading categories (Laravel `CategoryController@GetCategory`).

Laravel found each row's ancestors with up to seven queries per row. Here the country's names and parents are read
once into a map and every path is computed from it.
"""

from django.db.models import OuterRef, QuerySet, Subquery

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import stored_file_url
from apps.common.php_serialize import read_string_list
from apps.common.search import words_match

from .models import Category, CategoryAttribute, CategoryDescription

# Columns an admin may sort by. "category_name" lives in the description table.
SORTABLE = {"id", "status", "parent_id", "created_at", "updated_at", "category_name"}
MAX_DEPTH = 7  # Laravel followed at most seven parents


def _description(language_id: int, column: str):
    return Subquery(
        CategoryDescription.objects.filter(category=OuterRef("pk"), language_id=language_id).values(column)[:1]
    )


def category_queryset(*, country_id: int, language_id: int) -> QuerySet:
    """Live categories of the country that have a description in the language, with their name."""
    return (
        Category.objects.filter(is_deleted=False, country_id=country_id)
        .annotate(category_name=_description(language_id, "category_name"))
        .filter(category_name__isnull=False)
    )


def clean_image_name(raw: str | None) -> str:
    """Some rows hold the picture as a JSON list (`["store_documents/x.png"]`); the first one is the picture."""
    text = (raw or "").strip()
    if text.startswith("["):
        names = read_string_list(text)
        return names[0] if names else ""
    return text


def _ancestors(parent_id: int | None, tree: dict[int, dict]) -> list[dict]:
    """Nearest parent first, as Laravel's `parent`. Stops at a deleted or missing parent, a cycle, or MAX_DEPTH."""
    chain, seen = [], set()
    while parent_id and parent_id in tree and parent_id not in seen and len(chain) < MAX_DEPTH:
        seen.add(parent_id)
        chain.append(tree[parent_id])
        parent_id = tree[parent_id]["parent_id"]
    return chain


def _tree(country_id: int, language_id: int) -> dict[int, dict]:
    rows = category_queryset(country_id=country_id, language_id=language_id).values("id", "parent_id", "category_name")
    slugs = dict(
        CategoryDescription.objects.filter(language_id=language_id, category__country_id=country_id).values_list(
            "category_id", "slug"
        )
    )
    return {r["id"]: {**r, "slug": slugs.get(r["id"])} for r in rows}


def list_categories(
    *,
    country_id: int,
    language_id: int,
    params: ListParams,
    category_id: int | None = None,
    status: str = "",
) -> tuple[list[dict], int]:
    qs = category_queryset(country_id=country_id, language_id=language_id)
    if category_id:
        qs = qs.filter(pk=category_id)
    if status in ("0", "1"):
        qs = qs.filter(status=status == "1")
    if params.alphabet:
        qs = qs.filter(category_name__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(words_match(params.keyword, "category_name"))

    total = qs.count()  # Laravel counted only the current page when a keyword was typed
    column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    return _records(page, country_id, language_id, with_path=bool(category_id)), total


def _records(page: list[Category], country_id: int, language_id: int, *, with_path: bool) -> list[dict]:
    ids = [c.pk for c in page]
    descriptions = {
        d.category_id: d for d in CategoryDescription.objects.filter(category_id__in=ids, language_id=language_id)
    }
    attributes: dict[int, list[int]] = {}
    for category_id, attribute_id in (
        CategoryAttribute.objects.filter(category_id__in=ids, attribute__is_deleted=False)
        .order_by("id")
        .values_list("category_id", "attribute_id")
    ):
        attributes.setdefault(category_id, []).append(attribute_id)
    tree = _tree(country_id, language_id)

    out = []
    for c in page:
        d = descriptions[c.pk]
        parent = tree.get(c.parent_id)
        image_name = clean_image_name(d.image_name)
        record = {
            "id": c.pk,
            "keyword": c.keyword,
            "parent_id": c.parent_id or 0,
            "country_id": c.country_id,
            "created_by": c.created_by,
            "status": int(c.status),
            "is_deleted": int(c.is_deleted),
            "created_at": laravel_datetime(c.created_at),
            "updated_at": laravel_datetime(c.updated_at),
            "category_id": c.pk,
            "language_id": language_id,
            "slug": d.slug,
            "category_name": d.category_name,
            "description": d.description,
            "image_name": image_name,
            "dir_name": d.dir_name,
            "image_url": stored_file_url(image_name, d.dir_name),
            "features": read_string_list(d.features),
            "meta_title": d.meta_title,
            "meta_keywords": [k for k in (d.meta_keywords or "").split(",") if k],
            "meta_description": d.meta_description,
            "attribute_id": attributes.get(c.pk, []),
            "parent_name": parent["category_name"] if parent else "",
        }
        if with_path:
            ancestors = _ancestors(c.parent_id, tree)
            record["parent"] = [_node(a) for a in ancestors]
            record["pathByName"] = [_node(a) for a in reversed(ancestors)] + [
                _node({"id": c.pk, "parent_id": c.parent_id, "category_name": d.category_name, "slug": d.slug})
            ]
        out.append(record)
    return out


def _node(row: dict) -> dict:
    return {
        "id": row["id"],
        "parent_id": row["parent_id"] or 0,
        "category_name": row["category_name"],
        "slug": row.get("slug"),
    }


def children_of(*, country_id: int, language_id: int, parent_id: int | None) -> list[dict]:
    """Id and name of the categories directly under a parent (None means the top level). For dropdowns."""
    qs = category_queryset(country_id=country_id, language_id=language_id).filter(parent_id=parent_id)
    return [
        {"id": r["id"], "category_name": r["category_name"]} for r in qs.order_by("id").values("id", "category_name")
    ]


def category_tree(*, country_id: int, language_id: int) -> list[dict]:
    """Every live category of the country as nested `children`, top level first (the category tree screen).

    Laravel ran several queries per node and hid inactive top-level categories, which made them impossible to
    switch back on from the tree. Here one query feeds the whole tree and the status is shown instead. A category
    whose parent is missing (deleted, other country, no description) is not shown, as it could not be reached.
    """
    rows = (
        category_queryset(country_id=country_id, language_id=language_id)
        .order_by("id")
        .values("id", "parent_id", "category_name", "status")
    )
    nodes = {r["id"]: {**r, "parent_id": r["parent_id"] or 0, "status": int(r["status"]), "children": []} for r in rows}
    roots = []
    for node in nodes.values():
        if not node["parent_id"]:
            roots.append(node)
        elif node["parent_id"] in nodes:
            nodes[node["parent_id"]]["children"].append(node)
    return roots


def search_categories(
    *, country_id: int, language_id: int, keyword: str = "", limit: int = 10, offset: int = 0
) -> list[dict]:
    """Active categories whose name contains the keyword, each with its path from the top (the product form's
    category search, Laravel `get_category?type=search`). No keyword gives no result."""
    if not keyword.strip():
        return []
    rows = (
        category_queryset(country_id=country_id, language_id=language_id)
        .filter(status=True, category_name__icontains=keyword.strip())
        .order_by("id")[offset : offset + limit]  # oldest first: the order Laravel returned (no ORDER BY)
    )
    return _with_paths(list(rows), country_id, language_id)


def top_level_categories(*, country_id: int, language_id: int, limit: int = 10, offset: int = 0) -> list[dict]:
    rows = (
        category_queryset(country_id=country_id, language_id=language_id)
        .filter(status=True, parent__isnull=True)
        .order_by("id")[offset : offset + limit]
    )
    return _with_paths(list(rows), country_id, language_id)


def _with_paths(rows: list[Category], country_id: int, language_id: int) -> list[dict]:
    tree = _tree(country_id, language_id)
    out = []
    for c in rows:
        chain = _ancestors(c.pk, tree)  # starts at the category itself, then its parents
        out.append(
            {
                "id": c.pk,
                "category_name": c.category_name,
                "parent_id": c.parent_id or 0,
                "slug": tree.get(c.pk, {}).get("slug"),
                "pathByName": [n["category_name"] for n in reversed(chain)],
            }
        )
    return out
