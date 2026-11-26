import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.tokens import issue_token
from apps.cms.models import CmsPage
from apps.common.html import clean_html, has_content
from apps.locations.models import Country

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")


def person(user_type="sub_admin", email="s@example.com", actions=ALL):
    permission = [
        {"name": " CMS Pages", "is_checked": True, "permission": [{"name": a, "is_checked": a in actions} for a in ALL]}
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name="S", last_name="T", country_id=1, role=role.pk
    )


def api(who=None):
    client = APIClient()
    if who:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def test_the_html_of_a_page_is_cleaned_of_scripts_and_handlers_but_keeps_what_the_editor_makes():
    dirty = (
        '<h2>About</h2><p onclick="x()">Hi <strong>there</strong><script>alert(1)</script></p>'
        '<a href="javascript:alert(1)">bad</a><a href="https://ok.example/x" target="_blank">good</a>'
        '<img src="https://img.example/a.png" onerror="y()"><table><tr><td colspan="2">c</td></tr></table>'
        '<iframe src="https://evil.example"></iframe><p style="color:red">styled</p>'
    )
    cleaned = clean_html(dirty)
    assert "<script" not in cleaned and "onclick" not in cleaned and "onerror" not in cleaned
    assert "javascript:" not in cleaned and "<iframe" not in cleaned and "style=" not in cleaned
    assert "<h2>About</h2>" in cleaned and "<strong>there</strong>" in cleaned and 'colspan="2"' in cleaned
    assert 'href="https://ok.example/x"' in cleaned and 'rel="noopener noreferrer"' in cleaned
    assert clean_html("<ul><li><p>a</p></li></ul><p></p><p> </p>") == "<ul><li><p>a</p></li></ul>"  # no empty tail
    assert has_content("<p>Hello</p>") and has_content('<p><img src="https://a/b.png"></p>')
    assert not has_content("<p></p>") and not has_content("<p>&nbsp;</p>") and not has_content(None)


def test_a_page_is_created_cleaned_listed_published_and_shown_to_the_storefront_only_when_published():
    admin = person()
    body = {"page": "about-us", "title": "About us", "content": "<p>Hi</p><script>alert(1)</script>"}
    created = api(admin).post(URL + "cms/create", body, format="json").json()
    assert created["status"] is True and created["data"]["content"] == "<p>Hi</p>"
    page_id = created["data"]["id"]
    listed = api(admin).get(URL + "cms").json()["data"]
    assert [(p["page"], p["is_active"]) for p in listed] == [("about-us", True)]
    assert [p["page"] for p in api().get(URL + "cms/public").json()["data"]] == ["about-us"]  # no sign in needed
    assert api(admin).post(URL + f"cms/activate/{page_id}", {"is_active": "0"}, format="json").json()["status"] is True
    assert api().get(URL + "cms/public").json()["data"] == []  # a hidden page is not public (Laravel sent it too)
    assert api(admin).post(URL + f"cms/activate/{page_id}", {"is_active": "1"}, format="json").json()["status"] is True
    updated = api(admin).post(
        URL + f"cms/update/{page_id}", {"title": "Who we are", "content": "<p>New</p>"}, format="json"
    )
    assert updated.json()["message"] == "Page Updated Successfully!"
    page = CmsPage.objects.get(pk=page_id)
    assert (page.title, page.content, page.page) == ("Who we are", "<p>New</p>", "about-us")  # the slug never changes


def test_page_names_titles_and_content_are_checked():
    admin = person()

    def make(**kw):
        body = {"page": "p", "title": "T", "content": "<p>x</p>"} | kw
        return api(admin).post(URL + "cms/create", body, format="json").json()

    assert make(page="bad slug!")["message"] == "The page may only contain letters, numbers, dashes and underscores."
    assert "greater than 50" in make(page="a" * 51)["message"]
    assert make(title="")["message"] == "The title field is required."
    assert make(content="<p></p>")["message"] == "The content field is required."
    assert make()["status"] is True
    assert make(page="P")["message"] == "The page has already been taken."  # the same name in capitals
    assert (
        api(admin).post(URL + "cms/update/9999", {"title": "x", "content": "<p>x</p>"}, format="json").json()["message"]
        == "Page not found"
    )
    assert (
        api(admin).post(URL + "cms/activate/1", {}, format="json").json()["message"]
        == "The is active field is required."
    )


def test_a_page_can_be_deleted_and_each_action_needs_its_permission():
    admin, viewer = person(), person(email="v@example.com", actions=["VIEW"])
    page_id = (
        api(admin)
        .post(URL + "cms/create", {"page": "p", "title": "T", "content": "<p>x</p>"}, format="json")
        .json()["data"]["id"]
    )
    assert api(viewer).get(URL + "cms").status_code == 200
    assert api(viewer).post(URL + "cms/create", {}, format="json").status_code == 403
    assert api(viewer).post(URL + f"cms/update/{page_id}", {}, format="json").status_code == 403
    assert api(viewer).post(URL + f"cms/activate/{page_id}", {"is_active": "0"}, format="json").status_code == 403
    assert api(viewer).delete(URL + f"cms/destroy/{page_id}").status_code == 403
    assert api(person("user", "c@example.com")).get(URL + "cms").status_code == 403
    assert api().get(URL + "cms").status_code == 401
    assert api(admin).delete(URL + f"cms/destroy/{page_id}").json()["message"] == "Page Deleted Successfully!"
    assert api(admin).delete(URL + f"cms/destroy/{page_id}").json()["message"] == "Page not found"
