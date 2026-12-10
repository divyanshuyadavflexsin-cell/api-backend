"""`POST get_variant_by_product`: the price, stock and pictures for the attribute values a shopper clicked.

Two kinds of product exist: "classic" variants (`product_variants` rows, each tied to its attribute values) and
inventory products (`product_attribute_inventories`, one row per combination). The shopper's clicks are matched to a
classic variant first; when there is none, the inventory decides (as Laravel `NewProductController` did).
"""

import re
from dataclasses import dataclass

from apps.common.files import inline_or_stored_image_url
from apps.common.html import clean_html

from .models import (
    AttributeDescription,
    AttributeValueDescription,
    Product,
    ProductAttribute,
    ProductAttributeInventory,
    ProductAttributeInventoryImage,
    ProductDescription,
    ProductGallery,
    ProductVariant,
    ProductVariantAttribute,
    ProductVariantDescription,
    ProductVariantImage,
)

_TOKEN = re.compile(r"[-_]")


@dataclass(frozen=True)
class Pick:
    product_id: int
    attribute_id: int
    attribute_value_id: int


def _inventory_values(row: ProductAttributeInventory) -> frozenset[int]:
    """The attribute values of an inventory row: its saved combination, else the old encoding (first value + SKU)."""
    saved = frozenset(c.attribute_value_id for c in row.combination.all())
    if saved:
        return saved
    tokens = {int(t) for t in _TOKEN.split(row.sku or "") if t.isascii() and t.isdigit() and len(t) <= 9}
    return frozenset(tokens | {row.attribute_value_id})


def _holds(row: ProductAttributeInventory, value_ids) -> bool:
    wanted = {int(v) for v in value_ids if v}
    return bool(wanted) and wanted <= _inventory_values(row)


def _inventory_rows(product_id: int, country_id: int | None) -> list[ProductAttributeInventory]:
    qs = ProductAttributeInventory.objects.filter(product_id=product_id, is_deleted=False).prefetch_related(
        "combination"
    )
    if country_id is not None:
        qs = qs.filter(country_id=country_id)
    return list(qs.order_by("id"))


def _images_of(inventory_id: int) -> list[dict]:
    rows = ProductAttributeInventoryImage.objects.filter(inventory_id=inventory_id, is_deleted=False).order_by(
        "sort_order", "id"
    )
    return [_image(r.image_name, r.dir_name, r.image_mime, r.image_data) for r in rows]


def _image(name, directory, mime, data) -> dict:
    return {
        "image_name": name,
        "dir_name": directory,
        "image_mime": mime,
        "image_url": inline_or_stored_image_url(name, directory, data, mime),
    }


def _row_image(row: ProductAttributeInventory) -> list[dict]:
    return (
        [_image(row.image_name, row.dir_name, row.image_mime, row.image_data)]
        if row.image_name or row.image_data
        else []
    )


def _resolve_images(inventory: ProductAttributeInventory, selected: list[int], siblings: list) -> list[dict]:
    """The row's own pictures, else those of the same combination stored on a sibling row."""
    own = _images_of(inventory.pk) or _row_image(inventory)
    if own:
        return own
    for row in siblings:
        same_sku = bool(inventory.sku) and row.sku == inventory.sku and row.pk != inventory.pk
        if same_sku or (selected and _holds(row, selected)):
            found = _images_of(row.pk) or _row_image(row)
            if found:
                return found
    return []


def _overlay(payload: dict, inventory: ProductAttributeInventory, selected: list[int], siblings: list) -> None:
    payload.update(
        inventory_id=inventory.pk,
        sku=inventory.sku,
        price=str(inventory.price) if inventory.price is not None else None,
        special_price=str(inventory.special_price) if inventory.special_price is not None else None,
        quantity=inventory.quantity,
        total_quantity=inventory.total_quantity,
        status=bool(inventory.status),
    )
    images = _resolve_images(inventory, selected, siblings)
    if images:
        payload["images"] = images


def _candidates(rows: list, pick: Pick, country_id: int) -> list:
    exact = [
        r
        for r in rows
        if r.attribute_id == pick.attribute_id
        and r.attribute_value_id == pick.attribute_value_id
        and r.country_id == country_id
    ]
    active = [r for r in exact if r.status]
    if exact:
        return active or exact
    return [r for r in rows if pick.attribute_value_id in _inventory_values(r) and r.country_id == country_id]


