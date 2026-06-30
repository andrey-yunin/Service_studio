from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Optional, Sequence


DDS240_CAN_BITRATE = 1_000_000
DDS240_CAN_RESTART_MS = 100


class AdapterCanState(str, Enum):
    UNKNOWN = "not decoded"
    ERROR_ACTIVE = "ERROR-ACTIVE"
    ERROR_WARNING = "ERROR-WARNING"
    ERROR_PASSIVE = "ERROR-PASSIVE"
    BUS_OFF = "BUS-OFF"
    STOPPED = "STOPPED"


_INTERFACE_RE = re.compile(r"^can[0-9]+$")


def validate_can_interface(interface: str) -> str:
    """Return a safe SocketCAN interface name or raise ValueError."""
    if not _INTERFACE_RE.fullmatch(interface):
        raise ValueError(f"unsupported CAN interface: {interface!r}")
    return interface


@dataclass(frozen=True)
class AdapterConfig:
    interface: str = "can0"
    bitrate: int = DDS240_CAN_BITRATE
    restart_ms: int = DDS240_CAN_RESTART_MS
    loopback: bool = False

    def validated(self) -> "AdapterConfig":
        validate_can_interface(self.interface)
        if self.bitrate <= 0:
            raise ValueError("bitrate must be positive")
        if self.restart_ms < 0:
            raise ValueError("restart_ms must be non-negative")
        return self

    @property
    def loopback_arg(self) -> str:
        return "on" if self.loopback else "off"


@dataclass(frozen=True)
class CommandResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def display_command(self) -> str:
        return " ".join(self.command)


@dataclass(frozen=True)
class AdapterState:
    interface: str
    exists: bool = False
    is_up: bool = False
    lower_up: bool = False
    operstate: str = "not decoded"
    can_state: AdapterCanState = AdapterCanState.UNKNOWN
    bitrate: Optional[int] = None
    sample_point: Optional[float] = None
    restart_ms: Optional[int] = None
    raw: str = ""


@dataclass(frozen=True)
class AdapterStats:
    rx_bytes: int = 0
    rx_packets: int = 0
    rx_errors: int = 0
    rx_dropped: int = 0
    rx_missed: int = 0
    rx_mcast: int = 0
    tx_bytes: int = 0
    tx_packets: int = 0
    tx_errors: int = 0
    tx_dropped: int = 0
    tx_carrier: int = 0
    tx_collsns: int = 0
    restarts: int = 0
    bus_errors: int = 0
    arbitration_lost: int = 0
    error_warning: int = 0
    error_passive: int = 0
    bus_off: int = 0
    raw: str = ""

    def delta_since(self, baseline: Optional["AdapterStats"]) -> Optional["AdapterStats"]:
        if baseline is None:
            return None

        return AdapterStats(
            rx_bytes=self.rx_bytes - baseline.rx_bytes,
            rx_packets=self.rx_packets - baseline.rx_packets,
            rx_errors=self.rx_errors - baseline.rx_errors,
            rx_dropped=self.rx_dropped - baseline.rx_dropped,
            rx_missed=self.rx_missed - baseline.rx_missed,
            rx_mcast=self.rx_mcast - baseline.rx_mcast,
            tx_bytes=self.tx_bytes - baseline.tx_bytes,
            tx_packets=self.tx_packets - baseline.tx_packets,
            tx_errors=self.tx_errors - baseline.tx_errors,
            tx_dropped=self.tx_dropped - baseline.tx_dropped,
            tx_carrier=self.tx_carrier - baseline.tx_carrier,
            tx_collsns=self.tx_collsns - baseline.tx_collsns,
            restarts=self.restarts - baseline.restarts,
            bus_errors=self.bus_errors - baseline.bus_errors,
            arbitration_lost=self.arbitration_lost - baseline.arbitration_lost,
            error_warning=self.error_warning - baseline.error_warning,
            error_passive=self.error_passive - baseline.error_passive,
            bus_off=self.bus_off - baseline.bus_off,
            raw="",
        )


@dataclass(frozen=True)
class AdapterSnapshot:
    config: AdapterConfig
    state: AdapterState
    stats: AdapterStats
    stats_delta: Optional[AdapterStats] = None
    command_result: Optional[CommandResult] = None


def format_setup_commands(config: AdapterConfig) -> Sequence[str]:
    cfg = config.validated()
    return (
        f"sudo ip link set {cfg.interface} down",
        (
            f"sudo ip link set {cfg.interface} type can bitrate {cfg.bitrate} "
            f"restart-ms {cfg.restart_ms} loopback {cfg.loopback_arg}"
        ),
        f"sudo ip link set {cfg.interface} up",
    )


def format_down_commands(config: AdapterConfig) -> Sequence[str]:
    cfg = config.validated()
    return (f"sudo ip link set {cfg.interface} down",)
