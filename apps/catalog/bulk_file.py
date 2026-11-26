"""Reading the bulk upload file and building its template (Laravel `ProductController@ImportProduct` read the file
by column position, skipped the first two rows blindly, and `BulkProductController` wrote the template with a lock
password in the source code)."""

import csv
import io
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000

HEADERS = [
    "country_id",
    "brand",
    "product_name",
    "product_code_type",
    "gtin",
    "mpn",
    "product_sku",
    "category_id",
    "price",
    "discount_type",
    "discount",
    "tax_on_product",
    "quantity",
    "min_quantity",
    "product_description",
    "product_specification",
    "keywords",
    "attributes",
    "values",
    "meta_title",
    "meta_description",
]
SAMPLE = [
    "1",
    "Sample Brand",
    "Sample Product Name",
    "UPC",
    "1234567890123",
    "MPN123",
    "SKU123",
    "1",
    "100.00",
    "percentage",
    "10",
    "5",
    "100",
    "1",
    "This is a sample product description",
    "Sample product specifications",
    "sample, product, keywords",
    "Color,Size,Material",
    "Color:Red,Blue,Green;Size:L,XL;Material:Cotton,Steel",
    "Sample Meta Title",
    "Sample meta description for SEO",
]


class FileProblem(ValueError):
    """A message that is safe to show to the person who uploaded the file."""


def read_rows(upload) -> list[list[str]]:
    """The rows of a .csv, .txt or .xlsx file as lists of text. Old .xls files are not supported."""
    name = (upload.name or "").lower()
    if upload.size > MAX_BYTES:
        raise FileProblem("The file must not be larger than 5 MB.")
    data = upload.read()
    if name.endswith((".csv", ".txt")):
        text = data.decode("utf-8-sig", errors="replace")
        rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]
    elif name.endswith(".xlsx"):
        try:
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        except Exception:
            raise FileProblem("The file could not be read. Is it a valid Excel (.xlsx) file?") from None
        rows = [["" if cell is None else _text(cell) for cell in row] for row in sheet.iter_rows(values_only=True)]
    elif name.endswith(".xls"):
        raise FileProblem(
            "Old Excel files (.xls) are not supported. Save the file as .xlsx or .csv and upload it again."
        )
    else:
        raise FileProblem("The file must be of type: csv, txt, xlsx.")
    rows = [r for r in rows if any(cell for cell in r)]
    if len(rows) > MAX_ROWS + 1:
        raise FileProblem(f"The file has more than {MAX_ROWS} rows. Split it into smaller files.")
    return rows


def _text(cell) -> str:
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))  # Excel stores 100 as 100.0; a GTIN must not end in ".0"
    return str(cell).strip()


def column_map(header: list[str]) -> dict[str, int]:
    """Column index by header name, so a reordered or trimmed file still reads right. Laravel read by position."""
    names = [h.strip().lower() for h in header]
    return {name: names.index(name) for name in HEADERS if name in names}


def is_sample_row(row: dict[str, str]) -> bool:
    """The template's example line, which people often leave in the file."""
    return (
        row.get("product_sku") == SAMPLE[HEADERS.index("product_sku")]
        and row.get("product_name") == SAMPLE[HEADERS.index("product_name")]
    )


def build_template(kind: str) -> tuple[str, str]:
    """Writes the template under the uploads folder. Returns (file name, path relative to the public folder)."""
    stamp = timezone.now().strftime("%Y-%m-%d_%H%M%S")
    folder = Path(settings.UPLOAD_ROOT) / "templates"
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "csv":
        name = f"bulk_product_template_{stamp}.csv"
        with (folder / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(HEADERS)
            writer.writerow(SAMPLE)
    else:
        name = f"bulk_product_template_{stamp}.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Products"
        sheet.append(HEADERS)
        sheet.append(SAMPLE)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in sheet.iter_rows(min_row=1, max_row=2):
            for cell in row:
                cell.fill = PatternFill("solid", start_color="FFF2F2F2")
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 22
        book.save(folder / name)
    return name, f"templates/{name}"
