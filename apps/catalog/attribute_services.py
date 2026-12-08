"""Changing attributes (Laravel AddAttribute, UpdateAttribute, DeleteAttribute). Business rules live here."""

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.locations.models import Language

from .models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    CategoryAttribute,
    ProductAttribute,
    ProductAttributeLink,
)
from .translation import Translator, get_translator

LANGUAGES = ("en", "es")  # every name is stored in both


def _names(name: str, source: str, translator: Translator) -> dict[str, str]:
    out = {}
    for code in LANGUAGES:
        try:
            out[code] = translator.translate(name, source, code) or name
        except Exception:  # a translation service failing must never lose the name
            out[code] = name
    return out


@transaction.atomic
def create_attribute(
    *,
    user: User,
    type: str,  # noqa: A002 (the legacy field is called "type")
    name: str,
    country_id: int,
    from_language: str = "en",
    product_id: int | None = None,
    translator: Translator | None = None,
) -> Attribute:
    now = timezone.now()
    attribute = Attribute.objects.create(
        type=type, country_id=country_id, product_id=product_id, created_by=user.pk, created_at=now, updated_at=now
    )
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    for code, text in _names(name, from_language, translator or get_translator()).items():
        if code in languages:
            AttributeDescription.objects.create(
                attribute=attribute, language=languages[code], attribute_name=text, created_at=now, updated_at=now
            )
    return attribute


@transaction.atomic
def update_attribute(
    *,
    user: User,
    attribute_id: int,
    type: str,  # noqa: A002
    name: str,
    country_id: int,
    from_language: str = "en",
    translator: Translator | None = None,
) -> Attribute | None:
    attribute = Attribute.objects.filter(pk=attribute_id).first()
    if attribute is None:
        return None
    attribute.type, attribute.created_by, attribute.country_id = type, user.pk, country_id
    attribute.updated_at = timezone.now()
    attribute.save(update_fields=["type", "created_by", "country", "updated_at"])
    for code, text in _names(name, from_language, translator or get_translator()).items():
        AttributeDescription.objects.filter(attribute=attribute, language__language_code=code).update(
            attribute_name=text
        )
    return attribute


@transaction.atomic
def delete_attribute(attribute_id: int) -> bool:
    """Soft delete (the row stays, flagged), and remove it from products and category attribute lists."""
    if not Attribute.objects.filter(pk=attribute_id).update(is_deleted=True):
        return False
    AttributeValue.objects.filter(attribute_id=attribute_id).update(is_deleted=True)
    ProductAttribute.objects.filter(attribute_id=attribute_id).delete()
    ProductAttributeLink.objects.filter(attribute_id=attribute_id).delete()
    CategoryAttribute.objects.filter(attribute_id=attribute_id).delete()  # was: editing a comma separated text column
    return True
