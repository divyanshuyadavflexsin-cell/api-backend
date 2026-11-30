"""Shopping-list writes of the storefront (Phase 3).

A shopper's lists: the primary one ("Pantheia List", made at sign-up) and any they create. A guest gets one too, as soon
as they put something in the cart, and it becomes theirs when they sign in (`guest_merge`).

Changes from Laravel, each a hole there:
- `shopping/list/update/{id}`, `delete/{id}`, `reorder` and `set_comment...` took any list id: anyone could rename,
  delete or reorder another shopper's list. Here a list is touched only by its owner;
- `remove_item_from_shopping_list/{product}/{list}` removed the product from ANY list id;
- the sort column of the list calls went into the SQL as written; only known columns are accepted now;
- lists (50) and products per list (500) are capped.
"""

from django.db import transaction
from django.utils import timezone

from apps.catalog.models import Product, ProductDescription
from apps.common.storefront import clean_text
from apps.locations.models import Language

from .identity import Owner
from .models import ShoppingList, ShoppingListProduct

MAX_LISTS = 50
MAX_PRODUCTS = 500
PRIMARY_NAME = "Pantheia List"
PRIORITIES = {"high": "1", "medium": "2", "low": "3", "1": "1", "2": "2", "3": "3", "4": "4"}


class ListError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def text_or_none(raw, limit: int) -> str | None:
    text = clean_text(raw) if isinstance(raw, str) else None
    text = (text or "").strip()
    return text[:limit] or None


def is_one(raw) -> bool:
    """`is_primary` arrives as 1, "1" or true."""
    return raw is True or raw == 1 or (isinstance(raw, str) and raw.strip() == "1")


def own_list(owner: Owner, list_id: int) -> ShoppingList:
    found = owner.lists().filter(pk=list_id).first()
    if found is None:
        raise ListError("Shopping list not found.")
    return found


# ---- lists ------------------------------------------------------------------------------------------------------


def create_list(owner: Owner, *, name: str, primary: bool, country_id: int, language_id: int) -> ShoppingList:
    with transaction.atomic():
        owner.lock()
        if owner.lists().count() >= MAX_LISTS:
            raise ListError("You have reached the maximum number of lists.")
        now = timezone.now()
        if primary:
            owner.lists().update(is_primary=0, updated_at=now)
        return ShoppingList.objects.create(
            user=owner.user,
            unique_id=owner.guest_id,
            country_id=country_id,
            language_id=language_id,
            name=name,
            is_primary=1 if primary else 0,
            created_at=now,
            updated_at=now,
        )


def update_list(owner: Owner, list_id: int, *, name: str, primary: bool) -> None:
    """Laravel also switched the flag off when the form did not send it: kept."""
    with transaction.atomic():
        owner.lock()
        found = own_list(owner, list_id)
        now = timezone.now()
        if primary:
            owner.lists().exclude(pk=found.pk).update(is_primary=0, updated_at=now)
        found.name, found.is_primary, found.updated_at = name, 1 if primary else 0, now
        found.save(update_fields=["name", "is_primary", "updated_at"])


def delete_list(owner: Owner, list_id: int) -> None:
    with transaction.atomic():
        owner.lock()
        found = own_list(owner, list_id)
        found.is_deleted, found.updated_at = True, timezone.now()
        found.save(update_fields=["is_deleted", "updated_at"])


def primary_list(owner: Owner, *, country_id: int, language_id: int) -> ShoppingList:
    """The primary list; else the newest one; else a new "Pantheia List" (as Laravel). Call inside a transaction."""
    lists = owner.lists()
    found = lists.filter(is_primary=1).order_by("id").first() or lists.order_by("-id").first()
    if found is not None:
        return found
    now = timezone.now()
    return ShoppingList.objects.create(
        user=owner.user,
        unique_id=owner.guest_id,
        country_id=country_id,
        language_id=language_id,
        name=PRIMARY_NAME,
        is_primary=1,
        created_at=now,
        updated_at=now,
    )


# ---- products in a list -----------------------------------------------------------------------------------------


def description_in(product_id: int, language_id: int) -> ProductDescription | None:
    """The product's name row in the shopper's language, else any (English first)."""
    rows = ProductDescription.objects.filter(product_id=product_id, is_deleted=False)
    return rows.filter(language_id=language_id).first() or rows.order_by("language_id").first()


