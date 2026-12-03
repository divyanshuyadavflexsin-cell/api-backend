from django.urls import path

from . import customer_views as shopper
from . import membership_views, pickup_views, placement_views
from . import order_views as views
from . import report_views as reports

urlpatterns = [
    path("add/self_pickup-address", pickup_views.SelfPickupSaveView.as_view()),
    path("get/self_pickup-address", pickup_views.SelfPickupGetView.as_view()),
    path("admin/orders/list", views.OrderListView.as_view()),
    path("admin/order-detail/<str:custom_order_id>", views.OrderDetailView.as_view()),
    path("admin/orders-report", reports.OrdersReportView.as_view()),
    path("admin/orders-report/export", reports.OrdersReportExportView.as_view()),
    path("admin/sales-report", reports.SalesReportView.as_view()),
    path("order/change_status", views.OrderStatusView.as_view()),
    path("self-pickup/verify-otp", views.PickupVerifyView.as_view()),
    path("my-orders", shopper.MyOrdersView.as_view()),
    path("my-membership-orders", shopper.MyMembershipOrdersView.as_view()),
    path("order/detail/<str:order_id>", shopper.OrderDetailView.as_view()),
    path("order/invoice/<str:order_id>", shopper.InvoiceView.as_view()),
    path("order/cancel/<str:item_id>", shopper.CancelOrderView.as_view()),
    path("re-order/products", shopper.ReOrderProductsView.as_view()),
    path("payment/place_order", placement_views.PlaceOrderView.as_view()),
    path("recurring-order/skip-next", membership_views.SkipNextView.as_view()),
    path("recurring-order/cancel", membership_views.CancelView.as_view()),
    path("update-membership-subscription", membership_views.UpdateMembershipView.as_view()),
]
