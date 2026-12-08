import json
import logging

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient, APIRequestFactory

from apps.accounts.models import Role, User
from apps.authn.permissions import PolicyPermission
from apps.authn.policy import PUBLIC, can, policy_of, requires
from apps.authn.tokens import issue_token
from apps.catalog.models import Attribute
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def world(db):
    Country.objects.create(id=1, name="India")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)


def role_json(**modules):
    """role_json(Product=["VIEW", "ADD"]) -> the role JSON the panel stores."""
    return json.dumps(
        [
            {"name": name, "is_checked": True, "permission": [{"name": a, "is_checked": True} for a in actions]}
            for name, actions in modules.items()
        ]
    )


def user_with(role_permission: str | None, user_type="staff", email="u@example.com") -> User:
    role = (
        Role.objects.create(name="r", guard_name="web", permission=role_permission)
        if role_permission is not None
        else None
    )
    return User.objects.create(email=email, user_type=user_type, status=1, role=role.pk if role else None, country_id=1)


def client_for(user: User) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return client


# ---------------------------------------------------------------- the rule itself
def test_admin_may_do_everything_and_customers_nothing(world):
    assert can(user_with(None, "admin", "a@x.io"), "Anything", "DELETE")
    assert not can(user_with(role_json(Product=["VIEW"]), "user", "c@x.io"), "Product", "VIEW")  # a shopper


def test_staff_need_the_module_on_and_the_action_ticked(world):
    staff = user_with(role_json(Product=["VIEW", "ADD"]))
    assert can(staff, "Product", "VIEW") and can(staff, "Product", "ADD")
    assert not can(staff, "Product", "DELETE")  # action not ticked
    assert not can(staff, "Store", "VIEW")  # module absent


def test_a_module_switched_off_blocks_its_actions(world):
    off = json.dumps([{"name": "Product", "is_checked": False, "permission": [{"name": "VIEW", "is_checked": True}]}])
    assert not can(user_with(off), "Product", "VIEW")


def test_an_unticked_action_inside_an_on_module_is_refused(world):
    mixed = json.dumps(
        [
            {
                "name": "Product",
                "is_checked": True,
                "permission": [{"name": "VIEW", "is_checked": True}, {"name": "ADD", "is_checked": False}],
            }
        ]
    )
    staff = user_with(mixed)
    assert can(staff, "Product", "VIEW") and not can(staff, "Product", "ADD")


def test_module_names_ignore_case_and_spacing(world):
    assert can(user_with(role_json(Promocode=["VIEW"])), "Promo Code", "VIEW")  # both spellings exist in the data
    assert can(user_with(role_json(**{"product attribute": ["VIEW"]}), email="b@x.io"), "Product Attribute", "VIEW")


@pytest.mark.parametrize("permission", [None, "", "not json", "{}", "[]"])
def test_no_role_or_a_broken_role_grants_nothing(world, permission):
    assert not can(user_with(permission), "Product", "VIEW")


def test_vendors_are_checked_like_staff(world):
    vendor = user_with(role_json(Product=["VIEW"]), "vendor")
    assert can(vendor, "Product", "VIEW") and not can(vendor, "Product", "ADD")


# ------------------------------------------------------- enforcement on real endpoints
LIST, CREATE, DELETE = (
    "/api/v1/product/attribute/list",
    "/api/v1/product/attribute/create",
    "/api/v1/product/attribute/delete/1",
)
BODY = {"type": "text", "attribute_name": "X"}


def test_each_attribute_endpoint_needs_its_own_action(world):
    viewer = client_for(user_with(role_json(**{"Product Attribute": ["VIEW"]})))
    assert viewer.get(LIST).status_code == 200
    assert viewer.post(CREATE, BODY, format="json").status_code == 403
    assert viewer.delete(DELETE).status_code == 403

    editor = client_for(user_with(role_json(**{"Product Attribute": ["VIEW", "ADD", "DELETE"]}), email="e@x.io"))
    assert editor.post(CREATE, BODY, format="json").json()["status"] is True
    made = Attribute.objects.latest("id").pk  # the one just made (its id depends on what ran before)
    assert (
        editor.delete(f"/api/v1/product/attribute/delete/{made}").json()["message"]
        == "Product attribute has been deleted successfully."
    )
    missing = editor.delete("/api/v1/product/attribute/delete/999").json()
    assert missing["message"] == "Product attribute not found."  # allowed in, then a clean business error


