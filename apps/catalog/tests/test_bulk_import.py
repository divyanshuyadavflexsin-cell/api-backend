import io
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from apps.accounts.models import Role
from apps.catalog.bulk_file import HEADERS, SAMPLE
from apps.catalog.bulk_parse import parse_attribute_pairs, parse_keywords
from apps.catalog.models import (
    Attribute,
    AttributeValue,
    Product,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
)
from apps.payments.models import Discount
from apps.vendors.models import Store, StoreStaff

from .test_attributes import api, make_user
from .test_categories import category

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop(world, settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path
    store = Store.objects.create(created_by=1, country=world["india"])
    cat = category(world, "Phones")
    for code, name in (("en", "Percent"), ("en", "Fix"), ("es", "Por ciento"), ("es", "Reparar")):
        Discount.objects.create(discount_type=name, language=world[code])
    return {"store": store, "category": cat}


def line(**over):
    base = dict(zip(HEADERS, [""] * len(HEADERS), strict=True))
    base.update(
        product_name="Phone",
        product_sku="P-1",
        price="100",
        quantity="50",
        min_quantity="2",
        discount_type="percentage",
        discount="10",
    )
    base.update(over)
    return [str(base[h]) for h in HEADERS]


def csv_file(*rows, header=True, sample=True, name="products.csv"):
    out = io.StringIO()
    import csv

    writer = csv.writer(out)
    if header:
        writer.writerow(HEADERS)
    if sample:
        writer.writerow(SAMPLE)
    writer.writerows(rows)
    return SimpleUploadedFile(name, out.getvalue().encode(), content_type="text/csv")


def upload(client, shop, file, field="excel"):
    return client.post("/api/v1/import/product", {"store_id": shop["store"].pk, field: file}, format="multipart").json()


def test_attribute_pairs_follow_the_template():
    assert parse_attribute_pairs("Color,Size", "Color:Red,Blue;Size:L") == [
        ("Color", "Red"),
        ("Color", "Blue"),
        ("Size", "L"),
    ]
    assert parse_attribute_pairs("Color", "Color:Red;Size:L") == [("Color", "Red")]  # only the named attribute
    assert parse_attribute_pairs("", "Red,Blue") == []  # no name to attach the values to
    assert parse_attribute_pairs("Color", "Red,Blue") == [("Color", "Red"), ("Color", "Blue")]
    assert parse_attribute_pairs("Color:Red,Size:L", "") == [("Color", "Red"), ("Size", "L")]
    assert parse_keywords("a, B ; b,a:", []) == ["a", "B"]
    assert parse_keywords("", [("Color", "Red"), ("Size", "red")]) == ["Red"]


def test_import_creates_products_with_everything(shop):
    row = line(
        category_id=shop["category"].pk,
        attributes="Color",
        values="Color:Red,Blue",
        keywords="phone, smart",
        gtin="999",
    )
    body = upload(api(make_user()), shop, csv_file(row))
    assert body["status"] is True and body["summary"] == {
        "total_processed": 1,
        "total_errors": 0,
        "total_duplicates": 0,
    }
    item = body["data"][0]
    assert item["action"] == "created" and item["images_required"] is True
    assert [c["value"] for c in item["attribute_combinations"]] == ["Red", "Blue"]

    p = Product.objects.get()
    assert (p.store_id, p.product_sku, p.gtin, p.product_code, p.product_code_type, p.country_id) == (
        shop["store"].pk,
        "P-1",
        "999",
        "999",
        "GTIN",
        1,
    )
    assert p.quantity == 2 and p.total_quantity == 50 and p.price == 100 and p.special_price == 90.0  # 10% off, not 100
    en = ProductDescription.objects.get(product=p, language__language_code="en")
    assert en.product_keyword == "phone,smart" and en.slug == f"{p.pk}-phone" and en.discount_type is not None
    assert ProductCategoryMapping.objects.get(product=p).category_id == shop["category"].pk
    own = Attribute.objects.get(product=p)
    assert own.attributedescription_set.count() == 2 and AttributeValue.objects.filter(attribute=own).count() == 2
    assert ProductAttribute.objects.filter(product=p).count() == 2


def test_the_sample_line_and_empty_lines_are_skipped_but_a_real_first_line_is_not(shop):
    client = api(make_user())
    body = upload(client, shop, csv_file(line(), [""] * len(HEADERS)))
    assert body["summary"]["total_processed"] == 1  # the sample row (SKU123) is not imported
    body = upload(client, shop, csv_file(line(product_sku="P-2"), sample=False))
    assert body["summary"]["total_processed"] == 1 and Product.objects.count() == 2  # no sample, nothing lost


def test_importing_again_updates_by_sku_and_replaces_attributes(shop):
    client = api(make_user())
    upload(client, shop, csv_file(line(attributes="Color", values="Color:Red,Blue")))
    pid = Product.objects.get().pk
    body = upload(client, shop, csv_file(line(price="200", attributes="Size", values="Size:L")))
    assert body["data"][0]["action"] == "updated" and Product.objects.count() == 1
    p = Product.objects.get(pk=pid)
    assert p.price == 200
    assert [
        pa.attribute_value_id for pa in ProductAttribute.objects.filter(product=p)
    ] and ProductAttribute.objects.filter(product=p).count() == 1
    assert Attribute.objects.filter(product=p, is_deleted=False).count() == 1  # the old Color attribute is retired


def test_problem_lines_are_reported_and_the_rest_saved(shop):
    rows = [
        line(product_sku="OK-1"),
        line(product_sku="BAD-1", price="abc"),
        line(product_sku="BAD-2", category_id="99999"),
        line(product_sku="OK-1"),  # duplicate in the same file
        line(product_sku="BAD-3", country_id="77"),
    ]
    body = upload(api(make_user()), shop, csv_file(*rows))
    assert body["summary"] == {"total_processed": 1, "total_errors": 3, "total_duplicates": 1}
    assert any("price must be a number" in m for m in body["validation_errors"])
    assert any("category 99999 does not exist" in m for m in body["validation_errors"])
    assert any("Duplicate SKU 'OK-1'" in m for m in body["validation_errors"])
    assert any("country 77 does not exist" in m for m in body["validation_errors"])
    assert Product.objects.count() == 1


def test_excel_files_work_too(shop):
    book = Workbook()
    sheet = book.active
    sheet.append(HEADERS)
    sheet.append(SAMPLE)
    sheet.append(
        [
            1,
            "B",
            "Excel phone",
            "UPC",
            1234567890123,
            "M",
            "X-1",
            shop["category"].pk,
            99.5,
            "fixed",
            5,
            0,
            10,
            1,
            "d",
            "s",
            "",
            "",
            "",
            "",
            "",
        ]
    )
    buffer = io.BytesIO()
    book.save(buffer)
    file = SimpleUploadedFile("p.xlsx", buffer.getvalue())
    body = upload(api(make_user()), shop, file, field="file")
    assert body["summary"]["total_processed"] == 1
    p = Product.objects.get()
    assert (
        p.gtin == "1234567890123" and p.price == pytest.approx(99.5) and p.special_price == pytest.approx(94.5)
    )  # fixed 5 off


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        (
            "p.xls",
            b"x",
            "Old Excel files (.xls) are not supported. Save the file as .xlsx or .csv and upload it again.",
        ),
        ("p.pdf", b"x", "The file must be of type: csv, txt, xlsx."),
        ("p.xlsx", b"not a zip", "The file could not be read. Is it a valid Excel (.xlsx) file?"),
        (
            "p.csv",
            b"hello,world\n1,2\n",
            "The file does not look like the template. Download the sample file and use it.",
        ),
    ],
)
def test_bad_files_are_refused_with_a_clear_message(shop, name, content, message):
    body = upload(api(make_user()), shop, SimpleUploadedFile(name, content))
    assert body == {"status": False, "message": message, "code": 200}


