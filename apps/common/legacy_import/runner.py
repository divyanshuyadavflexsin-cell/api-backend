"""Copies the legacy data into the new PostgreSQL schema.

The rules (what is dropped, nulled or converted, and why) are in docs/backend/schema/DATA-QUALITY.md.
This module only applies them. It never writes to the legacy database. The caller wraps it in one
transaction, so a failure leaves PostgreSQL untouched.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from django.apps import apps
from django.core.management.color import no_style
from django.db import connection, models
from django.db.models import Count, Q, Sum
from django.db.models.functions import Length

from . import converters as cv
from .ordering import load_order
from .sources import LegacySource
from .spec import Spec

DROP = object()  # sentinel: this row is not copied
INT_FIELDS = (
    models.IntegerField,
    models.SmallIntegerField,
    models.BigIntegerField,
)  # Positive* are subclasses
TEXT_FIELDS = (models.CharField, models.TextField)
ZERO_DATES = ("0000-00-00", "0000-00-00 00:00:00")


@dataclass
class TableReport:
    table: str
    legacy_rows: int = 0
    loaded: int = 0
    dropped_ids: list = field(default_factory=list)  # child rows of deleted parents
    nulled: Counter = field(default_factory=Counter)  # references set to NULL
    unparsed: Counter = field(default_factory=Counter)  # values that could not be converted
    mismatches: list = field(default_factory=list)  # verification differences


@dataclass
class ImportReport:
    tables: dict[str, TableReport] = field(default_factory=dict)
    links: dict[str, dict] = field(default_factory=dict)  # the two relationship tables
    problems: list[str] = field(default_factory=list)  # anything that makes the import unusable

    @property
    def ok(self) -> bool:
        return not self.problems and not any(t.mismatches for t in self.tables.values())


class Importer:
    def __init__(self, source: LegacySource, spec: Spec) -> None:
        self.source, self.spec = source, spec
        self.models = {m._meta.db_table: m for m in apps.get_models() if m._meta.db_table in spec.registry.APP_OF}
        self.report = ImportReport()
        self._legacy_ids: dict[str, set] = {}
        self._kept: dict[str, set] = {}
        self._country_names: dict[str, int] = {}
        self._late_checks: list[tuple[str, str]] = []

    # ------------------------------------------------------------------ main
    def run(self) -> ImportReport:
        for table in self.spec.kept:
            self.report.tables[table] = TableReport(table)
            if "id" in {f.column for f in self.models[table]._meta.concrete_fields} and self._has_legacy_id(table):
                self._legacy_ids[table] = {r["id"] for r in self.source.rows(table)}
        self._country_names = {
            str(r["name"]).strip().lower(): r["id"] for r in self.source.rows("countries") if r.get("name")
        }
        edges = [(t, rel[0]) for (t, _c), rel in self.spec.relations.items()]
        for table in load_order(self.spec.kept, edges):
            self._load_table(table)
            if self.report.problems:  # stop at the first table the data cannot be fitted into, and say why
                return self.report
        self._load_links()
        self._fix_late_references()
        self._reset_sequences()
        with connection.cursor() as cur:
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # check every foreign key now, inside the transaction
        for table in self.spec.kept:
            self._verify(table)
        return self.report

    def _has_legacy_id(self, table: str) -> bool:
        return any(c["name"] == "id" for c in self.spec.schema[table]["columns"])

    # ------------------------------------------------------------- one table
    def _load_table(self, table: str) -> None:
        rep, model = self.report.tables[table], self.models[table]
        fields = list(model._meta.concrete_fields)
        objs, kept = [], set()
        for index, row in enumerate(self.source.rows(table)):
            rep.legacy_rows += 1
            values, drop = {}, False
            for f in fields:
                if f.column not in row:  # surrogate id, last_login ...: not in the legacy table
                    continue
                value = self._convert(f, table, row[f.column], rep)
                if value is DROP:
                    drop = True
                    break
                if value is None and not f.null:
                    if f.has_default():
                        value = f.get_default()
                    else:
                        self.report.problems.append(
                            f"{table}.{f.column}: NULL in a required column (row {row.get('id', index)})"
                        )
                values[f.attname] = value
            if drop:
                rep.dropped_ids.append(row.get("id", index))
                continue
            objs.append(model(**values))
            if "id" in row:
                kept.add(row["id"])
        self._detach_dangling_self_references(table, model, objs, kept, rep)
        if self.report.problems:  # do not even try to insert: report what cannot be fitted
            return
        model.objects.bulk_create(objs, batch_size=1000)
        rep.loaded = len(objs)
        self._kept[table] = kept

    def _detach_dangling_self_references(self, table, model, objs, kept, rep) -> None:
        """A row can point at another row of the same table that was dropped in this very load."""
        for (t, col), (target, _policy, _zero) in self.spec.relations.items():
            if t == table and target == table:
                f = next(f for f in model._meta.concrete_fields if f.column == col)
                for obj in objs:
                    value = getattr(obj, f.attname)
                    if value is not None and value not in kept:
                        setattr(obj, f.attname, None)
                        rep.nulled[f"{col}: points to a dropped row"] += 1

    # ----------------------------------------------------------- one value
    def _valid_ids(self, target: str, current: str) -> set:
        if target in self._kept:
            return self._kept[target]
        if target != current:
            self._late_checks.append((current, target))  # target not loaded yet (cycle): re-checked at the end
        return self._legacy_ids.get(target, set())

    def _convert(self, f, table: str, raw, rep: TableReport):
        reg = self.spec.registry
        col = f.column
        relation = self.spec.relations.get((table, col))
        if relation is not None:
            return self._convert_reference(f, table, raw, relation, rep)

        fix = reg.TYPE_FIXES.get((table, col))
        if fix == "decimal:12,2":
            value = cv.parse_delivery_fee(raw)
        elif fix == "date" or isinstance(f, models.DateField) and not isinstance(f, models.DateTimeField):
            value = cv.parse_date(raw)
        elif fix == "datetime" or isinstance(f, models.DateTimeField):
            value = cv.parse_datetime(raw)
        elif fix == "time" or isinstance(f, models.TimeField):
            value = cv.parse_time(raw)
        elif isinstance(f, models.BooleanField):
            flag = cv.to_bool(raw)
            if flag is None and raw is not None:
                rep.unparsed[f"{col}: invalid value (empty enum), set to NULL"] += 1
            return flag
        elif isinstance(f, models.DecimalField):
            value = cv.parse_decimal(raw, f.decimal_places)
        elif isinstance(f, models.FloatField):
            return None if raw is None else float(raw)
        elif isinstance(f, models.JSONField):
            return self._json(raw, col, rep)
        elif isinstance(f, INT_FIELDS) or isinstance(f, models.AutoField):
            return None if raw is None else int(raw)
        elif isinstance(f, TEXT_FIELDS):
            if raw is None:
                return None
            text = str(raw)
            clean = cv.strip_nul(text)
            if clean != text:
                rep.unparsed[f"{col}: NUL characters removed"] += 1
            # an enum value the new database spells differently (users.user_type: legacy "supplier" is now "vendor")
            return reg.ENUM_VALUE_RENAMES.get((table, col), {}).get(clean, clean)
        else:
            return raw

        # date, time and money columns: a value that was there but could not be used is counted
        if value is None and raw is not None and str(raw).strip() != "":
            reason = "zero date" if str(raw).strip() in ZERO_DATES else "unreadable, set to NULL"
            rep.unparsed[f"{col}: {reason}"] += 1
        return value

    def _convert_reference(self, f, table: str, raw, relation, rep: TableReport):
        target, policy, _zero = relation
        col = f.column
        if raw is None or str(raw).strip() == "":
            return None
        if target == "countries":
            value = cv.parse_country(raw, self._country_names)
        else:
            value = int(raw) if str(raw).strip().lstrip("-").isdigit() else None
        if value in (None, 0):  # 0 meant "no value"
            if value is None and str(raw).strip() != "0":
                rep.unparsed[f"{col}: not a usable id, set to NULL"] += 1
            return None
        if value in self._valid_ids(target, table):
            return value
        if policy == "drop_row" or (policy is None and not f.null):
            return DROP
        rep.nulled[f"{col}: points to a deleted row"] += 1
        return None

    @staticmethod
    def _json(raw, col: str, rep: TableReport):
        if raw is None or not isinstance(raw, str | bytes):
            return raw
        try:
            return json.loads(raw)
        except ValueError:
            rep.unparsed[f"{col}: invalid JSON, set to NULL"] += 1
            return None

    # --------------------------------------------------- relationship tables
    def _load_links(self) -> None:
        stores, users = self._kept.get("stores", set()), self._kept.get("users", set())
        from_store, from_staff, junk, unknown = set(), set(), 0, 0
        for row in self.source.rows("stores"):
            ids, bad = cv.parse_id_list(row["staff_id"])
            junk += bad
            for user_id in ids:
                if row["id"] in stores and user_id in users:
                    from_store.add((row["id"], user_id))
                else:
                    unknown += 1
        for row in self.source.rows("staff_members"):
            ids, bad = cv.parse_id_list(row["store_id"])
            junk += bad
            for store_id in ids:
                if store_id in stores and row["user_id"] in users:
                    from_staff.add((store_id, row["user_id"]))
                else:
                    unknown += 1
        both = from_store & from_staff
        union = sorted(from_store | from_staff)
        store_staff = apps.get_model("vendors", "StoreStaff")
        store_staff.objects.bulk_create([store_staff(store_id=s, user_id=u) for s, u in union])
        self.report.links["store_staff"] = {
            "from the store side (stores.staff_id)": len(from_store),
            "from the staff side (staff_members.store_id)": len(from_staff),
            "in both": len(both),
            "only on the store side": len(from_store - both),
            "only on the staff side": len(from_staff - both),
            "loaded (the union of both)": len(union),
            "ids not usable (words, unknown or dropped ids)": junk + unknown,
        }

        categories, attributes = self._kept.get("categories", set()), self._kept.get("attributes", set())
        pairs, junk, unknown = set(), 0, 0
        for row in self.source.rows("categories"):
            ids, bad = cv.parse_id_list(row["attribute_id"])
            junk += bad
            for attribute_id in ids:
                if row["id"] in categories and attribute_id in attributes:
                    pairs.add((row["id"], attribute_id))
                else:
                    unknown += 1
        link = apps.get_model("catalog", "CategoryAttribute")
        link.objects.bulk_create([link(category_id=c, attribute_id=a) for c, a in sorted(pairs)])
        self.report.links["category_attributes"] = {
            "loaded": len(pairs),
            "ids not usable (words, unknown or dropped ids)": junk + unknown,
        }

    def _fix_late_references(self) -> None:
        """References into a table that was loaded later (users and subscriptions point at each other)."""
        for table, target in sorted(set(self._late_checks)):
            model, target_model = self.models[table], self.models[target]
            for (t, col), (tg, _policy, _zero) in self.spec.relations.items():
                if t != table or tg != target:
                    continue
                f = next(f for f in model._meta.concrete_fields if f.column == col)
                bad = model.objects.filter(**{f"{f.name}__isnull": False}).exclude(
                    **{f"{f.name}__in": target_model.objects.values("pk")}
                )
                if f.null:
                    count = bad.update(**{f.name: None})
                    if count:
                        self.report.tables[table].nulled[f"{col}: points to a dropped row"] += count
                elif bad.exists():
                    self.report.problems.append(f"{table}.{col} points to rows that were dropped")

    def _reset_sequences(self) -> None:
        """Rows were inserted with their original ids, so the id counters must continue after the highest one."""
        extra = [apps.get_model("vendors", "StoreStaff"), apps.get_model("catalog", "CategoryAttribute")]
        with connection.cursor() as cur:
            for statement in connection.ops.sequence_reset_sql(no_style(), [*self.models.values(), *extra]):
                cur.execute(statement)

    # ----------------------------------------------------------- verification
    def _verify(self, table: str) -> None:
        """Compares totals recomputed from the raw legacy rows with totals read back from PostgreSQL."""
        rep, model, reg = self.report.tables[table], self.models[table], self.spec.registry
        dropped = set(rep.dropped_ids)
        checks: list[tuple[str, str, str]] = []  # (column, kind, name)
        for f in model._meta.concrete_fields:
            if f.is_relation or (table, f.column) in reg.TYPE_FIXES or f.column not in self._legacy_cols(table):
                continue
            if f.primary_key:
                checks.append((f.column, "sum", f.name))
            elif isinstance(f, models.BooleanField):
                checks += [(f.column, "true", f.name), (f.column, "nonnull", f.name)]
            elif isinstance(f, models.DecimalField | models.FloatField):
                checks += [(f.column, "dec", f.name), (f.column, "nonnull", f.name)]
            elif isinstance(f, INT_FIELDS):
                checks += [(f.column, "sum", f.name), (f.column, "nonnull", f.name)]
            elif isinstance(f, TEXT_FIELDS):
                checks += [(f.column, "len", f.name), (f.column, "nonnull", f.name)]
            else:
                checks.append((f.column, "nonnull", f.name))

        columns = {f.column: f for f in model._meta.concrete_fields}
        expected: dict[tuple[str, str], Decimal | int] = {}
        rows = 0
        for index, row in enumerate(self.source.rows(table)):
            if row.get("id", index) in dropped:
                continue
            rows += 1
            for col, kind, _name in checks:
                raw = row[col]
                key = (col, kind)
                if kind == "nonnull":
                    expected[key] = expected.get(key, 0) + (1 if self._usable(columns[col], raw) else 0)
                elif raw is None:
                    expected.setdefault(key, 0)
                elif kind == "true":
                    expected[key] = expected.get(key, 0) + (1 if str(raw) in ("1", "True") else 0)
                elif kind == "len":
                    text = cv.strip_nul(str(raw))
                    text = self.spec.registry.ENUM_VALUE_RENAMES.get((table, col), {}).get(
                        text, text
                    )  # as it is stored
                    expected[key] = expected.get(key, 0) + len(text)
                else:
                    expected[key] = expected.get(key, 0) + Decimal(str(raw))

        names = {(col, kind): f"c{i}" for i, (col, kind, _n) in enumerate(checks)}
        exprs = {}
        for col, kind, name in checks:
            alias = names[(col, kind)]
            exprs[alias] = {
                "nonnull": Count(name),
                "true": Count("pk", filter=Q(**{name: True})),
                "sum": Sum(name),
                "dec": Sum(name),
                "len": Sum(Length(name)),
            }[kind]
        got = model.objects.aggregate(rows=Count("pk"), **exprs) if exprs else {"rows": model.objects.count()}
        if got["rows"] != rows:
            rep.mismatches.append(f"row count: legacy {rows}, PostgreSQL {got['rows']}")
        for (col, kind), alias in names.items():
            want, have = Decimal(expected.get((col, kind), 0)), Decimal(got[alias] or 0)
            tolerance = Decimal("0.01") * max(rows, 1) if kind == "dec" else Decimal(0)
            if abs(want - have) > tolerance:
                rep.mismatches.append(f"{col} ({kind}): legacy {want}, PostgreSQL {have}")

    @staticmethod
    def _usable(f, raw) -> bool:
        """Would this legacy value be stored as non-NULL? Zero dates and empty enums become NULL on purpose."""
        if raw is None:
            return False
        if isinstance(f, models.BooleanField):
            return cv.to_bool(raw) is not None
        if isinstance(f, models.DateTimeField):
            return cv.parse_datetime(raw) is not None
        if isinstance(f, models.DateField):
            return cv.parse_date(raw) is not None
        if isinstance(f, models.TimeField):
            return cv.parse_time(raw) is not None
        return True

    def _legacy_cols(self, table: str) -> set[str]:
        return {c["name"] for c in self.spec.schema[table]["columns"]}