def test_the_category_screens_may_list_attributes_without_the_attribute_module(world):
    category_user = client_for(user_with(role_json(Category=["ADD"])))
    assert category_user.get(LIST).status_code == 200
    assert category_user.post(CREATE, BODY, format="json").status_code == 403


def test_a_user_with_no_permissions_and_a_shopper_are_both_refused(world):
    assert client_for(user_with(role_json(Store=["VIEW"]))).get(LIST).status_code == 403
    assert (
        client_for(user_with(role_json(**{"Product Attribute": ["VIEW"]}), "user", "s@x.io")).get(LIST).status_code
        == 403
    )


def test_the_refusal_has_the_api_error_shape(world):
    body = client_for(user_with(role_json(Store=["VIEW"]))).get(LIST).json()
    assert body == {"status": False, "message": "You do not have permission to do this.", "code": 403}


def test_the_role_is_read_on_every_request_so_a_change_takes_effect_at_once(world):
    staff = user_with(role_json(**{"Product Attribute": ["VIEW"]}))
    client = client_for(staff)
    assert client.get(LIST).status_code == 200
    Role.objects.filter(pk=staff.role).update(permission=role_json(Store=["VIEW"]))
    assert client.get(LIST).status_code == 403


# ---------------------------------------------------------------- the middleware gate
def test_a_protected_url_without_credentials_is_turned_away_before_the_view(world):
    res = APIClient().get(LIST)
    assert res.status_code == 401 and res.json() == {"message": "Unauthenticated."}


def test_public_urls_and_unknown_urls_are_not_blocked_by_the_gate(world):
    assert APIClient().get("/api/v1/health").status_code == 200
    assert (
        APIClient().post("/api/v1/login", {}, format="json").status_code == 200
    )  # reaches the view (validation message)
    assert APIClient().get("/api/v1/does-not-exist").status_code == 404


# ------------------------------------------------------------ deny by default (the guard)
def _api_views(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _api_views(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern) and prefix.startswith("api/v1/"):
            yield prefix + str(p.pattern), getattr(p.callback, "cls", None)


def test_every_api_endpoint_declares_a_policy():
    """If someone adds an endpoint and forgets to say who may call it, this fails (and at runtime it is refused)."""
    offenders = [
        path
        for path, view in _api_views(get_resolver().url_patterns)
        if view and policy_of(view, "GET") is None and not isinstance(getattr(view, "policy", None), dict)
    ]
    assert not offenders, f"endpoints without a policy: {offenders}"
    assert len(list(_api_views(get_resolver().url_patterns))) >= 7


def test_a_view_without_a_policy_is_refused():
    class Forgotten:  # a view whose author forgot to declare a policy
        pass

    request = APIRequestFactory().get("/x")
    request.user = User(user_type="admin", is_deleted=False)
    assert PolicyPermission().has_permission(request, Forgotten()) is False


def test_policy_mapping_per_method_is_supported():
    class Both:
        policy = {"GET": PUBLIC, "POST": requires("Product", "ADD")}

    assert policy_of(Both(), "GET") is PUBLIC and policy_of(Both(), "POST").any_of == (("Product", "ADD"),)
    assert policy_of(Both(), "DELETE") is None


# -------------------------------------------------------------------------- audit mode
def test_audit_mode_lets_a_denied_request_through_but_logs_it(world, caplog):
    client = client_for(user_with(role_json(Store=["VIEW"])))
    with override_settings(POLICY_MODE="audit"), caplog.at_level(logging.WARNING, logger="apps.authn.policy"):
        assert client.get(LIST).status_code == 200
    assert any("WOULD DENY GET /api/v1/product/attribute/list" in r.message for r in caplog.records)
    assert client.get(LIST).status_code == 403  # back to enforcing


def test_audit_mode_never_lets_through_a_view_that_declares_no_policy(world):
    class Forgotten:
        pass

    request = APIRequestFactory().get("/x")
    request.user = User(user_type="admin", is_deleted=False)
    with override_settings(POLICY_MODE="audit"):
        assert PolicyPermission().has_permission(request, Forgotten()) is False


def test_production_refuses_to_start_in_audit_mode(monkeypatch):
    import subprocess
    import sys

    code = "import os; os.environ.update(SECRET_KEY='x'*40, ALLOWED_HOSTS='a', DATABASE_URL='sqlite://:memory:', POLICY_MODE='audit'); import config.settings.prod"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=".")  # noqa: S603
    assert "POLICY_MODE must be" in done.stderr
