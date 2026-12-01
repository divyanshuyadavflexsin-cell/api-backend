"""Writes apps/<app>/models.py from legacy_schema.json + registry.py + relations.py.

    python tools/legacy_schema/generate_models.py

Re-running overwrites the generated models, so hand edits belong in registry.py (or in services/selectors),
never in models.py.
"""

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import registry as R  # noqa: E402
from relations import RELATIONS  # noqa: E402

ROOT = HERE.parent.parent
SCHEMA = json.loads((HERE / "legacy_schema.json").read_text())["tables"]
BOOL_ENUMS = {("0", "1"), ("1", "0")}
APPS_DIR = ROOT / "apps"


def class_name(table: str) -> str:
    if table in R.CLASS_NAME:
        return R.CLASS_NAME[table]
    words = table.split("_")
    last = words[-1]
    if last.endswith("ies"):
        last = last[:-3] + "y"
    elif last.endswith("sses"):
        last = last[:-2]
    elif last.endswith("s") and not last.endswith("ss"):
        last = last[:-1]
    return "".join(w.capitalize() for w in [*words[:-1], last])


def model_ref(table: str) -> str:
    return f"{R.APP_OF[table]}.{class_name(table)}"


def default_literal(col: dict, kind: str, table: str = "", name: str = ""):
    d = col["default"]
    if d is None or "CURRENT_TIMESTAMP" in str(d).upper():
        return None
    if kind == "bool":
        return str(str(d).strip("'") in ("1", "true"))
    if kind == "int":
        return str(int(float(d))) if re.fullmatch(r"-?\d+(\.0+)?", str(d)) else None
    if kind == "float":
        return str(float(d))
    if kind == "decimal":
        return f'Decimal("{d}")'
    if kind == "str":
        return repr(R.ENUM_VALUE_RENAMES.get((table, name), {}).get(str(d), str(d)))
    return None


def plain_field(table: str, col: dict) -> tuple[str, str]:
    """(django field expression without null/default, kind used for the default literal)."""
    name, typ, ct = col["name"], col["type"], col["column_type"]
    fix = R.TYPE_FIXES.get((table, name))
    if fix:
        if fix == "date":
            return "models.DateField(", "none"
        if fix == "datetime":
            return "models.DateTimeField(", "none"
        if fix == "time":
            return "models.TimeField(", "none"
        digits, places = fix.split(":")[1].split(",")
        return f"models.DecimalField(max_digits={digits}, decimal_places={places}, ", "none"
    if typ == "enum":
        renames = R.ENUM_VALUE_RENAMES.get((table, name), {})
        values = [renames.get(v, v) for v in (v.replace("''", "'") for v in col["enum"])]
        if tuple(values) in BOOL_ENUMS:
            return "models.BooleanField(", "bool"
        choices = ", ".join(repr((v, v)) for v in values)
        return f"models.CharField(max_length={max(len(v) for v in values)}, choices=[{choices}], ", "str"
    if typ == "tinyint":
        non_bool = (table, name) in R.FORCE_SMALL_INT or (
            col.get("max") is not None and (col["max"] > 1 or col["min"] < 0)
        )
        if not non_bool and ct.startswith("tinyint(1)"):
            return "models.BooleanField(", "bool"
        return "models.SmallIntegerField(", "int"
    if typ in ("smallint", "mediumint"):
        return "models.SmallIntegerField(", "int"
    if typ == "int":
        return ("models.PositiveIntegerField(" if col["unsigned"] else "models.IntegerField("), "int"
    if typ == "bigint":
        return ("models.PositiveBigIntegerField(" if col["unsigned"] else "models.BigIntegerField("), "int"
    if typ in ("double", "float", "decimal"):
        if col["scale"] not in (None, 0) or typ == "decimal":
            digits = max(col["precision"] or 0, 12)  # money columns: room above the legacy double(8,2)
            return f"models.DecimalField(max_digits={digits}, decimal_places={col['scale'] or 0}, ", "decimal"
        return "models.FloatField(", "float"
    if typ in ("varchar", "char"):
        return f"models.CharField(max_length={col['max_length']}, ", "str"
    if typ in ("text", "longtext", "mediumtext", "tinytext"):
        return "models.TextField(", "str"
    if typ == "json":
        return "models.JSONField(", "none"
    if typ in ("datetime", "timestamp"):
        return "models.DateTimeField(", "none"
    if typ == "date":
        return "models.DateField(", "none"
    if typ == "time":
        return "models.TimeField(", "none"
    raise ValueError(f"unmapped type {typ} for {table}.{name}")


