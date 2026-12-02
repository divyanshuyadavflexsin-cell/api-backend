"""CORS: a browser app on another origin may call the API only when `CORS_ALLOWED_ORIGINS` lists its origin."""

from django.test import override_settings
from rest_framework.test import APIClient

ORIGIN = "http://localhost:4200"
ALLOWED = override_settings(CORS_ALLOWED_ORIGINS=[ORIGIN])
HEADER = "access-control-allow-origin"


def get(url, origin=ORIGIN, **extra):
    return APIClient().get(url, HTTP_ORIGIN=origin, **extra)


def preflight(url, wanted_headers="authorization,content-type", origin=ORIGIN, method="POST"):
    return APIClient().options(
        url,
        HTTP_ORIGIN=origin,
        HTTP_ACCESS_CONTROL_REQUEST_METHOD=method,
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS=wanted_headers,
    )


def test_by_default_no_cross_origin_access_is_given(db):
    res = get("/api/v1/health")
    assert res.status_code == 200 and HEADER not in res
    assert HEADER not in preflight("/api/v1/health")


@ALLOWED
def test_an_allowed_origin_gets_its_own_origin_back(db):
    res = get("/api/v1/health")
    assert res.status_code == 200 and res[HEADER] == ORIGIN
    assert "access-control-allow-credentials" not in res  # Bearer token, no cookies


@ALLOWED
def test_a_preflight_is_answered_before_the_gate_that_wants_a_token(db):
    res = preflight("/api/v1/my-orders")  # a private route: the browser sends no token in a preflight
    assert res.status_code in (200, 204)
    assert res[HEADER] == ORIGIN
    allowed_headers = res["access-control-allow-headers"].lower()
    assert "authorization" in allowed_headers and "content-type" in allowed_headers
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        assert method in res["access-control-allow-methods"]


@ALLOWED
def test_the_custom_headers_of_the_api_are_allowed(db):
    wanted = "x-onboarding-token,x-profile-edit-token,country-id,authorization"
    res = preflight("/api/v1/vendor-signup-panama-web", wanted_headers=wanted)
    assert res.status_code in (200, 204)
    allowed_headers = res["access-control-allow-headers"].lower()
    for name in ("x-onboarding-token", "x-profile-edit-token", "country-id"):
        assert name in allowed_headers


@ALLOWED
def test_a_disallowed_origin_gets_no_cors_header(db):
    assert HEADER not in get("/api/v1/health", origin="http://evil.example")
    assert HEADER not in preflight("/api/v1/health", origin="http://evil.example")
    assert HEADER not in get("/api/v1/health", origin="http://localhost:4201")  # the port counts


@ALLOWED
def test_a_401_from_the_gate_carries_the_cors_header_too(db):
    res = get("/api/v1/my-orders")  # private route, no token
    assert res.status_code == 401
    assert res[HEADER] == ORIGIN  # without it the browser app could not even read the "Unauthenticated." answer


@ALLOWED
def test_a_404_and_an_error_answer_carry_it_as_well(db):
    assert get("/api/v1/no-such-route")[HEADER] == ORIGIN


@ALLOWED
def test_cors_applies_only_to_the_api_paths(db):
    assert HEADER not in get("/somewhere-else")


@override_settings(CORS_ALLOWED_ORIGINS=["*"])
def test_the_wildcard_is_never_accepted_by_the_setting_check():
    from django.core.checks import run_checks

    assert any(error.id.startswith("corsheaders") for error in run_checks())
