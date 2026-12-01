from django.urls import path

from . import card_views as views

urlpatterns = [
    path("get/payment_method", views.CardListView.as_view()),
    path("payment/setup_intent", views.CardSetupView.as_view()),
    path("admin/payment-history", views.PaymentHistoryView.as_view()),
    path("payment_method/remove", views.CardRemoveView.as_view()),
    path("payment_method/update", views.CardUpdateView.as_view()),
    path("make-default-payment-method", views.CardDefaultView.as_view()),
]