def _best(rows: list, selected: list[int], clicked: int):
    if not rows:
        return None
    if len(selected) > 1:
        full = next((r for r in rows if _holds(r, selected)), None)
        if full:
            return full
    return next((r for r in rows if _holds(r, [clicked])), rows[0])


def _has_image(row: ProductAttributeInventory) -> bool:
    return bool(row.image_name or row.image_data) or bool(_images_of(row.pk))


def _best_for_selection(rows: list, country_id: int, selected: list[int]):
    """The inventory row for the whole selection (Laravel `findBestInventoryForSelection`): the row of the shopper's
    country (any country when it has none) that holds ALL the picks; else, pick by pick in click order, the row that
    holds that value, preferring one that has pictures."""
    chosen = [r for r in rows if r.country_id == country_id] or rows
    if not chosen or not selected:
        return None
    full = next((r for r in chosen if _holds(r, selected)), None)
    if full:
        return full
    for value in selected:
        partial = [r for r in chosen if _holds(r, [value])]
        with_image = next((r for r in partial if _has_image(r)), None)
        if with_image:
            return with_image
        if partial:
            return partial[0]
    return None


MAX_PICTURES = 30  # a ceiling for the merged list, so one pick can never return an endless gallery


def _pictures_of_selection(rows: list, country_id: int, selected: list[int]) -> list[dict]:
    """One value picked before the others (Red): the pictures of EVERY combination that holds it (Red + Cotton and
    Red + Palm Fibre), each picture once, in the inventory's order. A complete combination keeps its own pictures
    (nothing is merged), and so does a pick that no combination holds."""
    chosen = [r for r in rows if r.country_id == country_id] or rows
    wanted = set(selected)
    holding = [r for r in chosen if _holds(r, selected)]
    if not holding or any(_inventory_values(r) == wanted for r in holding):
        return []
    by_row: dict[int, list[dict]] = {}
    for image in ProductAttributeInventoryImage.objects.filter(
        inventory_id__in=[r.pk for r in holding], is_deleted=False
    ).order_by("sort_order", "id"):
        by_row.setdefault(image.inventory_id, []).append(
            _image(image.image_name, image.dir_name, image.image_mime, image.image_data)
        )
    seen: set[tuple] = set()
    merged: list[dict] = []
    for row in holding:
        for picture in by_row.get(row.pk) or _row_image(row):
            key = (picture["dir_name"], picture["image_name"])
            if key not in seen:
                seen.add(key)
                merged.append(picture)
    return merged[:MAX_PICTURES]


def _apply_inventory(payload: dict, pick: Pick, country_id: int, selected: list[int], rows: list) -> None:
    found = _candidates(rows, pick, country_id) or [
        r for r in rows if pick.attribute_value_id in _inventory_values(r)
    ]  # the request's country had no stock rows: any country of the product
    best = _best(found, selected, pick.attribute_value_id)
    if best:
        _overlay(payload, best, selected, rows)


def _names(language_id: int, picks_attr: set[int], picks_val: set[int]):
    attrs = dict(
        AttributeDescription.objects.filter(attribute_id__in=picks_attr, language_id=language_id).values_list(
            "attribute_id", "attribute_name"
        )
    )
    values = dict(
        AttributeValueDescription.objects.filter(attribute_value_id__in=picks_val, language_id=language_id).values_list(
            "attribute_value_id", "attribute_value_name"
        )
    )
    return attrs, values


def _variant_common(variant: ProductVariant, *, language_id: int, country_id: int) -> dict:
    """What every attribute row of one variant shares: price, stock, texts and pictures."""
    text = ProductVariantDescription.objects.filter(
        variant_id=variant.pk, product_id=variant.product_id, country_id=country_id, language_id=language_id
    ).first()
    return {
        "price": variant.price,
        "quantity": variant.quantity,
        "product_name": text.product_name if text else None,
        "description": clean_html(text.description) if text else None,
        "specification": clean_html(text.specification) if text else None,
        "images": [
            _image(i.image_name, i.dir_name, None, None)
            for i in ProductVariantImage.objects.filter(variant_id=variant.pk, is_deleted=0).order_by("id")
        ],
    }


