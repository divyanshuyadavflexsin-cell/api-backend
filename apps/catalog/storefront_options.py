"""`GET see_more_options`: products that look like this one ("See more options": same colours, same style).

Laravel scored every candidate inside one 150 line SQL statement with `REGEXP`. Here the candidates are narrowed in
SQL (same or related category, same country, on sale) and scored in Python, which is far easier to read and test.
The scoring weights are the same: colour 30, style 20, same category 25, related category 10, same brand 5.
"""

import html
import re
from dataclasses import dataclass, field

from django.db.models import Q

from .models import (
    AttributeDescription,
    AttributeValueDescription,
    Category,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
)
from .storefront_cards import build_cards
from .storefront_selectors import visible

SCAN_LIMIT = 1000  # candidates scored per request: a huge category cannot make one call slow
COLOR_WORDS = (
    "black white red blue green yellow orange purple pink brown grey gray silver gold golden beige navy maroon cream "
    "ivory khaki olive teal turquoise violet lavender burgundy peach coral tan charcoal mustard multicolor multicolour"
).split()
STYLE_WORDS = (
    "casual formal sporty sports classic vintage retro modern party ethnic traditional slim regular loose oversized "
    "skinny striped checked plaid floral printed solid plain embroidered polka leather denim cotton silk wool woolen "
    "linen polyester suede canvas velvet matte glossy metallic wooden minimalist sneakers boots sandals heels"
).split()
COLOR_ATTRIBUTE = re.compile(r"colou?r|shade", re.IGNORECASE)
STYLE_ATTRIBUTE = re.compile(r"style|pattern|material|fabric|type|design|fit", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]*>")


@dataclass
class Look:
    colors: list[str] = field(default_factory=list)
    styles: list[str] = field(default_factory=list)


def _plain(*parts: str | None) -> str:
    text = " ".join(p or "" for p in parts)
    return html.unescape(_TAGS.sub(" ", text)).lower()


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(word)}\b", text) is not None


def _unique(items: list[str], limit: int = 10) -> list[str]:
    return list(dict.fromkeys(items))[:limit]


def terms_of(raw) -> list[str]:
    """`red,blue`, `["red"]` or a list: the colour / style filter arrives in all of these shapes."""
    items = raw if isinstance(raw, list | tuple) else re.split(r"[,\[\]\"']+", str(raw or ""))
    return _unique([str(i).strip().lower()[:30] for i in items if str(i).strip()], 5)


def attribute_text(product_ids: list[int], language_id: int) -> dict[int, list[tuple[str, str]]]:
    """{product_id: [(attribute name, value name), ...]} in this language."""
    pairs = list(ProductAttribute.objects.filter(product_id__in=product_ids, is_deleted=False))
    names = dict(
        AttributeDescription.objects.filter(
            attribute_id__in={p.attribute_id for p in pairs}, language_id=language_id
        ).values_list("attribute_id", "attribute_name")
    )
    values = dict(
        AttributeValueDescription.objects.filter(
            attribute_value_id__in={p.attribute_value_id for p in pairs}, language_id=language_id
        ).values_list("attribute_value_id", "attribute_value_name")
    )
    out: dict[int, list[tuple[str, str]]] = {}
    for p in pairs:
        if p.attribute_id in names and p.attribute_value_id in values:
            out.setdefault(p.product_id, []).append((names[p.attribute_id], values[p.attribute_value_id]))
    return out


def look_of(description: ProductDescription, attributes: list[tuple[str, str]]) -> Look:
    """The colours and styles of a product: from its attributes, and the colour / style words in its text."""
    look = Look()
    for name, value in attributes:
        word = value.strip().lower()
        if not word:
            continue
        if COLOR_ATTRIBUTE.search(name):
            look.colors.append(word)
        elif STYLE_ATTRIBUTE.search(name):
            look.styles.append(word)
    text = _plain(
        description.product_name, description.description, (description.product_keyword or "").replace(",", " ")
    )
    look.colors += [w for w in COLOR_WORDS if _has_word(text, w)]
    look.styles += [w for w in STYLE_WORDS if _has_word(text, w)]
    look.colors, look.styles = _unique(look.colors), _unique(look.styles)
    return look


