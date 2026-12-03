import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.models import AccessToken
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language
from apps.vendors.models import UserBusinessDetail, VendorApplicationComment

pytestmark = pytest.mark.django_db

ALL = ["VIEW", "ADD", "EDIT", "DELETE"]
URL = "/api/v1/"


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)


def make(user_type, email, role=None, country=1, first="A", status=1):
    return User.objects.create(
        email=email, user_type=user_type, status=status, first_name=first, last_name="Z", country_id=country, role=role
    )


def api(who, country=None):
    client = APIClient()
    extra = {"HTTP_COUNTRY_ID": str(country)} if country else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", **extra)
    return client


def module(user_type, email, actions=ALL):
    permission = [
        {
            "name": "User Management",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return make(user_type, email, role=role.pk)


def vendor(email="v@example.com", first="Vera", status=1, country=1, role=None):
    return make("vendor", email, first=first, status=status, country=country, role=role)


def vendor_administrator(owner, country=1, name="Vendor Administrator"):
    return Role.objects.create(name=name, guard_name=str(owner.pk), country_id=country, permission="[]")


def post(client, path, **body):
    return client.post(URL + path, body, format="json").json()


def test_only_an_admin_or_sub_admin_sees_the_vendors_and_the_list_filters_by_status():
    admin, sub = make("admin", "admin@example.com"), module("sub_admin", "sub@example.com")
    for i, status in enumerate((0, 1, 2, 3)):
        v = vendor(f"v{i}@example.com", first=f"V{status}", status=status)
        UserBusinessDetail.objects.create(user=v, business_name=f"Biz {status}", store_name="Shop", mobile="1")
    vendor("pan@example.com", first="Pan", country=2)
    page = api(admin).get(URL + "admin/vendors", {"orderby": "status", "orderto": "asc"}).json()
    assert [(v["first_name"], v["status"]) for v in page["records"]] == [("V0", 0), ("V1", 1), ("V2", 2), ("V3", 3)]
    assert page["paginate"][0]["total_records"] == 4
    assert [v["first_name"] for v in api(admin).get(URL + "admin/vendors", {"status": 2}).json()["records"]] == ["V2"]
    assert len(api(sub).get(URL + "admin/vendors").json()["records"]) == 4
    # a vendor with the permission gets nothing: other vendors' details are not theirs
    assert api(module("vendor", "boss@example.com")).get(URL + "admin/vendors").json()["records"] == []
    assert api(make("vendor", "nope@example.com")).get(URL + "admin/vendors").status_code == 403
    assert APIClient().get(URL + "admin/vendors").status_code == 401


def test_approving_gives_the_default_role_only_to_a_vendor_without_one_and_sends_a_mail(mailoutbox):
    admin = make("admin", "admin@example.com")
    default = vendor_administrator(admin)
    fresh = vendor("a@example.com", first="Fresh", status=1)
    own_role = Role.objects.create(name="Own", guard_name="1", country_id=1, permission="[]")
    chosen = vendor("b@example.com", first="Chosen", status=1, role=own_role.pk)  # an admin gave this vendor a role
    assert post(api(admin), "admin/vendor/updateStatus", id=fresh.pk, status=2) == {
        "status": True,
        "message": "Vendor status updated successfully.",
        "code": 200,
    }
    post(api(admin), "admin/vendor/updateStatus", id=chosen.pk, status=2)
    fresh.refresh_from_db()
    chosen.refresh_from_db()
    assert (fresh.status, fresh.role) == (2, default.pk)
    assert (chosen.status, chosen.role) == (
        2,
        own_role.pk,
    )  # Laravel set one role on everybody and lost the admin's choice
    assert [m.to for m in mailoutbox] == [["a@example.com"], ["b@example.com"]]
    assert "approved" in mailoutbox[0].subject
    # saying it again changes nothing and mails nobody
    post(api(admin), "admin/vendor/updateStatus", id=fresh.pk, status=2)
    assert len(mailoutbox) == 2


def test_disapproving_mails_the_comments_that_were_sent_and_ends_the_session(mailoutbox):
    admin = make("admin", "admin@example.com")
    v = vendor(status=2)
    token, _ = issue_token(v)
    for section, text, status in (
        ("1", "Bank letter is blurry", "1"),
        ("0", "Add the store name", "1"),
        ("2", "Not sent yet", "0"),
    ):
        VendorApplicationComment.objects.create(
            user=v, type=section, comment=text, status=status, comment_by=admin.pk, created_at="2026-01-01T00:00:00Z"
        )
    assert post(api(admin), "admin/vendor/updateStatus", id=v.pk, status=3)["status"] is True
    body = mailoutbox[0].body
    assert "not approved" in mailoutbox[0].subject and "Bank Details:" in body and "Bank letter is blurry" in body
    assert "Business Details:" in body and "Not sent yet" not in body
    assert AccessToken.objects.filter(user=v, revoked_at__isnull=True).count() == 0
    stale = APIClient()
    stale.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert stale.get(URL + "roles").status_code == 401


@pytest.mark.parametrize("status", [0, 1])
def test_pending_and_inactive_send_no_mail_but_only_inactive_signs_the_vendor_out(status, mailoutbox):
    admin = make("admin", "admin@example.com")
    v = vendor(status=2)
    issue_token(v)
    assert (
        post(api(admin), "admin/vendor/updateStatus", id=v.pk, status=status)["status"] is True
    )  # Laravel crashed after saving
    assert mailoutbox == []
    live = AccessToken.objects.filter(user=v, revoked_at__isnull=True).count()
    assert (live > 0) == (status == 1)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"status": 2}, "The id field is required."),
        ({"id": 99999, "status": 2}, "Vendor not found!"),
        ({"id": "x", "status": 2}, "The id field is required."),
        (
            {"id": "VENDOR", "status": 9},
            "The status must be 0 (inactive), 1 (pending), 2 (approved) or 3 (disapproved).",
        ),
        ({"id": "VENDOR"}, "The status must be 0 (inactive), 1 (pending), 2 (approved) or 3 (disapproved)."),
    ],
)
def test_the_status_call_is_checked(body, message):
    admin, v = make("admin", "admin@example.com"), vendor()
    body = {k: (v.pk if x == "VENDOR" else x) for k, x in body.items()}
    assert post(api(admin), "admin/vendor/updateStatus", **body) == {"status": False, "message": message, "code": 200}
    v.refresh_from_db()
    assert v.status == 1


