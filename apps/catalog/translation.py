"""Automatic translation of names (attributes, categories ...) into the other language."""

from typing import Protocol

from django.conf import settings
from django.utils.module_loading import import_string


class Translator(Protocol):
    def translate(self, text: str, source: str, target: str) -> str: ...


class PassthroughTranslator:
    """Returns the text unchanged. The default until a real translation service is configured (task B20).

    Laravel used an unofficial Google Translate scraper and, when it failed, saved its own error response
    (a JSON object) as the name. Here a failed translation always keeps the original text.
    """

    def translate(self, text: str, source: str, target: str) -> str:
        return text


def get_translator() -> Translator:
    return import_string(getattr(settings, "TRANSLATOR", "apps.catalog.translation.PassthroughTranslator"))()


def safe_translate(text: str, source: str, target: str, translator: Translator) -> str:
    """The translation, or the original text when the service fails or answers nothing: a failing translator must
    never lose what the admin typed."""
    try:
        return translator.translate(text, source, target) or text
    except Exception:
        return text
