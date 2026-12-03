"""Storefront Phase 5: `panama_province`, the province and district lists of the Panama address forms."""

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_the_list_is_public_and_keeps_the_laravel_shape():
    body = APIClient().get("/api/v1/panama_province").json()
    assert body["status"] is True and body["message"] == "Get record successfully" and body["code"] == 200
    records = {r["province"]: [d["district_name"] for d in r["district"]] for r in body["records"]}
    assert len(records) == 8
    assert records["Chiriquí"] == ["David", "Bugaba", "Puerto Armuelles"]
    assert records["Panamá"] == ["Panamá"]


def test_bocas_del_toro_no_longer_lists_the_districts_of_veraguas():
    records = {r["province"]: r["district"] for r in APIClient().get("/api/v1/panama_province").json()["records"]}
    bocas = [d["district_name"] for d in records["Bocas del Toro"]]
    assert "Santiago" not in bocas and "Soná" not in bocas and "Changuinola" in bocas
    assert [d["district_name"] for d in records["Veraguas"]] == ["Santiago", "Soná"]