def test_nobody_changes_the_status_of_an_admin_a_customer_staff_or_a_vendor_of_another_country():
    """Laravel set the status of any user id: an admin could be switched off, a staff member made 'approved'."""
    admin, sub = make("admin", "admin@example.com"), module("sub_admin", "sub@example.com")
    others = [
        make("admin", "a2@example.com"),
        make("user", "c@example.com"),
        make("staff", "s@example.com"),
        vendor("pan@example.com", country=2),
    ]
    for target in others:
        assert post(api(admin), "admin/vendor/updateStatus", id=target.pk, status=0)["message"] == "Vendor not found!"
        assert post(api(admin), "admin/vendor/request-more-info", id=target.pk)["message"] == "Vendor not found!"
        target.refresh_from_db()
        assert target.status == 1
    # a vendor with the permission is not an admin: it cannot decide on vendors
    boss, v = module("vendor", "boss@example.com"), vendor()
    assert post(api(boss), "admin/vendor/updateStatus", id=v.pk, status=2)["message"] == "Vendor not found!"
    assert (
        api(module("sub_admin", "ro@example.com", ("VIEW",)))
        .post(URL + "admin/vendor/updateStatus", {"id": v.pk, "status": 2}, format="json")
        .status_code
        == 403
    )
    assert sub.pk


