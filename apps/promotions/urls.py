from django.urls import path

from . import views

urlpatterns = [
    path("promo-codes", views.PromoCodeListView.as_view()),
    path("promo-codes/<int:promo_id>", views.PromoCodeDetailView.as_view()),
    path("recurrences", views.RecurrenceListView.as_view()),
]
