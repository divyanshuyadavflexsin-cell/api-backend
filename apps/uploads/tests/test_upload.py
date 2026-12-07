from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.locations.models import Country

pytestmark = pytest.mark.django_db


def client(user_type="admin"):
    Country.objects.get_or_create(id=1, defaults={"name": "India"})
    user = User.objects.create(email=f"{user_type}@example.com", user_type=user_type, status=1, country_id=1)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return c


def png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _upload_root(settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path


def test_a_picture_is_stored_under_a_new_name(tmp_path):
    body = (
        client()
        .post(
            "/api/v1/upload/image", {"document": SimpleUploadedFile("../../evil name.png", png())}, format="multipart"
        )
        .json()
    )
    assert body["status"] is True and body["dir_name"] == "uploads"
    assert body["image_name"].endswith(".png") and "evil" not in body["image_name"]
    assert (tmp_path / "uploads" / body["image_name"]).exists()
    assert body["url"].endswith(f"/images/uploads/{body['image_name']}")


@pytest.mark.parametrize(
    ("content", "message"),
    [(b"<?php echo 1;", "The file is not a valid image."), (b"", "The file is not a valid image.")],
)
def test_a_file_that_is_not_a_picture_is_refused(content, message):
    res = client().post("/api/v1/upload/image", {"document": SimpleUploadedFile("a.png", content)}, format="multipart")
    assert res.json() == {"status": False, "message": message, "code": 200}


def test_missing_file_and_customers(tmp_path):
    assert client().post("/api/v1/upload/image", {}, format="multipart").json()["message"].startswith("The document")
    assert client("user").post("/api/v1/upload/image", {}, format="multipart").status_code == 403
    assert APIClient().post("/api/v1/upload/image", {}, format="multipart").status_code == 401


def test_save_document_takes_word_files_only_when_asked_to(settings, tmp_path):
    import zipfile

    from apps.uploads.storage import UploadError, save_document

    settings.UPLOAD_ROOT = tmp_path
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    word = SimpleUploadedFile("deed.docx", out.getvalue())
    assert save_document(word)["image_name"].endswith("_deed.docx")  # the vendor sign-up upload still takes Word
    with pytest.raises(UploadError, match="Only JPG, PNG, TIFF and PDF"):
        save_document(SimpleUploadedFile("deed.docx", out.getvalue()), allow_word=False)  # a store's does not
    assert save_document(SimpleUploadedFile("a.pdf", b"%PDF-1"), allow_word=False)["image_name"].endswith("_a.pdf")
