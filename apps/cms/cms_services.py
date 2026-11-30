"""CMS pages (about us, terms ...) written in the admin and shown on the storefront (Laravel `CmsController`)."""

import re

from django.db import transaction
from django.utils import timezone

from apps.common.html import clean_html, has_content

from .models import CmsPage

SLUG = re.compile(r"^[A-Za-z0-9_-]+$")
SLUG_MAX = 50  # the column's size; Laravel allowed 255 here and failed on save


class CmsError(ValueError):
    """A refusal with a message that is safe to show."""


def page_dict(page: CmsPage) -> dict:
    return {
        "id": page.pk,
        "page": page.page,
        "title": page.title,
        "content": page.content,
        "is_active": page.is_active,
        "created_at": page.created_at.strftime("%Y-%m-%d %H:%M:%S") if page.created_at else None,
        "updated_at": page.updated_at.strftime("%Y-%m-%d %H:%M:%S") if page.updated_at else None,
    }


def list_pages() -> list[dict]:
    return [page_dict(p) for p in CmsPage.objects.order_by("id")]


def public_pages() -> list[dict]:
    """What the storefront may show: published pages only (Laravel sent every page, drafts too)."""
    return [
        {
            "id": p.pk,
            "page": p.page,
            "title": p.title,
            "content": p.content,
            "is_active": "1",
        }  # "1": the text Laravel sent
        for p in CmsPage.objects.filter(is_active=True).order_by("id")
    ]


def _title_and_content(title, content) -> tuple[str, str]:
    title = str(title or "").strip()
    if not title:
        raise CmsError("The title field is required.")
    if len(title) > 255:
        raise CmsError("The title may not be greater than 255 characters.")
    if not has_content(content):
        raise CmsError("The content field is required.")
    return title, clean_html(content)


@transaction.atomic
def create_page(*, page, title, content) -> CmsPage:
    slug = str(page or "").strip()
    if not slug:
        raise CmsError("The page field is required.")
    if len(slug) > SLUG_MAX:
        raise CmsError(f"The page may not be greater than {SLUG_MAX} characters.")
    if not SLUG.match(slug):
        raise CmsError("The page may only contain letters, numbers, dashes and underscores.")
    if CmsPage.objects.filter(page__iexact=slug).exists():
        raise CmsError("The page has already been taken.")
    title, content = _title_and_content(title, content)
    now = timezone.now()
    return CmsPage.objects.create(
        page=slug, title=title, content=content, is_active=True, created_at=now, updated_at=now
    )


@transaction.atomic
def update_page(page_id, *, title, content) -> CmsPage:
    page = CmsPage.objects.select_for_update().filter(pk=page_id).first()
    if page is None:
        raise CmsError("Page not found")
    page.title, page.content = _title_and_content(title, content)
    page.updated_at = timezone.now()
    page.save(update_fields=["title", "content", "updated_at"])
    return page


def set_active(page_id, active) -> CmsPage:
    page = CmsPage.objects.filter(pk=page_id).first()
    if page is None:
        raise CmsError("Record not found")
    wanted = str(active).strip().lower() in ("1", "true", "yes", "on")
    page.is_active, page.updated_at = wanted, timezone.now()
    page.save(update_fields=["is_active", "updated_at"])
    return page


def delete_page(page_id) -> None:
    deleted, _ = CmsPage.objects.filter(pk=page_id).delete()
    if not deleted:
        raise CmsError("Page not found")
