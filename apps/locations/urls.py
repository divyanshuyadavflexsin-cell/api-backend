from django.urls import path

from .reference_views import AccountTypeListView, BankListView, CountryListView, StateListView

urlpatterns = [
    path("country/list", CountryListView.as_view()),
    path("country/list-all", CountryListView.as_view()),
    path("state_by_country/list", StateListView.as_view()),
    path("account/type/list", AccountTypeListView.as_view()),
    path("bank/list", BankListView.as_view()),
]
