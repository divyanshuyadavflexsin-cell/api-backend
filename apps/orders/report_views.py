import csv

from django.http import HttpResponse
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import report_selectors as reports

CSV_COLUMNS = (
    ("custom_order_id", "Order Id"),
    ("ordered_at", "Ordered at"),
    ("customer_name", "Customer"),
    ("payment_type", "Payment"),
    ("is_self_pickup", "Self pickup"),
    ("items", "Items"),
    ("units", "Units"),
    ("amount", "Amount"),
    ("cancelled_items", "Cancelled items"),
    ("currency", "Currency"),
)


def _safe(value) -> str:
    """A spreadsheet runs a cell that starts with = + - or @ as a formula: those are written as text."""
    text = "" if value is None else ("Yes" if value is True else "No" if value is False else str(value))
    return "'" + text if text[:1] in ("=", "+", "-", "@") and not _is_number(text) else text


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


class OrdersReportView(APIView):
    """GET admin/orders-report?from_date&to_date&page&per_page: one row for each order, with the totals of the range."""

    policy = requires("Report", "VIEW")

    def get(self, request):
        q = request.query_params
        try:
            result = reports.orders_report(
                user=request.user,
                country_id=country_id_from(request),
                from_date=q.get("from_date"),
                to_date=q.get("to_date"),
                params=ListParams.from_request(request),
            )
        except reports.ReportError as error:
            return fail(str(error))
        response = list_response(result["records"], result["total"])
        response.data.update(summary=result["summary"], from_date=result["from_date"], to_date=result["to_date"])
        return response


class OrdersReportExportView(APIView):
    """GET admin/orders-report/export?from_date&to_date: every row of the range as a CSV file."""

    policy = requires("Report", "VIEW")

    def get(self, request):
        q = request.query_params
        try:
            result = reports.orders_report(
                user=request.user,
                country_id=country_id_from(request),
                from_date=q.get("from_date"),
                to_date=q.get("to_date"),
                params=None,
            )
        except reports.ReportError as error:
            return fail(str(error))
        name = f"orders-report-{result['from_date']}-to-{result['to_date']}.csv"
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response.write("﻿")  # so Excel reads the accents
        writer = csv.writer(response)
        writer.writerow([title for _, title in CSV_COLUMNS])
        for row in result["records"]:
            writer.writerow([_safe(row[key]) for key, _ in CSV_COLUMNS])
        return response


class SalesReportView(APIView):
    """GET admin/sales-report?from_date&to_date: totals, sales by day and the best selling products."""

    policy = requires("Report", "VIEW")

    def get(self, request):
        q = request.query_params
        try:
            result = reports.sales_report(
                user=request.user,
                country_id=country_id_from(request),
                from_date=q.get("from_date"),
                to_date=q.get("to_date"),
            )
        except reports.ReportError as error:
            return fail(str(error))
        return ok(**result)
