from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from application.bus_log import BusLog, BusLogCheckpoint, BusLogEntry
from domain.adapter_models import AdapterConfig, AdapterSnapshot, AdapterStats, CommandResult
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import decode_frame
from infrastructure.privileged_runner import PrivilegedCommandRunner
from infrastructure.python_can_monitor import PythonCanMonitor
from infrastructure.socketcan_adapter import SocketCanAdapterPort


FrameListener = Callable[[BusLogEntry], None]


class CanWorkbenchService:
    def __init__(
        self,
        config: AdapterConfig | None = None,
        adapter_port: SocketCanAdapterPort | None = None,
        monitor: PythonCanMonitor | None = None,
        privileged_runner: PrivilegedCommandRunner | None = None,
        bus_log: BusLog | None = None,
    ):
        self.config = (config or AdapterConfig()).validated()
        self.adapter_port = adapter_port or SocketCanAdapterPort()
        self.monitor = monitor or PythonCanMonitor()
        self.privileged_runner = privileged_runner
        self.bus_log = bus_log or BusLog()
        self._stats_baseline: AdapterStats | None = None
        self._listeners: list[FrameListener] = []
        self._capture_started_at: str | None = None
        self._capture_stopped_at: str | None = None
        self._view_start_index = 0
        self.start_log_session("app start")

    def get_adapter_snapshot(self) -> AdapterSnapshot:
        return self.adapter_port.get_snapshot(self.config, self._stats_baseline)

    def get_setup_commands(self) -> list[str]:
        return self.adapter_port.build_setup_commands(self.config)

    def get_down_commands(self) -> list[str]:
        return self.adapter_port.build_down_commands(self.config)

    def get_default_adapter_settings(self) -> list[str]:
        default_config = AdapterConfig()
        return [
            f"Interface: {default_config.interface}",
            f"Bitrate: {default_config.bitrate}",
            f"Restart ms: {default_config.restart_ms}",
            f"Loopback: {default_config.loopback_arg}",
            "",
            "Default setup sequence:",
            *self.adapter_port.build_setup_commands(default_config),
        ]

    async def configure_adapter(self) -> CommandResult:
        if self.privileged_runner is None:
            return CommandResult(command=(), returncode=127, stderr="privileged runner is not configured")
        return await self.privileged_runner.run_init_can(self.config)

    async def shutdown_adapter(self) -> CommandResult:
        if self.privileged_runner is None:
            return CommandResult(command=(), returncode=127, stderr="privileged runner is not configured")
        return await self.privileged_runner.run_down_can(self.config)

    def set_statistics_baseline(self) -> AdapterStats:
        snapshot = self.adapter_port.get_snapshot(self.config)
        self._stats_baseline = snapshot.stats
        return snapshot.stats

    def clear_statistics_baseline(self) -> None:
        self._stats_baseline = None

    def add_frame_listener(self, listener: FrameListener) -> None:
        self._listeners.append(listener)

    def remove_frame_listener(self, listener: FrameListener) -> None:
        self._listeners.remove(listener)

    async def start_monitoring(self) -> None:
        await self.monitor.start(self.config.interface, self._handle_frame)
        self.ensure_log_session("start listen")
        self._capture_started_at = _now_text()
        self._capture_stopped_at = None

    async def stop_monitoring(self) -> None:
        await self.monitor.stop()
        self._capture_stopped_at = _now_text()

    def export_log_markdown(self, path: str | Path) -> None:
        self.bus_log.export_markdown(
            path,
            self.build_export_metadata(),
            entries=self.bus_log.current_session_entries,
        )

    def export_log_json(self, path: str | Path) -> None:
        self.bus_log.export_json(
            path,
            self.build_export_metadata(),
            entries=self.bus_log.current_session_entries,
        )

    def clear_bus_log(self) -> None:
        self.clear_view()

    def clear_view(self) -> None:
        self._view_start_index = len(self.bus_log.entries)

    def start_log_session(self, reason: str) -> None:
        self.bus_log.start_session(
            _now_text(),
            reason=reason,
            interface=self.config.interface,
            bitrate=self.config.bitrate,
        )

    def end_log_session(self, reason: str) -> None:
        self.bus_log.end_session(_now_text(), reason=reason)

    def ensure_log_session(self, reason: str) -> None:
        session = self.bus_log.current_session
        if session is None or session.ended_at is not None:
            self.start_log_session(reason)

    def current_session_entries(self) -> tuple[BusLogEntry, ...]:
        return self.bus_log.current_session_entries

    def visible_session_entries(self) -> tuple[BusLogEntry, ...]:
        entries = self.bus_log.entries
        session = self.bus_log.current_session
        session_start_index = session.start_index if session is not None else 0
        start_index = max(session_start_index, self._view_start_index)
        return tuple(entries[start_index:])

    def current_session_summary(self) -> dict:
        session = self.bus_log.current_session
        if session is None:
            return {}
        return {
            "session_id": session.session_id,
            "started_at": session.started_at,
            "ended_at": session.ended_at,
            "reason": session.reason,
            "end_reason": session.end_reason,
            "interface": session.interface,
            "bitrate": session.bitrate,
            "frame_count": len(self.bus_log.current_session_entries),
            "visible_frame_count": len(self.visible_session_entries()),
        }

    def record_frame(
        self,
        raw: RawCanFrame,
        notify_listeners: bool = True,
        visible_in_live: bool = True,
    ) -> BusLogEntry:
        self.ensure_log_session("first frame")
        decoded = decode_frame(raw)
        entry = self.bus_log.append(raw, decoded, visible_in_live=visible_in_live)
        if notify_listeners:
            for listener in tuple(self._listeners):
                listener(entry)
        return entry

    def append_auto_log_session(self, path: str | Path) -> None:
        self.bus_log.append_session_markdown(path, self.build_export_metadata())

    def append_auto_log_frame(self, path: str | Path, entry: BusLogEntry) -> None:
        self.bus_log.append_frame_markdown(path, entry)

    def append_auto_log_checkpoint(self, path: str | Path, label: str) -> None:
        session = self.bus_log.current_session
        checkpoint = BusLogCheckpoint(
            timestamp=_now_text(),
            label=label,
            session_id=session.session_id if session is not None else None,
        )
        self.bus_log.append_checkpoint_markdown(path, checkpoint)

    def build_export_metadata(self) -> dict:
        snapshot = self.get_adapter_snapshot()
        state = snapshot.state
        stats = snapshot.stats
        return {
            "exported_at": _now_text(),
            "capture_started_at": self._capture_started_at or "not recorded",
            "capture_stopped_at": self._capture_stopped_at or "not recorded",
            "frame_count": len(self.bus_log.current_session_entries),
            "session": self.current_session_summary(),
            "adapter": {
                "interface": self.config.interface,
                "bitrate": self.config.bitrate,
                "restart_ms": self.config.restart_ms,
                "loopback": self.config.loopback,
            },
            "adapter_state": {
                "exists": state.exists,
                "up": state.is_up,
                "lower_up": state.lower_up,
                "operstate": state.operstate,
                "can_state": state.can_state.value,
                "observed_bitrate": state.bitrate,
                "observed_restart_ms": state.restart_ms,
            },
            "adapter_statistics": {
                "bus_errors": stats.bus_errors,
                "arbitration_lost": stats.arbitration_lost,
                "error_warning": stats.error_warning,
                "error_passive": stats.error_passive,
                "bus_off": stats.bus_off,
                "rx_errors": stats.rx_errors,
                "tx_errors": stats.tx_errors,
                "rx_dropped": stats.rx_dropped,
                "tx_dropped": stats.tx_dropped,
                "rx_packets": stats.rx_packets,
                "tx_packets": stats.tx_packets,
            },
        }

    def _handle_frame(self, raw: RawCanFrame) -> None:
        self.record_frame(raw)


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")
