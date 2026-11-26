"""Reads the STRUCTURE of the legacy MySQL database into legacy_schema.json.

Only column definitions, indexes, foreign keys and, for tinyint columns, the min/max value (to tell
real booleans from small enums). No row data is read or stored, so the JSON is safe to commit.

    LEGACY_MYSQL_URL=mysql://user:password@127.0.0.1:3306/pantheia python tools/legacy_schema/extract_schema.py
"""

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlparse

import pymysql

OUT = Path(__file__).with_name("legacy_schema.json")


def connect():
    url = urlparse(os.environ["LEGACY_MYSQL_URL"])
    return pymysql.connect(
        host=url.hostname, port=url.port or 3306, user=unquote(url.username or ""),
        password=unquote(url.password or ""), database=url.path.lstrip("/"), cursorclass=pymysql.cursors.DictCursor,
    )  # fmt: skip


def main() -> None:
    db = connect()
    with db.cursor() as cur:
        cur.execute("SELECT DATABASE() AS d")
        name = cur.fetchone()["d"]
        cur.execute(
            "SELECT table_name t, column_name c, ordinal_position pos, data_type dt, column_type ct, is_nullable nl,"
            " column_default df, extra ex, column_key ck, character_maximum_length ml, numeric_precision np,"
            " numeric_scale ns FROM information_schema.columns WHERE table_schema=%s ORDER BY table_name, ordinal_position",
            (name,),
        )
        columns = cur.fetchall()
        cur.execute(
            "SELECT table_name t, index_name i, non_unique nu, seq_in_index s, column_name c"
            " FROM information_schema.statistics WHERE table_schema=%s ORDER BY table_name, index_name, seq_in_index",
            (name,),
        )
        index_rows = cur.fetchall()
        cur.execute(
            "SELECT table_name t, column_name c, referenced_table_name rt, referenced_column_name rc"
            " FROM information_schema.key_column_usage WHERE table_schema=%s AND referenced_table_name IS NOT NULL",
            (name,),
        )
        fks = cur.fetchall()

        tables: dict[str, dict] = defaultdict(lambda: {"columns": [], "indexes": {}, "fks": []})
        for r in columns:
            enum = re.findall(r"'((?:[^']|'')*)'", r["ct"]) if r["dt"] == "enum" else None
            col = {
                "name": r["c"], "type": r["dt"], "column_type": r["ct"], "nullable": r["nl"] == "YES",
                "default": r["df"], "auto_increment": "auto_increment" in (r["ex"] or ""), "key": r["ck"],
                "max_length": r["ml"], "precision": r["np"], "scale": r["ns"],
                "unsigned": "unsigned" in r["ct"], "enum": enum,
            }  # fmt: skip
            if r["dt"] == "tinyint":  # real boolean, or a small enum stored as tinyint(1)?
                # Identifiers come from information_schema (not user input) and cannot be bound as parameters.
                cur.execute(f"SELECT MIN(`{r['c']}`) lo, MAX(`{r['c']}`) hi FROM `{r['t']}`")  # noqa: S608
                lo_hi = cur.fetchone()
                col["min"], col["max"] = lo_hi["lo"], lo_hi["hi"]
            tables[r["t"]]["columns"].append(col)
        for r in index_rows:
            idx = tables[r["t"]]["indexes"].setdefault(r["i"], {"unique": not r["nu"], "columns": []})
            idx["columns"].append(r["c"])
        for r in fks:
            tables[r["t"]]["fks"].append({"column": r["c"], "to": r["rt"], "to_column": r["rc"]})

    OUT.write_text(json.dumps({"database": name, "tables": tables}, indent=1, sort_keys=True, default=str) + "\n")
    print(f"{len(tables)} tables, {sum(len(t['columns']) for t in tables.values())} columns -> {OUT.name}")


if __name__ == "__main__":
    sys.exit(main())
