from collections import defaultdict


def load_order(tables: list[str], edges: list[tuple[str, str]]) -> list[str]:
    """Parents before children. `edges` are (child, parent). Self references are ignored.

    Done as a depth-first walk, so only the edge that closes a cycle is skipped (users and subscriptions point
    at each other). The database defers foreign key checks to the end of the import, so the order only
    matters for spotting orphans.
    """
    known = set(tables)
    parents: dict[str, set[str]] = defaultdict(set)
    for child, parent in edges:
        if child != parent and child in known and parent in known:
            parents[child].add(parent)

    done: list[str] = []
    seen: set[str] = set()
    visiting: set[str] = set()

    def visit(table: str) -> None:
        if table in seen or table in visiting:
            return
        visiting.add(table)
        for parent in sorted(parents[table]):
            visit(parent)
        visiting.discard(table)
        seen.add(table)
        done.append(table)

    for table in sorted(known):
        visit(table)
    return done
