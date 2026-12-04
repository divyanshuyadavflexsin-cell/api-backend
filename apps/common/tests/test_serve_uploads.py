"""SERVE_UPLOADS lets Django serve /images/ and /storage/ where there is no web server alias (staging)."""

import importlib

import pytest
from django.test import Client, override_settings
from django.urls import clear_url_caches

import config.urls


def _reload():
    clear_url_caches()
    importlib.reload(config.urls)


@pytest.fixture
def uploads(tmp_path):
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "a.jpg").write_bytes(b"\xff\xd8\xff pretend jpeg")
    (tmp_path / "store_documents").mkdir()
    (tmp_path / "store_documents" / "d.jpg").write_bytes(b"doc")
    (tmp_path.parent / "secret.txt").write_text("not for the web")
    yield tmp_path
    _reload()  # leave the url configuration as the settings say


@pytest.mark.parametrize("on", [True, False])
def test_uploads_are_served_only_when_asked(uploads, on):
    with override_settings(SERVE_UPLOADS=on, DEBUG=False, UPLOAD_ROOT=uploads, ROOT_URLCONF="config.urls"):
        _reload()
        client = Client()
        picture = client.get("/images/uploads/a.jpg")
        paper = client.get("/storage/store_documents/d.jpg")
        assert picture.status_code == (200 if on else 404)
        assert paper.status_code == (200 if on else 404)
        if on:
            assert b"".join(picture.streaming_content).startswith(b"\xff\xd8\xff")


def test_a_path_outside_the_folder_is_refused(uploads):
    with override_settings(SERVE_UPLOADS=True, DEBUG=False, UPLOAD_ROOT=uploads, ROOT_URLCONF="config.urls"):
        _reload()
        client = Client(raise_request_exception=False)
        assert client.get("/images/../secret.txt").status_code in (400, 404)
        assert client.get("/images/uploads/../../secret.txt").status_code in (400, 404)
        assert client.get("/images/%2e%2e/secret.txt").status_code in (400, 404)
