from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable

from domain.can_frame import DecodedFrame, RawCanFrame


BUS_LOG_HEADERS = [
    "Time",
    "Dir",
    "Prio",
    "Msg Type",
    "Subtype",
    "Sub Label",
    "Cmd",
    "Cmd Label",
    "Cmd Group",
    "Err",
    "Err Label",
    "Src",
    "Dst",
    "Rsv",
    "CAN ID",
    "DLC",
    "Data",
    "Decoded",
]


@dataclass(frozen=True)
class BusLogEntry:
    raw: RawCanFrame
    decoded: DecodedFrame


class BusLog:
    def __init__(self, max_entries: int = 10_000):
        self.max_entries = max_entries
        self._entries: list[BusLogEntry] = []

    @property
    def entries(self) -> tuple[BusLogEntry, ...]:
        return tuple(self._entries)

    def append(self, raw: RawCanFrame, decoded: DecodedFrame) -> BusLogEntry:
        entry = BusLogEntry(raw=raw, decoded=decoded)
        self._entries.append(entry)
        if len(self._entries) > self.max_entries:
            del self._entries[0 : len(self._entries) - self.max_entries]
        return entry

    def clear(self) -> None:
        self._entries.clear()

    def extend(self, entries: Iterable[BusLogEntry]) -> None:
        for entry in entries:
            self.append(entry.raw, entry.decoded)

    def export_markdown(self, path: str | Path, metadata: dict | None = None) -> None:
        target = Path(path)
        lines = [
            "# CAN Bus Log",
            "",
            *_metadata_markdown(metadata),
            "| " + " | ".join(BUS_LOG_HEADERS) + " |",
            "| " + " | ".join(":--" for _ in BUS_LOG_HEADERS) + " |",
        ]
        for entry in self._entries:
            values = row_values(entry)
            values[14] = f"`{values[14]}`"
            values[16] = f"`{values[16]}`"
            lines.append("| " + " | ".join(_md_cell(value) for value in values) + " |")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def export_json(self, path: str | Path, metadata: dict | None = None) -> None:
        target = Path(path)
        payload = {
            "metadata": metadata or {},
            "headers": BUS_LOG_HEADERS,
            "entries": [entry_to_dict(entry) for entry in self._entries],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def row_values(entry: BusLogEntry) -> list[str]:
    raw = entry.raw
    decoded = entry.decoded
    return [
        f"{raw.timestamp:.6f}",
        raw.direction.value,
        decoded.priority_text,
        decoded.frame_type,
        decoded.subtype_text,
        decoded.subtype_label,
        decoded.command_code_text,
        decoded.command_label,
        decoded.command_group,
        decoded.error_code_text,
        decoded.error_label,
        decoded.src_text,
        decoded.dst_text,
        decoded.reserved_text,
        f"0x{raw.arbitration_id:08X}",
        str(raw.dlc),
        raw.data_hex,
        decoded.description,
    ]


def entry_to_dict(entry: BusLogEntry) -> dict:
    raw = entry.raw
    decoded = entry.decoded
    return {
        "time": f"{raw.timestamp:.6f}",
        "direction": raw.direction.value,
        "arbitration_id": f"0x{raw.arbitration_id:08X}",
        "is_extended_id": raw.is_extended_id,
        "dlc": raw.dlc,
        "data": raw.data_hex,
        "priority": decoded.priority_text,
        "msg_type": decoded.frame_type,
        "subtype": decoded.subtype_text,
        "subtype_label": decoded.subtype_label,
        "command": decoded.command_code_text,
        "command_label": decoded.command_label,
        "command_group": decoded.command_group,
        "error": decoded.error_code_text,
        "error_label": decoded.error_label,
        "src": decoded.src_text,
        "dst": decoded.dst_text,
        "reserved": decoded.reserved_text,
        "decoded": decoded.description,
    }


def _metadata_markdown(metadata: dict | None) -> list[str]:
    if not metadata:
        return []

    lines = [
        "## Session",
        "",
        "| Field | Value |",
        "|:--|:--|",
    ]
    for key, value in _flatten_metadata(metadata):
        lines.append(f"| {_md_cell(key)} | {_md_cell(str(value))} |")
    lines.append("")
    return lines


def _flatten_metadata(metadata: dict, prefix: str = "") -> Iterable[tuple[str, object]]:
    for key, value in metadata.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            yield from _flatten_metadata(value, name)
        elif isinstance(value, list):
            yield name, json.dumps(value, ensure_ascii=False)
        else:
            yield name, value


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")