def add_product(
    owner: Owner,
    *,
    product_id: int,
    list_id: int | None,
    keyword: str | None,
    country_id: int,
    language_id: int,
) -> tuple[ShoppingList, str]:
    """Adds a product to a list (the given one, else the primary one). Adding it twice is not an error."""
    with transaction.atomic():
        owner.lock()
        product = Product.objects.filter(
            pk=product_id, is_deleted=False, status=True, store__is_deleted=False, store__status=True
        ).first()
        described = description_in(product_id, language_id) if product else None
        if product is None or described is None:
            raise ListError("Product not found.")
        shopping_list = (
            own_list(owner, list_id) if list_id else primary_list(owner, country_id=country_id, language_id=language_id)
        )
        existing = ShoppingListProduct.objects.filter(shopping_list=shopping_list, product_id=product.pk).first()
        now = timezone.now()
        if existing is not None:
            if existing.is_deleted:
                existing.is_deleted, existing.updated_at = False, now
                existing.save(update_fields=["is_deleted", "updated_at"])
        else:
            if (
                ShoppingListProduct.objects.filter(shopping_list=shopping_list, is_deleted=False).count()
                >= MAX_PRODUCTS
            ):
                raise ListError("This list is full.")
            ShoppingListProduct.objects.create(
                user=owner.user,
                unique_id=owner.guest_id,
                keyword=keyword,
                shopping_list=shopping_list,
                product_id=product.pk,
                language_id=language_id,
                country_id=country_id,
                created_at=now,
                updated_at=now,
            )
    return shopping_list, described.product_name or ""


def sync_guest_product(owner: Owner, product_id: int, *, country_id: int, language_id: int) -> None:
    """A guest's cart item also lands in their primary list (Laravel `syncGuestShoppingListProduct`). Never blocks the
    cart: a failure here is the list's problem, not the cart's."""
    if not owner.is_guest:
        return
    try:
        with transaction.atomic():
            owner.lock()
            shopping_list = primary_list(owner, country_id=country_id, language_id=language_id)
            if ShoppingListProduct.objects.filter(shopping_list=shopping_list, product_id=product_id).exists():
                return
            now = timezone.now()
            ShoppingListProduct.objects.create(
                user=None,
                unique_id=owner.guest_id,
                shopping_list=shopping_list,
                product_id=product_id,
                language_id=language_id,
                country_id=country_id,
                created_at=now,
                updated_at=now,
            )
    except Exception:  # noqa: BLE001 - the cart add already succeeded; see docstring
        import logging

        logging.getLogger(__name__).exception("guest shopping list sync failed")


def remove_product(owner: Owner, *, product_id: int, list_id: int | None) -> tuple[ShoppingList, str]:
    """Takes a product out of a list. Laravel deleted the row for good: the same."""
    with transaction.atomic():
        owner.lock()
        shopping_list = own_list(owner, list_id) if list_id else owner.lists().filter(is_primary=1).first()
        if shopping_list is None:
            raise ListError("Shopping list not found.")
        rows = ShoppingListProduct.objects.filter(shopping_list=shopping_list, product_id=product_id)
        if not rows.exists():
            raise ListError("Product not found.")
        language_id = Language.objects.filter(language_code="en").values_list("id", flat=True).first() or 1
        described = description_in(product_id, language_id)
        rows.delete()
    return shopping_list, (described.product_name if described else "") or ""


def set_details(
    owner: Owner, *, list_id: int, product_id: int, comment: str | None, priority: str, needs: int, has: int
) -> None:
    """Comment, priority, "needs" and "has" of one product in a list."""
    with transaction.atomic():
        owner.lock()
        shopping_list = own_list(owner, list_id)
        changed = ShoppingListProduct.objects.filter(shopping_list=shopping_list, product_id=product_id).update(
            comment=comment, priority=priority, needs=needs, has=has, updated_at=timezone.now()
        )
    if not changed:
        raise ListError("Product not found.")


def reorder(owner: Owner, *, list_id: int, product_ids: list[int]) -> None:
    """The shopper's drag-and-drop order: position = index in the posted list."""
    with transaction.atomic():
        owner.lock()
        shopping_list = own_list(owner, list_id)
        rows = {
            row.product_id: row
            for row in ShoppingListProduct.objects.filter(shopping_list=shopping_list, product_id__in=product_ids)
        }
        changed = []
        for index, product_id in enumerate(product_ids):
            row = rows.get(product_id)
            if row is not None and row.products_order != index:
                row.products_order = index
                changed.append(row)
        ShoppingListProduct.objects.bulk_update(changed, ["products_order"])