def _variant_payload(row: ProductVariantAttribute, names, common: dict) -> dict:
    attrs, values = names
    return {
        "id": row.pk,
        "variant_id": row.variant_id,
        "product_id": row.product_id,
        "attribute_id": row.attribute_id,
        "attribute_value_id": row.attribute_value_id,
        "is_deleted": row.is_deleted,
        "attribute_name": attrs.get(row.attribute_id),
        "attribute_value_name": values.get(row.attribute_value_id),
        **common,
        "images": list(common["images"]),
    }


def _matching_variant(product_id: int, picks: list[Pick]) -> ProductVariant | None:
    """The live variant that carries ALL the clicked attribute values."""
    ids: set[int] | None = None
    for pick in picks:
        found = set(
            ProductVariantAttribute.objects.filter(
                product_id=product_id,
                attribute_id=pick.attribute_id,
                attribute_value_id=pick.attribute_value_id,
                is_deleted=0,
                variant__is_deleted=0,
            ).values_list("variant_id", flat=True)
        )
        ids = found if ids is None else ids & found
        if not ids:
            return None
    return ProductVariant.objects.filter(pk=min(ids), product_id=product_id, is_deleted=0).first() if ids else None


def _from_inventory(picks: list[Pick], product: Product, *, language_id: int, country_id: int, selected: list[int]):
    """No classic variant for this combination: price, stock and pictures come from the inventory."""
    rows = _inventory_rows(product.pk, None)
    description = ProductDescription.objects.filter(product_id=product.pk, language_id=language_id).first()
    attrs, values = _names(language_id, {p.attribute_id for p in picks}, {p.attribute_value_id for p in picks})
    best = _best_for_selection(rows, country_id, selected)
    records = []
    for pick in picks:
        row = {
            "id": None,
            "variant_id": None,
            "product_id": product.pk,
            "attribute_id": pick.attribute_id,
            "attribute_value_id": pick.attribute_value_id,
            "is_deleted": 0,
            "attribute_name": attrs.get(pick.attribute_id),
            "attribute_value_name": values.get(pick.attribute_value_id),
            "product_name": description.product_name if description else None,
            "description": clean_html(description.description) if description else None,
            "specification": clean_html(description.specification) if description else None,
            "price": str(product.price) if product.price is not None else None,
            "quantity": product.quantity,
            "images": [],
        }
        if best:
            _overlay(row, best, selected, rows)
        else:
            _apply_inventory(row, pick, country_id, selected, rows)
        records.append(row)
    chosen = dict(records[-1])  # the last click is the "selected" one (Laravel behaviour)
    if best and (not chosen.get("images") or not chosen.get("price")):
        _overlay(chosen, best, selected, rows)
    merged = _pictures_of_selection(rows, country_id, selected)
    if merged:
        for record in (chosen, *records):
            record["images"] = list(merged)
    return chosen, records


def _default_images(product_id: int) -> list[dict]:
    """The product's own pictures: what the page shows before anything is picked."""
    rows = ProductGallery.objects.filter(product_id=product_id, is_deleted=False).order_by("id")
    return [_image(g.image_name, g.dir_name, None, None) for g in rows if g.image_name]


def variant_for(*, picks: list[Pick], language_id: int, country_id: int) -> tuple[dict, list[dict]]:
    """(selected, records) for the clicked attribute values of ONE product that is on sale.

    A pick (or a combination) with no picture of its own gets the product's own pictures, so no client has to guess.
    """
    selected, records = _variant_for(picks=picks, language_id=language_id, country_id=country_id)
    if selected or records:
        defaults = _default_images(picks[0].product_id)
        for record in (selected, *records):
            if record is not None and not record.get("images"):
                record["images"] = list(defaults)
    return selected, records


