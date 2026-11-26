"""Mail templates (Laravel `MailTemplateController`): a title, subject, body and footer an admin writes once and
reuses for custom mails."""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.common.api import ListParams
from apps.common.html import clean_html, has_content

from .models import MailPlaceholder, MailTemplate

SORTABLE = {"id", "title", "subject", "updated_at", "created_at"}


class TemplateError(ValueError):
    """A refusal with a message that is safe to show."""


def template_dict(t: MailTemplate) -> dict:
    return {
        "id": t.pk,
        "title": t.title,
        "subject": t.subject,
        "body": t.body,
        "footer": t.footer,
        "created_at": t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else None,
        "updated_at": t.updated_at.strftime("%Y-%m-%d %H:%M:%S") if t.updated_at else None,
    }


def list_templates(params: ListParams) -> tuple[list[dict], int]:
    qs = MailTemplate.objects.all()
    if params.alphabet:
        qs = qs.filter(title__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(
            Q(title__icontains=params.keyword)
            | Q(subject__icontains=params.keyword)
            | Q(body__icontains=params.keyword)
        )
    total = qs.count()
    column = params.order_by.lower() if params.order_by.lower() in SORTABLE else "id"
    rows = qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
        params.offset : params.offset + params.per_page
    ]
    return [template_dict(t) for t in rows], total


def all_templates() -> list[dict]:
    return [template_dict(t) for t in MailTemplate.objects.order_by("title")]


def placeholders() -> list[dict]:
    return [
        {"id": p.pk, "title": p.title, "placeholder": p.placeholder, "category": p.category}
        for p in MailPlaceholder.objects.order_by("title")
    ]


def _fields(data: dict, *, partial: bool) -> dict:
    out = {}
    for name, limit in (("title", 255), ("subject", 255), ("body", None), ("footer", None)):
        if partial and name not in data:
            continue
        value = str(data.get(name) or "")
        if name in ("body", "footer"):
            if not has_content(value):
                raise TemplateError(f"The {name} field is required.")
            out[name] = clean_html(value)
            continue
        value = value.strip()
        if not value:
            raise TemplateError(f"The {name} field is required.")
        if len(value) > limit:
            raise TemplateError(f"The {name} may not be greater than {limit} characters.")
        out[name] = value
    return out


@transaction.atomic
def create_template(data: dict) -> MailTemplate:
    now = timezone.now()
    return MailTemplate.objects.create(**_fields(data, partial=False), created_at=now, updated_at=now)


@transaction.atomic
def update_template(template_id, data: dict) -> MailTemplate:
    template = MailTemplate.objects.select_for_update().filter(pk=template_id).first()
    if template is None:
        raise TemplateError("Template not found.")
    for name, value in _fields(data, partial=True).items():
        setattr(template, name, value)
    template.updated_at = timezone.now()
    template.save()
    return template


def delete_template(template_id) -> None:
    deleted, _ = MailTemplate.objects.filter(pk=template_id).delete()
    if not deleted:
        raise TemplateError("Template not found.")
