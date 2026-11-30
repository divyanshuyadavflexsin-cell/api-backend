from django.urls import path

from . import views

urlpatterns = [
    path("dashboard", views.DashboardView.as_view()),
    path("sales-cancellation-report", views.SalesCancellationView.as_view()),
    path("vendor/list-by-country", views.VendorListView.as_view()),
    path("vendor/sales-comparison", views.SalesComparisonView.as_view()),
    path("admin/vendor/customers", views.VendorCustomersView.as_view()),
    path("vendor/products", views.VendorProductsView.as_view()),
    path("get-subcategories", views.SubcategoriesView.as_view()),
    path("get-districts-by-country", views.DistrictsView.as_view()),
    path("get-townships-by-district", views.TownshipsView.as_view()),
    path("vendor/customer-age-gender", views.DemographicOptionsView.as_view()),
]