def _variant_for(*, picks: list[Pick], language_id: int, country_id: int) -> tuple[dict, list[dict]]:
    product = Product.objects.filter(
        pk=picks[0].product_id, is_deleted=False, status=True, store__is_deleted=False, store__status=True
    ).first()
    if product is None:
        return {}, []
    selected_ids = [p.attribute_value_id for p in picks]
    variant = _matching_variant(product.pk, picks)
    if variant is not None:
        attribute_rows = list(
            ProductVariantAttribute.objects.filter(variant_id=variant.pk, product_id=product.pk, is_deleted=0).order_by(
                "id"
            )
        )
        names = _names(
            language_id, {r.attribute_id for r in attribute_rows}, {r.attribute_value_id for r in attribute_rows}
        )
        common = _variant_common(variant, language_id=language_id, country_id=country_id)
        inventory = _inventory_rows(product.pk, None)
        records, anchor = [], None
        for row in attribute_rows:
            if row.attribute_id not in names[0] or row.attribute_value_id not in names[1]:
                continue  # no name in this language: the row is left out, as the Laravel inner join did
            payload = _variant_payload(row, names, common)
            _apply_inventory(
                payload, Pick(product.pk, row.attribute_id, row.attribute_value_id), country_id, selected_ids, inventory
            )
            records.append(payload)
            last = picks[-1]
            if (row.attribute_id, row.attribute_value_id) == (last.attribute_id, last.attribute_value_id):
                anchor = payload
        if records:
            return anchor or {}, records
    return _from_inventory(picks, product, language_id=language_id, country_id=country_id, selected=selected_ids)


STOCK_RESERVE = 5  # units of every combination that are never sold: it is out of stock at 5 or fewer, as the pages say


def _sellable(row: ProductAttributeInventory) -> int:
    return max((row.quantity or 0) - STOCK_RESERVE, 0)


def _stock_summary(rows: list) -> dict:
    """What a group of inventory rows (the combinations that hold one option) says about that option.

    `status` is False only when the vendor switched every row off. `quantity` is the stock of the rows that are on, and
    `sellable_quantity` what can be bought of it: each row keeps STOCK_RESERVE units back. `state` tells the page why an
    option is not for sale: "inactive" (the vendor switched it off) or "out_of_stock" (nothing above the reserve)."""
    live = [r for r in rows if r.status]
    quantity = sum(r.quantity or 0 for r in live)
    sellable = sum(_sellable(r) for r in live)
    best = next((r for r in live if _sellable(r) > 0), (live or rows)[0])
    state = "inactive" if not live else "available" if sellable > 0 else "out_of_stock"
    return {
        "inventory_id": best.pk,
        "sku": best.sku,
        "quantity": quantity,
        "sellable_quantity": sellable,
        "status": bool(live),
        "available": state == "available",
        "state": state,
    }


def options_for(*, picks: list[Pick], language_id: int, country_id: int) -> list[dict]:
    """Every option of the product's attributes with its stock, for the values the shopper has picked so far.

    Picking Red answers, for Material: is Red + Cotton in stock, is Red + Palm Fibre in stock, or did the vendor switch
    it off, so the page can hide it. With Red and Cotton picked, the Sizes are judged the same way (Red + Cotton + each
    Size), for any number of attributes. Each attribute is judged by the picks of the OTHER attributes, so the
    attribute the shopper clicked last lists its alternatives too (Red picked: White is judged on its own, or with the
    Material picked). An option no inventory row holds is "not_tracked": nothing is known against it, so it stays
    selectable. A product with no inventory at all (classic variants only) answers an empty list."""
    product_id = picks[0].product_id
    rows = _inventory_rows(product_id, None)
    rows = [r for r in rows if r.country_id == country_id] or rows
    if not rows:
        return []
    pairs = list(
        ProductAttribute.objects.filter(
            product_id=product_id, is_deleted=False, attribute_value__is_deleted=False
        ).order_by("id")
    )
    attrs, values = _names(language_id, {p.attribute_id for p in pairs}, {p.attribute_value_id for p in pairs})
    chosen = {p.attribute_id: p.attribute_value_id for p in picks}
    out, seen = [], set()
    for pair in pairs:
        key = (pair.attribute_id, pair.attribute_value_id)
        if key in seen or pair.attribute_id not in attrs or pair.attribute_value_id not in values:
            continue
        seen.add(key)
        others = [v for a, v in chosen.items() if a != pair.attribute_id]
        holding = [r for r in rows if _holds(r, [*others, pair.attribute_value_id])]
        summary = (
            _stock_summary(holding)
            if holding
            else {
                "inventory_id": None,
                "sku": None,
                "quantity": None,
                "sellable_quantity": None,
                "status": True,
                "available": True,
            }
            | {"state": "not_tracked"}
        )
        out.append(
            {
                "attribute_id": pair.attribute_id,
                "attribute_name": attrs[pair.attribute_id],
                "attribute_value_id": pair.attribute_value_id,
                "attribute_value_name": values[pair.attribute_value_id],
                "selected": chosen.get(pair.attribute_id) == pair.attribute_value_id,
                **summary,
            }
        )
    return out
