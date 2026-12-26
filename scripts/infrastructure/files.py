from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic import TypeAdapter


def load_json(path: str | Path, default: Any = None) -> Any:
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return default if default is not None else {}


def load_model[T](path: str | Path, adapter: TypeAdapter[T]) -> T:
    data = load_json(path)
    adapter.validate_python(data)
    return data


def save_json(path: str | Path, data: Any, *, compact_items: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            if compact_items and isinstance(data, list) and data:
                file.write("[\n")
                file.write(",\n".join(json.dumps(item, separators=(",", ":"), ensure_ascii=False) for item in data))
                file.write("\n]\n")
            else:
                json.dump(data, file, indent=2, ensure_ascii=False)
                file.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