def test_request_more_info_sends_the_waiting_comments_and_a_link_and_marks_them_sent(mailoutbox):
    admin, v = make("admin", "admin@example.com"), vendor(first="Vera")
    for section, text, status in (
        ("0", "Add the store name", "0"),
        ("3", "Upload a clearer ID", "0"),
        ("1", "Old one", "1"),
    ):
        VendorApplicationComment.objects.create(
            user=v, type=section, comment=text, status=status, comment_by=admin.pk, created_at="2026-01-01T00:00:00Z"
        )
    assert post(api(admin), "admin/vendor/request-more-info", id=v.pk) == {
        "status": True,
        "message": "Requested more info successfully.",
        "code": 200,
    }
    v.refresh_from_db()
    assert v.prfl_edit_tkn and len(v.prfl_edit_tkn) >= 40 and v.prfl_edit_tkn_sts is True
    mail = mailoutbox[0]
    assert mail.to == ["v@example.com"] and f"tkn={v.prfl_edit_tkn}" in mail.body and f"user_id={v.pk}" in mail.body
    assert (
        "Business Details:" in mail.body
        and "Add the store name" in mail.body
        and "Upload a clearer ID" in mail.body
        and "Old one" not in mail.body
    )
    assert sorted(VendorApplicationComment.objects.filter(user=v).values_list("status", flat=True)) == ["1", "1", "1"]
    assert post(api(admin), "admin/vendor/request-more-info")["message"] == "The id field is required."


def test_comments_are_added_listed_and_their_status_changed_only_for_the_vendors_the_user_may_see():
    admin, other_country = make("admin", "admin@example.com"), vendor("pan@example.com", country=2)
    v = vendor()
    client = api(admin)
    added = post(client, "admin/comments", user_id=v.pk, type="1", comment="  Bank letter  ", status="0")
    assert added["status"] is True and VendorApplicationComment.objects.get(pk=added["id"]).comment == "Bank letter"
    listed = client.get(URL + "admin/comments", {"user_id": v.pk}).json()["records"]
    assert [(c["type"], c["comment"], c["status"], c["comment_by"]) for c in listed] == [
        ("1", "Bank letter", "0", admin.pk)
    ]
    assert (
        post(client, "admin/comments/update-status", id=added["id"], status="1")["message"]
        == "Status updated successfully"
    )
    assert VendorApplicationComment.objects.get(pk=added["id"]).status == "1"
    for body, message in (
        ({"user_id": v.pk, "type": "9", "comment": "x"}, "The type is not valid."),
        ({"user_id": v.pk, "type": "0", "comment": "  "}, "The comment field is required."),
        ({"user_id": v.pk, "type": "0", "comment": "x", "status": "7"}, "The status is not valid."),
        ({"user_id": other_country.pk, "type": "0", "comment": "x"}, "Vendor not found!"),
    ):
        assert post(client, "admin/comments", **body)["message"] == message
    assert (
        post(client, "admin/comments/update-status", id=added["id"], status="9")["message"]
        == "The status is not valid."
    )
    foreign = VendorApplicationComment.objects.create(
        user=other_country, type="0", comment="c", status="0", comment_by=1, created_at="2026-01-01T00:00:00Z"
    )
    assert post(client, "admin/comments/update-status", id=foreign.pk, status="1")["message"] == "Comment not found."
    assert client.get(URL + "admin/comments", {"user_id": other_country.pk}).json()["message"] == "Vendor not found!"
    assert api(make("vendor", "nope@example.com")).get(URL + "admin/comments", {"user_id": v.pk}).status_code == 403


def test_the_default_role_is_the_admins_vendor_administrator_of_the_vendors_country(mailoutbox):
    admin = make("admin", "admin@example.com")
    other = make("vendor", "boss@example.com", role=None)
    vendor_administrator(other)  # a vendor naming a role the same is not the admin's role
    india, panama = vendor("in@example.com", country=1), vendor("pa@example.com", country=2)
    for v in (india, panama):
        post(api(admin, v.country_id), "admin/vendor/updateStatus", id=v.pk, status=2)
        v.refresh_from_db()
        assert (v.status, v.role) == (2, None)  # no admin-made role yet: the approval still goes through
    mine_in, mine_pa = vendor_administrator(admin, 1), vendor_administrator(admin, 2, "vendor administrator")
    for v, role in (
        (vendor("in2@example.com", country=1), mine_in),
        (vendor("pa2@example.com", country=2), mine_pa),
    ):
        post(api(admin, v.country_id), "admin/vendor/updateStatus", id=v.pk, status=2)
        v.refresh_from_db()
        assert v.role == role.pk
    # vendors approved before the role existed are left as they are, and approving again does not change them
    post(api(admin), "admin/vendor/updateStatus", id=india.pk, status=2)
    india.refresh_from_db()
    assert india.role is None
    assert len(mailoutbox) == 4
