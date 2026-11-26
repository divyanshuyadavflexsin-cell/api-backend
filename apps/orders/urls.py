from django.urls import path

from . import order_views as views
from . import report_views as reports

urlpatterns = [
    path("admin/orders/list", views.OrderListView.as_view()),
    path("admin/order-detail/<str:custom_order_id>", views.OrderDetailView.as_view()),
    path("admin/orders-report", reports.OrdersReportView.as_view()),
    path("admin/orders-report/export", reports.OrdersReportExportView.as_view()),
    path("admin/sales-report", reports.SalesReportView.as_view()),
    path("order/change_status", views.OrderStatusView.as_view()),
    path("self-pickup/verify-otp", views.PickupVerifyView.as_view()),
]
