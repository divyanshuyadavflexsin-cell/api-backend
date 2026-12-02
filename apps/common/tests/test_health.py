from unittest import mock

import pytest
from django.conf import settings
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_health_is_public_and_uses_the_laravel_envelope():
    res = APIClient().get("/api/v1/health")
    assert res.status_code == 200
    assert res.json() == {"status": True, "message": "OK", "code": 200}


def test_health_reports_database_failure_without_leaking_details():
    with mock.patch("apps.common.views.connection.cursor", side_effect=RuntimeError("secret host db.internal:3306")):
        res = APIClient().get("/api/v1/health")
    assert res.status_code == 503
    assert res.json() == {"status": False, "message": "Database unavailable.", "code": 503}
    assert "db.internal" not in res.content.decode()


def test_urls_have_no_trailing_slash_like_the_laravel_api():
    assert APIClient().get("/api/v1/health/").status_code == 404


def test_endpoints_are_private_by_default():
    perms = settings.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"]
    assert perms == ["apps.authn.permissions.PolicyPermission"]  # deny by default: a view must declare a policy


def test_a_json_body_nested_thousands_of_levels_deep_is_a_400_not_a_500():
    from rest_framework.test import APIClient

    deep = "[" * 3000 + "]" * 3000
    for url in ("/api/v1/verify_email", "/api/v1/user_login", "/api/v1/vendor-legal-name/verify"):
        response = APIClient().post(url, data=deep, content_type="application/json")
        assert response.status_code == 400, url
        assert response.json() == {"status": False, "message": "The request is not valid.", "code": 400}
