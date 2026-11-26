"""Loads the legacy schema description that tools/legacy_schema generated the models from."""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

TOOLS = Path(settings.BASE_DIR) / "tools" / "legacy_schema"


@dataclass(frozen=True)
class Spec:
    registry: object
    relations: dict
    schema: dict  # table -> {"columns": [...], "indexes": ..., "fks": ...}

    @property
    def kept(self) -> list[str]:
        return sorted(self.registry.APP_OF)


def load_spec() -> Spec:
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    import registry
    import relations

    schema = json.loads((TOOLS / "legacy_schema.json").read_text())["tables"]
    return Spec(registry, relations.RELATIONS, schema)
