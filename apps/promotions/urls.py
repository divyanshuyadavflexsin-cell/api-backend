from django.urls import path

from . import views

urlpatterns = [
    path("promo-codes", views.PromoCodeListView.as_view()),
    path("promo-codes/<int:promo_id>", views.PromoCodeDetailView.as_view()),
    path("recurring-promos", views.RecurringPromoListView.as_view()),
    path("recurring-promos/<int:promo_id>", views.RecurringPromoDetailView.as_view()),
    path("recurrences", views.RecurrenceListView.as_view()),
    path("recurrences/<int:recurrence_id>", views.RecurrenceDetailView.as_view()),
]
