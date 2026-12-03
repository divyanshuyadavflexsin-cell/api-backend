from django.urls import path

from . import address_views
from .reference_views import AccountTypeListView, BankListView, CountryListView, PanamaProvinceView, StateListView

urlpatterns = [
    path("address/list", address_views.AddressListView.as_view()),
    path("address/create", address_views.AddressCreateView.as_view()),
    path("address/update/<int:address_id>", address_views.AddressUpdateView.as_view()),
    path("address/delete/<int:address_id>", address_views.AddressDeleteView.as_view()),
    path("address/create/default", address_views.AddressDefaultView.as_view()),
    path("country/list", CountryListView.as_view()),
    path("country/list-all", CountryListView.as_view()),
    path("state_by_country/list", StateListView.as_view()),
    path("account/type/list", AccountTypeListView.as_view()),
    path("bank/list", BankListView.as_view()),
    path("panama_province", PanamaProvinceView.as_view()),
]
