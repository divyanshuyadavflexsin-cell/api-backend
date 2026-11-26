from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, ok

from . import send_services as sender
from . import template_services as templates

MODULE = "Mail Management"


class TemplateListView(APIView):
    """GET mail-templates (page, per_page, keyword, alphabetic_search, orderby, orderto). POST: a new template."""

    policy = {"GET": requires(MODULE, "VIEW"), "POST": requires(MODULE, "ADD")}

    def get(self, request):
        records, total = templates.list_templates(ListParams.from_request(request))
        return ok(
            "Success",
            data=records,
            pagination={"total_records": total, "current_page_records": len(records)},
            paginate=[{"total_records": total, "current_page_records": len(records)}],
        )

    def post(self, request):
        try:
            template = templates.create_template(request.data)
        except templates.TemplateError as error:
            return fail(str(error))
        return ok("Template created successfully.", data=templates.template_dict(template))


class TemplateAllView(APIView):
    """GET mail-templates/all: every template, by title (the Custom Mails screen's picker)."""

    policy = requires(MODULE, "VIEW", (MODULE, "ADD"))

    def get(self, request):
        return ok("Success", data=templates.all_templates())


class TemplateDetailView(APIView):
    """PUT mail-templates/<id>, DELETE mail-templates/<id>."""

    policy = {"PUT": requires(MODULE, "EDIT"), "DELETE": requires(MODULE, "DELETE")}

    def put(self, request, template_id: int):
        try:
            template = templates.update_template(template_id, request.data)
        except templates.TemplateError as error:
            return fail(str(error))
        return ok("Template updated successfully.", data=templates.template_dict(template))

    def delete(self, request, template_id: int):
        try:
            templates.delete_template(template_id)
        except templates.TemplateError as error:
            return fail(str(error))
        return ok("Template deleted successfully.")


class PlaceholderListView(APIView):
    """GET mail-placeholders: the [first_name] style words a mail can hold."""

    policy = requires(MODULE, "VIEW", (MODULE, "ADD"), (MODULE, "EDIT"))

    def get(self, request):
        return ok("Success", data=templates.placeholders())


class RecipientOptionsView(APIView):
    """GET users-dropdown: the people a custom mail can go to."""

    policy = requires(MODULE, "VIEW", (MODULE, "ADD"))

    def get(self, request):
        return ok("Success", data=sender.recipient_options(country_id_from(request)))


class SendCustomMailView(APIView):
    """POST send-custom-mail {subject, body, footer, broadcast, user_ids}."""

    policy = requires(MODULE, "ADD")

    def post(self, request):
        broadcast = str(request.data.get("broadcast", "")).lower() in ("1", "true", "yes")
        try:
            result = sender.send_custom_mail(
                country_id=country_id_from(request),
                subject=request.data.get("subject"),
                body=request.data.get("body"),
                footer=request.data.get("footer"),
                broadcast=broadcast,
                user_ids=request.data.get("user_ids"),
            )
        except sender.SendError as error:
            return fail(str(error))
        if result["sent"] == 0:
            return fail("The mail could not be sent. Please try again later.")
        message = (
            "Mail sent successfully." if not result["failed"] else f"{result['sent']} sent, {result['failed']} failed."
        )
        return ok(message, **result)