def test_store_and_permission_rules(shop, world):
    client = api(make_user())
    assert (
        client.post("/api/v1/import/product", {"excel": csv_file(line())}, format="multipart").json()["message"]
        == "The store id field is required."
    )
    assert (
        client.post("/api/v1/import/product", {"store_id": shop["store"].pk}, format="multipart")
        .json()["message"]
        .startswith("The excel file is required")
    )
    assert (
        client.post("/api/v1/import/product", {"store_id": 999, "excel": csv_file(line())}, format="multipart").json()[
            "message"
        ]
        == "The selected store was not found."
    )

    staff = make_user("staff", "st@example.com")
    staff.role = Role.objects.create(
        name="imp",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "ADD", "is_checked": True}]}]
        ),
    ).pk
    staff.save()
    assert upload(api(staff), shop, csv_file(line()))["message"] == "You cannot add products to this store."
    StoreStaff.objects.create(store=shop["store"], user=staff)
    assert upload(api(staff), shop, csv_file(line()))["status"] is True
    assert (
        api(make_user("user", "c@example.com")).post("/api/v1/import/product", {}, format="multipart").status_code
        == 403
    )


def test_template_download(shop, settings):
    client = api(make_user())
    for kind, ext in (("csv", ".csv"), ("excel", ".xlsx")):
        body = client.post("/api/v1/product/bulk-upload/template", {"type": kind}, format="json").json()
        assert (
            body["status"] is True
            and body["data"]["filename"].endswith(ext)
            and body["data"]["download_url"].endswith(body["data"]["filename"])
        )
        assert (settings.UPLOAD_ROOT / "templates" / body["data"]["filename"]).exists()
    assert client.post("/api/v1/product/bulk-upload/template", {"type": "pdf"}, format="json").status_code == 422
    first = (settings.UPLOAD_ROOT / "templates").glob("*.csv")
    assert next(first).read_text().splitlines()[0] == ",".join(HEADERS)


