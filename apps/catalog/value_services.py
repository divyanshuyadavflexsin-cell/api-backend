"""Changing attribute values (Laravel AddAttributeValue, UpdateAttributeValue, DeleteAttributeValue)."""

from django.db import transaction
from django.utils import timezone

from apps.locations.models import Language

from .attribute_services import LANGUAGES, _names
from .models import Attribute, AttributeValue, AttributeValueDescription
from .translation import Translator, get_translator


@transaction.atomic
def create_value(
    *,
    attribute_id: int,
    name: str,
    country_id: int,
    product_id: int | None = None,
    image: dict | None = None,
    from_language: str = "en",
    translator: Translator | None = None,
) -> AttributeValue:
    now = timezone.now()
    value = AttributeValue.objects.create(
        attribute_id=attribute_id,
        product_id=product_id,
        country_id=country_id,
        created_at=now,
        updated_at=now,
        **(image or {"image_name": "", "dir_name": ""}),
    )
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    for code, text in _names(name, from_language, translator or get_translator()).items():
        if code in languages:
            AttributeValueDescription.objects.create(
                attribute_id=attribute_id,
                attribute_value=value,
                language=languages[code],
                attribute_value_name=text,
                created_at=now,
                updated_at=now,
            )
    return value


@transaction.atomic
def update_value(
    *,
    value_id: int,
    attribute_id: int,
    name: str,
    product_id: int | None,
    set_product: bool,
    image: dict | None,
    from_language: str = "en",
    translator: Translator | None = None,
) -> AttributeValue | None:
    """Changes the name (both languages), the attribute and, when sent, the product and the picture.

    Laravel overwrote the value's country with the country of whoever edited it, and erased the picture whenever
    the edit did not send one again. Neither happens here: country and picture stay unless a new picture comes.
    """
    value = AttributeValue.objects.filter(pk=value_id).first()
    if value is None:
        return None
    value.attribute_id = attribute_id
    value.updated_at = timezone.now()
    if set_product:
        value.product_id = product_id
    for column, new in (image or {}).items():
        setattr(value, column, new)
    value.save()
    for code, text in _names(name, from_language, translator or get_translator()).items():
        AttributeValueDescription.objects.filter(attribute_value=value, language__language_code=code).update(
            attribute_id=attribute_id, attribute_value_name=text
        )
    return value


def delete_value(value_id: int) -> bool:
    return bool(AttributeValue.objects.filter(pk=value_id).update(is_deleted=True))


def attribute_exists(attribute_id: int) -> bool:
    return Attribute.objects.filter(pk=attribute_id, is_deleted=False).exists()