def build_table(table: str) -> str:
    info = SCHEMA[table]
    cols = [c for c in info["columns"] if (table, c["name"]) not in R.OMIT_COLUMNS]
    rels = {c["name"]: RELATIONS[(table, c["name"])] for c in cols if (table, c["name"]) in RELATIONS}
    names = {c["name"] for c in cols}

    # attribute name per column (a FK drops its `_id`; clashes with another column get `_ref`)
    attr: dict[str, str] = {}
    for c in cols:
        n = c["name"]
        if n in rels:
            base = n[:-3] if n.endswith("_id") else n
            attr[n] = base + "_ref" if base in names and base != n else base
        else:
            attr[n] = n
    fk_targets = Counter(rels[n][0] for n in rels)

    index_unique, index_plain = {}, set()
    multi_unique, multi_plain = [], []
    for iname, idx in info["indexes"].items():
        cs = [x for x in idx["columns"] if x in attr]
        if iname == "PRIMARY" or not cs:
            continue
        if len(cs) == 1:
            (index_unique.__setitem__(cs[0], True) if idx["unique"] else index_plain.add(cs[0]))
        else:
            (multi_unique if idx["unique"] else multi_plain).append([attr[x] for x in cs])

    pk_cols = [c["name"] for c in cols if c["key"] == "PRI"]
    surrogate = not (len(pk_cols) == 1 and next(c for c in cols if c["name"] == pk_cols[0])["auto_increment"])
    lines = []
    if surrogate:
        lines.append("    id = models.AutoField(primary_key=True)")
        if len(pk_cols) > 1:
            multi_unique.append([attr[x] for x in pk_cols])

    uses_decimal = False
    for c in cols:
        n = c["name"]
        if c["key"] == "PRI" and not surrogate:
            kind = "models.BigAutoField(" if c["type"] == "bigint" else "models.AutoField("
            lines.append(f"    {attr[n]} = {kind}primary_key=True)")
            continue
        review = R.NEEDS_REVIEW.get((table, n))
        comment = f"  # NEEDS REVIEW: {review}" if review else ""
        if n in rels:
            to, policy, zero = rels[n]
            # A NOT NULL column whose default is 0 used 0 to mean "none" (e.g. categories.parent_id = a top category).
            zero_default = c["default"] in ("0", 0)
            nullable = c["nullable"] or zero or zero_default or policy == "null" or n in R.FORCE_NULLABLE_FK
            cascade = "CASCADE" if table in R.CASCADE_TABLES else "PROTECT"
            opts = [f'"{model_ref(to)}"', f"on_delete=models.{cascade}"]
            if (table, n) in R.RELATED_NAME:
                opts.append(f'related_name="{R.RELATED_NAME[(table, n)]}"')
            elif fk_targets[to] > 1:
                opts.append(f'related_name="{table}_{attr[n]}"')
            if attr[n] + ("_id" if True else "") != n:
                opts.append(f'db_column="{n}"')
            if nullable:
                opts += ["null=True", "blank=True"]
            if n in index_unique:
                opts.append("unique=True")
            lines.append(f"    {attr[n]} = models.ForeignKey({', '.join(opts)}){comment}")
            continue
        field, kind = plain_field(table, c)
        opts = []
        nullable = c["nullable"] or (table, n) in R.TYPE_FIXES or (table, n) in R.NULLABLE_COLUMNS
        if nullable:
            opts += ["null=True", "blank=True"]
        default = default_literal(c, kind, table, n) if not nullable else None
        if default is None and c["default"] is not None and not nullable and kind != "none":
            default = default_literal(c, kind, table, n)
        if default is not None:
            opts.append(f"default={default}")
            uses_decimal |= default.startswith("Decimal(")
        if n in index_unique:
            opts.append("unique=True")
        elif n in index_plain:
            opts.append("db_index=True")
        if attr[n] != n:
            opts.append(f'db_column="{n}"')
        lines.append(f"    {attr[n]} = {field}{', '.join(opts)}){comment}")

    meta = [f'        db_table = "{table}"']
    cons = [
        f'models.UniqueConstraint(fields={f!r}, name="uniq_{table[:30]}_{i}")' for i, f in enumerate(multi_unique, 1)
    ]
    if cons:
        meta.append("        constraints = [" + ", ".join(cons) + "]")
    if multi_plain:
        meta.append("        indexes = [" + ", ".join(f"models.Index(fields={f!r})" for f in multi_plain) + "]")

    bases = "AbstractBaseUser" if table == R.USER_MODEL_TABLE else "models.Model"
    body = [f"class {class_name(table)}({bases}):", *lines]
    body.append(R.EXTRA_CLASS_BODY.get(table, "").rstrip("\n")) if R.EXTRA_CLASS_BODY.get(table) else None
    body += ["", "    class Meta:", *meta, ""]
    code = "\n".join(x for x in body if x is not None)
    return code + ("\n" + R.EXTRA_MODELS[table] if table in R.EXTRA_MODELS else ""), uses_decimal


def main() -> None:
    by_app: dict[str, list[str]] = defaultdict(list)
    for t, app in R.APP_OF.items():
        by_app[app].append(t)
    for app, tables in sorted(by_app.items()):
        out = APPS_DIR / app
        out.mkdir(parents=True, exist_ok=True)
        (out / "__init__.py").touch()
        (out / "apps.py").write_text(
            f'from django.apps import AppConfig\n\n\nclass {app.capitalize()}Config(AppConfig):\n    name = "apps.{app}"\n    label = "{app}"\n'
        )
        blocks, dec = [], False
        for t in sorted(tables):
            code, d = build_table(t)
            blocks.append(code)
            dec |= d
        header = [
            '"""GENERATED by tools/legacy_schema/generate_models.py. Do not edit: change registry.py and re-run."""',
            "",
        ]
        if dec:
            header += ["from decimal import Decimal", ""]
        header += ["from django.db import models"]
        if "AbstractBaseUser" in "\n".join(blocks):
            header += [
                "from django.contrib.auth.models import AbstractBaseUser",
                "from .managers import UserManager",
            ]
        (out / "models.py").write_text("\n".join(header) + "\n\n\n" + "\n\n".join(blocks) + "\n")
    print(f"{sum(len(v) for v in by_app.values())} models in {len(by_app)} apps -> {APPS_DIR}")


if __name__ == "__main__":
    main()
