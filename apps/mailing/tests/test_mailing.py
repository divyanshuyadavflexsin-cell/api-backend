import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.tokens import issue_token
from apps.locations.models import Country
from apps.mailing.models import MailPlaceholder
from apps.vendors.models import UserBusinessDetail

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")


def person(user_type="sub_admin", email="s@example.com", actions=ALL, status=1, country=1, **extra):
    permission = [
        {
            "name": "Mail Management",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email,
        user_type=user_type,
        status=status,
        first_name="S",
        last_name="T",
        country_id=country,
        role=role.pk,
        **extra,
    )


def api(who=None, country=1):
    client = APIClient()
    if who:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID=str(country))
    return client


def template(**kw):
    return {"title": "Welcome", "subject": "Hello", "body": "<p>Hi [first_name]</p>", "footer": "<p>Bye</p>"} | kw


def test_templates_are_created_cleaned_listed_searched_changed_and_deleted():
    admin = person()
    made = api(admin).post(URL + "mail-templates", template(body="<p>Hi</p><script>x()</script>"), format="json").json()
    assert made["status"] is True and made["data"]["body"] == "<p>Hi</p>"
    tid = made["data"]["id"]
    api(admin).post(URL + "mail-templates", template(title="Zebra", subject="Stripes"), format="json")
    page = api(admin).get(URL + "mail-templates?keyword=stripe").json()
    assert [t["title"] for t in page["data"]] == ["Zebra"] and page["pagination"]["total_records"] == 1
    assert [t["title"] for t in api(admin).get(URL + "mail-templates?alphabetic_search=W").json()["data"]] == [
        "Welcome"
    ]
    assert [t["title"] for t in api(admin).get(URL + "mail-templates/all").json()["data"]] == ["Welcome", "Zebra"]
    upd = api(admin).put(URL + f"mail-templates/{tid}", {"subject": "Hi there"}, format="json").json()
    assert upd["data"]["subject"] == "Hi there" and upd["data"]["title"] == "Welcome"  # only what was sent changes
    assert (
        api(admin).put(URL + f"mail-templates/{tid}", {"title": ""}, format="json").json()["message"]
        == "The title field is required."
    )
    assert api(admin).delete(URL + f"mail-templates/{tid}").json()["status"] is True
    assert api(admin).delete(URL + f"mail-templates/{tid}").json()["message"] == "Template not found."


def test_template_fields_are_required_and_sized():
    admin = person()
    post = lambda **kw: api(admin).post(URL + "mail-templates", template(**kw), format="json").json()["message"]  # noqa: E731
    assert post(title="") == "The title field is required."
    assert post(subject="x" * 256) == "The subject may not be greater than 255 characters."
    assert post(body="<p></p>") == "The body field is required."
    assert post(footer="") == "The footer field is required."


def test_each_action_needs_its_permission_and_placeholders_are_listed():
    viewer = person(email="v@example.com", actions=["VIEW"])
    MailPlaceholder.objects.create(title="First Name", placeholder="[first_name]", created_at="2026-01-01T00:00:00Z")
    assert api(viewer).get(URL + "mail-templates").status_code == 200
    listed = api(viewer).get(URL + "mail-placeholders").json()["data"]
    assert "[first_name]" in [p["placeholder"] for p in listed]
    assert api(viewer).post(URL + "mail-templates", template(), format="json").status_code == 403
    assert api(viewer).put(URL + "mail-templates/1", {}, format="json").status_code == 403
    assert api(viewer).delete(URL + "mail-templates/1").status_code == 403
    assert api(viewer).post(URL + "send-custom-mail", {}, format="json").status_code == 403
    assert api(person("user", "c@example.com")).get(URL + "mail-templates").status_code == 403
    assert api().get(URL + "mail-templates").status_code == 401


def vendor(email, first="Vera", status=2, country=1, user_type="vendor", **extra):
    return User.objects.create(
        email=email, user_type=user_type, status=status, first_name=first, last_name="Z", country_id=country, **extra
    )


def test_the_recipient_list_is_approved_non_admin_accounts_of_the_country():
    admin = person()
    vendor("a@x.com", "Ann")
    vendor("pending@x.com", status=1)
    vendor("panama@x.com", country=2)
    vendor("gone@x.com", is_deleted=True)
    vendor("boss@x.com", user_type="admin")
    listed = api(admin).get(URL + "users-dropdown").json()["data"]
    assert [u["email"] for u in listed] == ["a@x.com"]