def test_images_step_replaces_the_gallery_and_gives_values_pictures(shop):
    client = api(make_user())
    upload(client, shop, csv_file(line(attributes="Color", values="Color:Red")))
    p = Product.objects.get()
    value = AttributeValue.objects.get()
    body = client.post(
        "/api/v1/update/product/images",
        {
            "products": [
                {
                    "id": p.pk,
                    "images": [
                        {"image_name": "a.png", "dir_name": "uploads"},
                        {"image_name": "b.png", "dir_name": "uploads"},
                    ],
                    "attribute_images": [
                        {"attribute_value_id": value.pk, "image_name": "red.png", "dir_name": "uploads"},
                        {"attribute_value_id": 99999, "image_name": "x.png"},
                    ],
                },
                {"id": 99999},
            ]
        },
        format="json",
    ).json()
    assert body["status"] is True and body["summary"] == {"total_processed": 2, "total_updated": 1, "total_failed": 1}
    assert list(ProductGallery.objects.filter(product=p).values_list("image_name", flat=True)) == ["a.png", "b.png"]
    assert ProductDescription.objects.get(product=p, language__language_code="en").featured_image_name == "a.png"
    value.refresh_from_db()
    assert value.image_name == "red.png" and body["data"]["updated"][0]["attribute_images_saved"] == 1
    again = client.post("/api/v1/update/product/images", {"products": [{"id": p.pk}]}, format="json").json()
    assert (
        again["data"]["updated"][0]["status"] == "preserved" and ProductGallery.objects.filter(product=p).count() == 2
    )


def test_a_file_with_only_the_sample_line_says_so(shop):
    body = upload(api(make_user()), shop, csv_file())
    assert body == {
        "status": False,
        "message": "No products found in the file. The sample line is ignored: add your products below it.",
        "code": 200,
    }
    assert not Product.objects.exists()
