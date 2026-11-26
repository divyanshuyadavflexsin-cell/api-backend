import datetime

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.locations.models import Bank
from apps.vendors.models import (
    AccountHolderInformation,
    UserBankDetail,
    UserBusinessDetail,
    UserDocument,
    UserTaxDetail,
    VendorApplicationComment,
)

from .test_vendor_status import URL, api, make, module, vendor, world  # noqa: F401  (world is an autouse fixture)

pytestmark = pytest.mark.django_db


def application(country=2):
    v = vendor(country=country)
    UserBusinessDetail.objects.create(
        user=v, business_name="Legal SA", store_name="Shop", mobile="123", pin_code="0801"
    )
    Bank.objects.create(id=9, name="Banco General", country_id=country)
    UserBankDetail.objects.create(user=v, user_bank_name="9", account_number="55", account_holder="Vera")
    UserTaxDetail.objects.create(user=v, tax_payer="individual", fullname="Vera Z", mailing_same_as_permanent="true")
    AccountHolderInformation.objects.create(
        user=v, first_name="Vera", city="Panama", dob=datetime.date(1990, 5, 4), country="panama"
    )
    UserDocument.objects.create(user=v, filename="a.png", document_type="license", path="documents/a.png")
    UserDocument.objects.create(user=v, filename="gone.png", document_type="bill", path="x", is_deleted=True)
    return v


def test_the_application_is_returned_part_by_part_with_documents_and_comments():
    admin, v = make("admin", "admin@example.com"), application()
    VendorApplicationComment.objects.create(
        user=v, type="1", comment="Bank letter?", status="1", comment_by=admin.pk, created_at=timezone.now()
    )
    body = api(admin, 2).get(URL + f"admin/vendor-details/{v.pk}").json()
    assert body["status"] is True
    assert body["user"]["email"] == v.email
    assert body["business"]["legal_name"] == "Legal SA" and body["business"]["pincode"] == "0801"
    assert body["bank"]["bank_name"] == "Banco General"  # the old data stores the bank's id
    assert body["tax"]["mailing_same_as_permanent"] is True
    assert body["verification"]["district"] == "Panama" and body["verification"]["dob"] == "1990-05-04"
    assert [d["filename"] for d in body["documents"]] == ["a.png"]  # the deleted one is not shown
    assert body["documents"][0]["url"].endswith("/storage/documents/a.png")
    assert [c["comment"] for c in body["comments"]["bank_details"]] == ["Bank letter?"]
    assert body["comments"]["bank_details"][0]["commented_by"]["first_name"] == admin.first_name
    assert body["comments"]["business_details"] == []


def test_missing_parts_are_null_and_only_staff_with_the_permission_see_a_vendor_of_their_country():
    admin, v = make("admin", "admin@example.com"), vendor()
    body = api(admin, 1).get(URL + f"admin/vendor-details/{v.pk}").json()
    assert (body["business"], body["bank"], body["tax"], body["verification"], body["documents"]) == (
        None,
        None,
        None,
        None,
        [],
    )
    assert api(admin, 2).get(URL + f"admin/vendor-details/{v.pk}").json()["status"] is False  # another country
    assert api(admin, 1).get(URL + "admin/vendor-details/99999").json()["status"] is False
    assert (
        api(module("supplier", "boss@example.com")).get(URL + f"admin/vendor-details/{v.pk}").json()["status"] is False
    )
    assert api(make("supplier", "nope@example.com")).get(URL + f"admin/vendor-details/{v.pk}").status_code == 403
    assert APIClient().get(URL + f"admin/vendor-details/{v.pk}").status_code == 401
