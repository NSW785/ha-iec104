"""YAML/CSV import and export of the data point list.

Files live under the Home Assistant configuration directory. The format
follows the file extension: ``.yaml``/``.yml`` or ``.csv``. In CSV, empty
cells mean "default" and ``service_data`` is a JSON object.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
from collections.abc import Iterable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.core import HomeAssistant

from .datapoints import Datapoint, datapoint_to_dict, validate_datapoints

COLUMNS = [f.name for f in fields(Datapoint)]


class MappingError(Exception):
    """Import failed; ``errors`` holds one message per problem."""

    def __init__(self, errors: list[str]) -> None:
        """Store the errors."""
        super().__init__("; ".join(errors[:10]))
        self.errors = errors


def _format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        return "yaml"
    if suffix == ".csv":
        return "csv"
    raise MappingError([f"unsupported file type {suffix!r}, use .yaml or .csv"])


def dumps(points: list[Datapoint], fmt: str) -> str:
    """Serialize points as ``yaml`` or ``csv``."""
    rows = [datapoint_to_dict(dp) for dp in sorted(points, key=lambda d: d.ioa)]
    if fmt == "yaml":
        return str(
            yaml.safe_dump({"datapoints": rows}, sort_keys=False, allow_unicode=True)
        )
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        if "service_data" in row:
            row["service_data"] = json.dumps(row["service_data"])
        writer.writerow(row)
    return out.getvalue()


def loads(text: str, fmt: str) -> list[dict[str, Any]]:
    """Parse ``yaml`` or ``csv`` text into raw rows (not yet validated).

    Raises:
        MappingError: if the file structure is invalid.

    """
    if fmt == "yaml":
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as err:
            raise MappingError([f"invalid YAML: {err}"]) from None
        if isinstance(data, dict):
            data = data.get("datapoints")
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise MappingError(["YAML must contain a list 'datapoints' of mappings"])
        return data
    rows: list[dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO(text))
    for line in reader:
        row: dict[str, Any] = {
            k: v for k, v in line.items() if k and v not in ("", None)
        }
        if isinstance(row.get("service_data"), str):
            # On invalid JSON the schema reports "expected dict".
            with contextlib.suppress(json.JSONDecodeError):
                row["service_data"] = json.loads(row["service_data"])
        rows.append(row)
    return rows


def resolve_path(hass: HomeAssistant, path: str) -> Path:
    """Resolve a path relative to /config; it must stay inside /config.

    Raises:
        MappingError: if the path leaves the configuration directory.

    """
    config_dir = Path(hass.config.config_dir).resolve()
    resolved = (config_dir / path).resolve()
    if not resolved.is_relative_to(config_dir):
        raise MappingError([f"{path} is outside the configuration directory"])
    return resolved


async def async_import(hass: HomeAssistant, path: str) -> list[Datapoint]:
    """Read and validate a file; nothing is returned if any row is invalid.

    Raises:
        MappingError: with the full validation report.

    """
    file = resolve_path(hass, path)
    fmt = _format(file)
    try:
        text = await hass.async_add_executor_job(file.read_text, "utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise MappingError([f"cannot read {path}: {err}"]) from None
    return parse(text, fmt)


async def async_import_upload(hass: HomeAssistant, file_id: str) -> list[Datapoint]:
    """Read and validate a file uploaded with a file selector.

    The upload is deleted afterwards.

    Raises:
        MappingError: with the full validation report.

    """

    def read() -> tuple[Path, str]:
        with process_uploaded_file(hass, file_id) as file:
            return file, file.read_text("utf-8")

    try:
        file, text = await hass.async_add_executor_job(read)
    except (ValueError, OSError) as err:  # also UnicodeDecodeError
        raise MappingError([f"cannot read the uploaded file: {err}"]) from None
    return parse(text, _format(file))


def parse(text: str, fmt: str) -> list[Datapoint]:
    """Parse and validate ``yaml`` or ``csv`` text.

    Raises:
        MappingError: with the full validation report.

    """
    points, errors = validate_datapoints(loads(text, fmt))
    if errors:
        raise MappingError(errors)
    return points


@dataclass(frozen=True, slots=True)
class ImportPlan:
    """Result of an import before it is stored."""

    points: list[Datapoint]
    added: list[Datapoint]
    changed: list[Datapoint]
    removed: list[Datapoint]


def plan_import(
    current: Iterable[Datapoint], imported: Iterable[Datapoint], *, replace: bool
) -> ImportPlan:
    """Combine the stored and imported points and list the differences.

    ``replace`` False merges by IOA (imported points win).

    Raises:
        MappingError: if the merged list is invalid.

    """
    old = {dp.ioa: dp for dp in current}
    new = {dp.ioa: dp for dp in imported}
    if not replace:
        new = old | new
        valid, errors = validate_datapoints(
            datapoint_to_dict(dp) for dp in new.values()
        )
        if errors:
            raise MappingError(errors)
        new = {dp.ioa: dp for dp in valid}
    return ImportPlan(
        points=sorted(new.values(), key=lambda dp: dp.ioa),
        added=[dp for ioa, dp in sorted(new.items()) if ioa not in old],
        changed=[
            dp for ioa, dp in sorted(new.items()) if ioa in old and old[ioa] != dp
        ],
        removed=[dp for ioa, dp in sorted(old.items()) if ioa not in new],
    )


async def async_export(hass: HomeAssistant, path: str, points: list[Datapoint]) -> Path:
    """Write points to a file and return its absolute path.

    Raises:
        MappingError: if the path or format is invalid or writing fails.

    """
    file = resolve_path(hass, path)
    text = dumps(points, _format(file))

    def write() -> None:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")

    try:
        await hass.async_add_executor_job(write)
    except OSError as err:
        raise MappingError([f"cannot write {path}: {err}"]) from None
    return file
