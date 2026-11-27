from django.urls import path

from .storefront_views import PromosByProductsView

urlpatterns = [
    path("recurring-promos/by-products", PromosByProductsView.as_view()),
]
