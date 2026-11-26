from django.urls import path

from . import views

urlpatterns = [
    path("dashboard", views.DashboardView.as_view()),
    path("sales-cancellation-report", views.SalesCancellationView.as_view()),
    path("vendor/list-by-country", views.VendorListView.as_view()),
]