def _category_sets(product_id: int) -> tuple[list[int], list[int]]:
    """(the product's categories, the categories around them: children, parents, siblings)."""
    own = sorted(
        set(
            ProductCategoryMapping.objects.filter(product_id=product_id, is_deleted=False).values_list(
                "category_id", flat=True
            )
        )
    )
    if not own:
        return [], []
    parents = list(
        Category.objects.filter(pk__in=own)
        .exclude(parent_id__isnull=True)
        .exclude(parent_id=0)
        .values_list("parent_id", flat=True)
    )
    near = Category.objects.filter(is_deleted=False)
    wanted = Q(parent_id__in=own)
    if parents:
        wanted |= Q(pk__in=parents) | Q(parent_id__in=parents)
    related = set(near.filter(wanted).values_list("pk", flat=True)) - set(own)
    return own, sorted(related)


def _score(text: str, terms: list[str]) -> int:
    return sum(1 for t in terms if _has_word(text, t))


def find_product(*, product_id: int | None, slug: str | None, language_id: int) -> ProductDescription | None:
    qs = ProductDescription.objects.filter(
        language_id=language_id,
        is_deleted=False,
        product__is_deleted=False,
        product__status=True,
        product__store__is_deleted=False,
        product__store__status=True,
    ).select_related("product")
    return qs.filter(product_id=product_id).first() if product_id else qs.filter(slug=slug).first()


def see_more_options(
    *,
    anchor: ProductDescription,
    language_id: int,
    shopper,
    colors_wanted: list[str],
    styles_wanted: list[str],
    offset: int,
    limit: int,
) -> dict:
    product = anchor.product
    look = look_of(anchor, attribute_text([product.pk], language_id).get(product.pk, []))
    own, related = _category_sets(product.pk)

    base = visible(country_id=product.country_id or 1, language_id=language_id).exclude(product_id=product.pk)
    mapped = ProductCategoryMapping.objects.filter(is_deleted=False)
    if own:
        in_scope = mapped.filter(category_id__in=[*own, *related]).values("product_id")
        base = base.filter(product_id__in=in_scope)  # "a blue lipstick is not an option for a blue shoe"
    candidates = list(base.order_by("-product__viewed", "-product_id")[:SCAN_LIMIT])

    ids = [d.product_id for d in candidates]
    attributes = attribute_text(ids, language_id)
    same_cat = (
        set(mapped.filter(product_id__in=ids, category_id__in=own).values_list("product_id", flat=True))
        if own
        else set()
    )
    related_cat = (
        set(mapped.filter(product_id__in=ids, category_id__in=related).values_list("product_id", flat=True))
        if related
        else set()
    )
    brand = (product.brand or "").strip()
    look_based = bool(look.colors or look.styles)

    scored = []
    for d in candidates:
        text = _plain(
            d.product_name,
            d.description,
            (d.product_keyword or "").replace(",", " "),
            " ".join(v for _, v in attributes.get(d.product_id, [])),
        )
        color_n, style_n = _score(text, look.colors), _score(text, look.styles)
        if look_based and color_n + style_n == 0:
            continue
        if colors_wanted and _score(text, colors_wanted) == 0:
            continue
        if styles_wanted and _score(text, styles_wanted) == 0:
            continue
        is_same, is_related = d.product_id in same_cat, d.product_id in related_cat
        score = (
            color_n * 30
            + style_n * 20
            + is_same * 25
            + is_related * 10
            + (bool(brand) and d.product.brand == brand) * 5
        )
        scored.append((score, d, text, is_same))
    scored.sort(key=lambda row: (-row[0], -row[1].product.viewed, -row[1].product_id))

    page = scored[offset : offset + limit]
    cards = build_cards([row[1] for row in page], language_id=language_id, shopper=shopper)
    for card, (_, _, text, is_same) in zip(cards, page, strict=True):
        card["matched_colors"] = [w for w in look.colors if _has_word(text, w)]
        card["matched_styles"] = [w for w in look.styles if _has_word(text, w)]
        card["same_category"] = is_same
    return {
        "products": cards,
        "total": len(scored),
        "data": {
            "product": {
                "id": product.pk,
                "product_name": anchor.product_name,
                "slug": anchor.slug,
                "featured_image_name": anchor.featured_image_name,
                "featured_dir_name": anchor.featured_dir_name,
            },
            "look": {"colors": look.colors, "styles": look.styles},
            "look_based": look_based,
            "applied_filters": {"color": colors_wanted, "style": styles_wanted},
        },
    }