def test_a_mail_goes_to_chosen_people_with_their_own_values_escaped(mailoutbox):
    admin = person()
    ann = vendor("ann@x.com", "<b>Ann</b>")
    UserBusinessDetail.objects.create(user=ann, business_name="Ann & Co", store_name="Shop", mobile="123")
    bob = vendor("bob@x.com", "Bob")
    body = {
        "subject": "News",
        "body": "<p>Hi [first_name], [business_name] at [email]<script>x()</script></p>",
        "footer": "<p>Bye [last_name]</p>",
        "broadcast": False,
        "user_ids": f"{ann.pk},{bob.pk}",
    }
    done = api(admin).post(URL + "send-custom-mail", body, format="json").json()
    assert done["status"] is True and (done["sent"], done["failed"]) == (2, 0)
    by_to = {m.to[0]: m for m in mailoutbox}
    assert by_to["ann@x.com"].subject == "News | Pantheia"
    html = by_to["ann@x.com"].alternatives[0][0]
    assert "Hi &lt;b&gt;Ann&lt;/b&gt;, Ann &amp; Co at ann@x.com" in html  # the name cannot add markup
    assert "<script" not in html and "Bye Z" in html
    assert "Hi Bob" in by_to["bob@x.com"].body and "<" not in by_to["bob@x.com"].body  # a plain text version too


def test_everyone_means_the_recipient_list_and_the_checks_run_before_anything_is_sent(mailoutbox):
    admin = person()
    vendor("a@x.com")
    vendor("b@x.com")
    vendor("c@x.com", status=1)  # not approved
    vendor("d@x.com", country=2)  # another country
    vendor("e@x.com", user_type="admin")
    base = {"subject": "S", "body": "<p>b</p>", "footer": "<p>f</p>", "broadcast": True}
    post = lambda **kw: api(admin).post(URL + "send-custom-mail", base | kw, format="json").json()  # noqa: E731
    assert post(subject="")["message"] == "The subject field is required."
    assert post(body="<p></p>")["message"] == "The body field is required."
    assert post(footer="")["message"] == "The footer field is required."
    assert (
        post(broadcast=False, user_ids="")["message"] == "The user ids field is required when not sending to everyone."
    )
    assert post(broadcast=False, user_ids="9999")["message"] == "No users found."
    assert mailoutbox == []
    assert post()["sent"] == 2 and sorted(m.to[0] for m in mailoutbox) == ["a@x.com", "b@x.com"]


def test_a_big_send_is_refused_and_a_failing_mail_server_is_reported(settings, monkeypatch):
    admin = person()
    monkeypatch.setattr("apps.mailing.send_services.MAX_RECIPIENTS", 1)
    vendor("a@x.com")
    vendor("b@x.com")
    base = {"subject": "S", "body": "<p>b</p>", "footer": "<p>f</p>", "broadcast": True}
    refused = api(admin).post(URL + "send-custom-mail", base, format="json").json()
    assert refused["message"] == "A mail can be sent to at most 1 people at a time (this one has 2)."
    monkeypatch.setattr("apps.mailing.send_services.MAX_RECIPIENTS", 500)

    def broken(self, fail_silently=False):
        raise OSError("smtp down")

    monkeypatch.setattr("django.core.mail.message.EmailMessage.send", broken)
    failed = api(admin).post(URL + "send-custom-mail", base, format="json").json()
    assert failed == {"status": False, "message": "The mail could not be sent. Please try again later.", "code": 200}


def test_the_seed_command_fills_an_empty_list_with_every_field_the_send_fills_in_and_is_safe_to_run_again():
    from django.core.management import call_command

    from apps.mailing.send_services import _values

    user = User.objects.create(first_name="A", last_name="B", email="a@example.com", user_type="vendor", status=2)
    MailPlaceholder.objects.all().delete()
    call_command("seed_mail_placeholders")
    offered = {p.placeholder: p.title for p in MailPlaceholder.objects.all()}
    assert set(offered) == set(_values(user))  # the list offers exactly what a sent mail replaces
    assert offered["[business_name]"] == "Company Name"
    assert offered["[mobile]"] == "Company Contact Information"
    assert list(MailPlaceholder.objects.order_by("title").values_list("title", flat=True)) == [
        "Company Contact Information",
        "Company Name",
        "Email",
        "First Name",
        "Last Name",
        "Store Name",
    ]
    MailPlaceholder.objects.filter(placeholder="[email]").update(title="E-mail address")
    call_command("seed_mail_placeholders")  # nothing is added twice and a changed title is kept
    assert MailPlaceholder.objects.count() == 6
    assert MailPlaceholder.objects.get(placeholder="[email]").title == "E-mail address"
