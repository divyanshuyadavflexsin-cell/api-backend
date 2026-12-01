import pytest
from django.test import override_settings

from apps.accounts.staff_mail import send_invitation
from apps.vendors.vendor_mail import send_application_mail

pytestmark = pytest.mark.django_db


def html_of(message) -> str:
    (page, kind), *_ = message.alternatives
    assert kind == "text/html"
    return page


@override_settings(EMAIL_ASSET_BASE_URL="https://files.example.com/img", HELP_CENTER_URL="https://help.example.com")
def test_a_request_for_more_information_has_the_old_design_and_keeps_its_plain_text(mailoutbox):
    send_application_mail(
        kind="more",
        email="v@example.com",
        name="Deepak",
        grouped={"Business Details": ["ds"], "Bank Details": ["add correct bank details"]},
        link="https://shop.example.com/edit?tkn=abc&user_id=1",
    )
    (message,) = mailoutbox
    page = html_of(message)
    assert message.subject == "Additional information required"
    assert "Dear Deepak," in page and "Upon reviewing your vendor account application" in page
    assert "<h5>Business Details</h5><ul><li>ds</li></ul>" in page and "<li>add correct bank details</li>" in page
    assert 'src="https://files.example.com/img/logo-2.png"' in page and "background-color: #002855" in page
    assert ">Additional information required</h1>" in page  # the title bar is the subject
    assert (
        'href="https://shop.example.com/edit?tkn=abc&amp;user_id=1"' in page and "Edit My Account Application" in page
    )
    assert "Do not share your account application link with anyone" in page
    assert "The Pantheia Team" in page and "Download the App!" in page and "Conditions of Use" in page
    assert 'href="https://help.example.com"' in page and "mailto:support@pantheia.com" in page
    assert "Please correct your application here:" in message.body  # a mail program without HTML still has the text


def test_a_decision_mail_shows_the_comments_and_the_spanish_one_is_in_spanish(mailoutbox):
    send_application_mail(kind="denied", email="v@example.com", name="Ana", grouped={"Tax Details": ["no ID"]})
    send_application_mail(kind="approved", email="v@example.com", name="Ana", language="es")
    denied, approved = mailoutbox
    assert "Dear Ana," in html_of(denied) and "<li>no ID</li>" in html_of(denied)
    assert "we were unable to approve your account" in html_of(denied)
    page = html_of(approved)
    assert "Hola Ana," in page and "¡Descarga la aplicación!" in page and "El Equipo de Pantheia" in page
    assert "AVISO:" in page and "v@example.com</p>" in page  # the address is shown big, as in the old mail


def test_what_people_typed_cannot_add_markup_to_a_mail(mailoutbox):
    send_application_mail(
        kind="denied",
        email="v@example.com",
        name='<script>alert("x")</script>',
        grouped={"<b>Section</b>": ['<img src=x onerror="y">']},
    )
    page = html_of(mailoutbox[0])
    assert "<script>" not in page and "<b>Section</b>" not in page and "<img src=x" not in page
    assert "&lt;script&gt;" in page and "&lt;b&gt;Section&lt;/b&gt;" in page


def test_the_staff_invitation_has_the_same_design(mailoutbox):
    send_invitation(email="s@example.com", name="Sam", account="sub admin")
    page = html_of(mailoutbox[0])
    assert "Hello Sam," in page and "A sub admin account was created for you (s@example.com)." in page
    assert "/forgot-password" in page and "background-color: #002855" in page
    assert "forgot-password" in mailoutbox[0].body  # the plain text still sends the person to the same place
