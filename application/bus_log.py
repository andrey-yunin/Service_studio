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
    visible_in_live: bool = True


@dataclass
class BusLogSession:
    session_id: int
    started_at: str
    start_index: int
    reason: str = ""
    interface: str = ""
    bitrate: int | None = None
    ended_at: str | None = None
    end_reason: str = ""


@dataclass(frozen=True)
class BusLogCheckpoint:
    timestamp: str
    label: str
    session_id: int | None = None


class BusLog:
    def __init__(self, max_entries: int = 10_000):
        self.max_entries = max_entries
        self._entries: list[BusLogEntry] = []
        self._sessions: list[BusLogSession] = []
        self._next_session_id = 1

    @property
    def entries(self) -> tuple[BusLogEntry, ...]:
        return tuple(self._entries)

    @property
    def current_session(self) -> BusLogSession | None:
        return self._sessions[-1] if self._sessions else None

    @property
    def current_session_entries(self) -> tuple[BusLogEntry, ...]:
        session = self.current_session
        if session is None:
            return tuple(self._entries)
        return tuple(self._entries[session.start_index :])

    def start_session(
        self,
        started_at: str,
        reason: str = "",
        interface: str = "",
        bitrate: int | None = None,
    ) -> BusLogSession:
        self.end_session(started_at, "superseded by new session")
        session = BusLogSession(
            session_id=self._next_session_id,
            started_at=started_at,
            start_index=len(self._entries),
            reason=reason,
            interface=interface,
            bitrate=bitrate,
        )
        self._next_session_id += 1
        self._sessions.append(session)
        return session

    def end_session(self, ended_at: str, reason: str = "") -> None:
        session = self.current_session
        if session is None or session.ended_at is not None:
            return
        session.ended_at = ended_at
        session.end_reason = reason

    def append(self, raw: RawCanFrame, decoded: DecodedFrame, visible_in_live: bool = True) -> BusLogEntry:
        entry = BusLogEntry(raw=raw, decoded=decoded, visible_in_live=visible_in_live)
        self._entries.append(entry)
        if len(self._entries) > self.max_entries:
            removed = len(self._entries) - self.max_entries
            del self._entries[0:removed]
            for session in self._sessions:
                session.start_index = max(0, session.start_index - removed)
        return entry

    def clear(self) -> None:
        self._entries.clear()
        self._sessions.clear()
        self._next_session_id = 1

    def extend(self, entries: Iterable[BusLogEntry]) -> None:
        for entry in entries:
            self.append(entry.raw, entry.decoded, entry.visible_in_live)

    def export_markdown(
        self,
        path: str | Path,
        metadata: dict | None = None,
        entries: Iterable[BusLogEntry] | None = None,
    ) -> None:
        target = Path(path)
        selected_entries = tuple(entries if entries is not None else self._entries)
        lines = [
            "# CAN Bus Log",
            "",
            *_metadata_markdown(metadata),
            "| " + " | ".join(BUS_LOG_HEADERS) + " |",
            "| " + " | ".join(":--" for _ in BUS_LOG_HEADERS) + " |",
        ]
        for entry in selected_entries:
            values = row_values(entry)
            values[14] = f"`{values[14]}`"
            values[16] = f"`{values[16]}`"
            lines.append("| " + " | ".join(_md_cell(value) for value in values) + " |")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def export_json(
        self,
        path: str | Path,
        metadata: dict | None = None,
        entries: Iterable[BusLogEntry] | None = None,
    ) -> None:
        target = Path(path)
        selected_entries = tuple(entries if entries is not None else self._entries)
        payload = {
            "metadata": metadata or {},
            "headers": BUS_LOG_HEADERS,
            "entries": [entry_to_dict(entry) for entry in selected_entries],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def append_session_markdown(self, path: str | Path, metadata: dict | None = None) -> None:
        target = Path(path)
        lines = [
            "",
            "---",
            "",
            "# Service Studio Session",
            "",
            *_metadata_markdown(metadata),
            "| " + " | ".join(BUS_LOG_HEADERS) + " |",
            "| " + " | ".join(":--" for _ in BUS_LOG_HEADERS) + " |",
        ]
        with target.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")

    def append_frame_markdown(self, path: str | Path, entry: BusLogEntry) -> None:
        values = row_values(entry)
        values[14] = f"`{values[14]}`"
        values[16] = f"`{values[16]}`"
        line = "| " + " | ".join(_md_cell(value) for value in values) + " |"
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    def append_checkpoint_markdown(self, path: str | Path, checkpoint: BusLogCheckpoint) -> None:
        session_text = "" if checkpoint.session_id is None else f"session #{checkpoint.session_id}, "
        line = f"\n> Checkpoint: {session_text}{checkpoint.timestamp}, {checkpoint.label}\n"
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write(line)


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
        "visible_in_live": entry.visible_in_live,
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
