"""Changing categories (Laravel AddCategory, EditCategory, DeleteCategory, ChangeStatus). Business rules live here."""

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.accounts.models import User
from apps.common.php_serialize import write_string_list
from apps.locations.models import Language

from .models import Attribute, Category, CategoryAttribute, CategoryDescription, ProductCategoryMapping
from .translation import Translator, get_translator, safe_translate

LANGUAGES = ("en", "es")


class CategoryError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def check_parent(category_id: int | None, parent_id: int | None, country_id: int) -> None:
    """The parent must be a live category of this country, and must not be the category or one of its children."""
    if not parent_id:
        return
    if category_id and parent_id == category_id:
        raise CategoryError("You selected same category and parent category..")
    if not Category.objects.filter(pk=parent_id, is_deleted=False, country_id=country_id).exists():
        raise CategoryError("The selected parent category was not found.")
    node, steps = Category.objects.filter(pk=parent_id).values_list("parent_id", flat=True).first(), 0
    while category_id and node and steps < 100:  # walk up from the parent: meeting the category means a loop
        if node == category_id:
            raise CategoryError("A category cannot be moved under one of its own sub-categories.")
        node, steps = Category.objects.filter(pk=node).values_list("parent_id", flat=True).first(), steps + 1


def _set_attributes(category: Category, attribute_ids: list[int]) -> None:
    wanted = set(Attribute.objects.filter(pk__in=attribute_ids, is_deleted=False).values_list("pk", flat=True))
    CategoryAttribute.objects.filter(category=category).exclude(attribute_id__in=wanted).delete()
    have = set(CategoryAttribute.objects.filter(category=category).values_list("attribute_id", flat=True))
    CategoryAttribute.objects.bulk_create(
        [CategoryAttribute(category=category, attribute_id=a) for a in attribute_ids if a in wanted - have]
    )


def _write_descriptions(category: Category, data: dict, translator: Translator) -> None:
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    source, now = data["from_language"], timezone.now()
    slug = slugify(data["category_name"])
    for code in LANGUAGES:
        if code not in languages:
            continue

        def tr(text: str, code=code) -> str:
            return safe_translate(text, source, code, translator)

        name = tr(data["category_name"])
        keywords = tr(",".join(data["meta_keywords"])) if data["meta_keywords"] else name
        CategoryDescription.objects.update_or_create(
            category=category,
            language=languages[code],
            defaults={
                "category_name": name,
                "description": tr(data["description"]),
                "meta_title": tr(data["meta_title"]) if data["meta_title"] else name,
                "meta_keywords": keywords,
                "meta_description": tr(data["meta_description"]) if data["meta_description"] else name,
                "slug": tr(slug) if slug else "",
                "features": write_string_list([tr(f) for f in data["features"]]),
                "image_name": data["image_name"],
                "dir_name": data["dir_name"],
                "updated_at": now,
            },
        )


@transaction.atomic
def create_category(*, user: User, country_id: int, data: dict, translator: Translator | None = None) -> Category:
    check_parent(None, data["parent_id"], country_id)
    now = timezone.now()
    category = Category.objects.create(
        parent_id=data["parent_id"],
        country_id=country_id,
        status=data["status"],
        created_by=user.pk,
        created_at=now,
        updated_at=now,
    )
    _set_attributes(category, data["attribute_ids"])
    _write_descriptions(category, data, translator or get_translator())
    return category


@transaction.atomic
def update_category(
    *, category_id: int, country_id: int, data: dict, translator: Translator | None = None
) -> Category | None:
    """Edits a category. Unlike Laravel, it keeps the category's own country and creator (Laravel overwrote both
    with the admin's current country and user)."""
    category = Category.objects.filter(pk=category_id, is_deleted=False).first()
    if category is None:
        return None
    check_parent(category.pk, data["parent_id"], category.country_id or country_id)
    category.parent_id, category.status, category.updated_at = data["parent_id"], data["status"], timezone.now()
    category.save(update_fields=["parent", "status", "updated_at"])
    _set_attributes(category, data["attribute_ids"])
    _write_descriptions(category, data, translator or get_translator())
    return category


@transaction.atomic
def delete_category(category_id: int) -> None:
    """Soft delete. Refused while it has live sub-categories or products."""
    category = Category.objects.filter(pk=category_id, is_deleted=False).first()
    if category is None:
        raise CategoryError("Category not found.")
    if Category.objects.filter(parent=category, is_deleted=False).exists():
        raise CategoryError("You can't delete this category because it has sub-category.")
    if ProductCategoryMapping.objects.filter(category=category, is_deleted=False, product__is_deleted=False).exists():
        raise CategoryError("You can't delete this category because it has products.")
    category.is_deleted, category.updated_at = True, timezone.now()
    category.save(update_fields=["is_deleted", "updated_at"])


def change_status(category_id: int, status: bool) -> bool:
    return bool(
        Category.objects.filter(pk=category_id, is_deleted=False).update(status=status, updated_at=timezone.now())
    )
