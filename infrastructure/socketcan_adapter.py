from __future__ import annotations

import re
import subprocess
from typing import Iterable

from domain.adapter_models import (
    AdapterCanState,
    AdapterConfig,
    AdapterSnapshot,
    AdapterState,
    AdapterStats,
    CommandResult,
    format_down_commands,
    format_setup_commands,
)


class SocketCanAdapterPort:
    def __init__(self, ip_binary: str = "ip", timeout_s: float = 2.0):
        self.ip_binary = ip_binary
        self.timeout_s = timeout_s

    def get_snapshot(self, config: AdapterConfig, baseline: AdapterStats | None = None) -> AdapterSnapshot:
        cfg = config.validated()
        result = self._run_ip(["-details", "-statistics", "link", "show", cfg.interface])
        state = parse_adapter_state(cfg.interface, result.stdout, result)
        stats = parse_adapter_stats(result.stdout)
        return AdapterSnapshot(
            config=cfg,
            state=state,
            stats=stats,
            stats_delta=stats.delta_since(baseline),
            command_result=result,
        )

    def get_state(self, interface: str) -> AdapterState:
        config = AdapterConfig(interface=interface).validated()
        return self.get_snapshot(config).state

    def get_statistics(self, interface: str) -> AdapterStats:
        config = AdapterConfig(interface=interface).validated()
        return self.get_snapshot(config).stats

    def build_setup_commands(self, config: AdapterConfig) -> list[str]:
        return list(format_setup_commands(config))

    def build_down_commands(self, config: AdapterConfig) -> list[str]:
        return list(format_down_commands(config))

    def _run_ip(self, args: Iterable[str]) -> CommandResult:
        command = (self.ip_binary, *args)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except FileNotFoundError as exc:
            return CommandResult(command=command, returncode=127, stderr=str(exc))
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                command=command,
                returncode=124,
                stdout=exc.stdout or "",
                stderr=exc.stderr or "ip command timeout",
            )

        return CommandResult(
            command=command,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


def parse_adapter_state(interface: str, output: str, result: CommandResult | None = None) -> AdapterState:
    if result is not None and not result.ok:
        return AdapterState(interface=interface, exists=False, raw=result.stderr or result.stdout)

    first_line = output.splitlines()[0] if output.splitlines() else ""
    flags_match = re.search(r"<([^>]*)>", first_line)
    flags = set(flags_match.group(1).split(",")) if flags_match else set()
    operstate_match = re.search(r"\bstate\s+(\S+)", first_line)

    can_state = AdapterCanState.UNKNOWN
    can_state_match = re.search(r"\bcan\s+state\s+([A-Z-]+)", output)
    if can_state_match:
        raw_state = can_state_match.group(1)
        can_state = AdapterCanState(raw_state) if raw_state in AdapterCanState._value2member_map_ else AdapterCanState.UNKNOWN

    bitrate_match = re.search(r"\bbitrate\s+(\d+)", output)
    sample_point_match = re.search(r"\bsample-point\s+([0-9.]+)", output)
    restart_match = re.search(r"\brestart-ms\s+(\d+)", output)

    return AdapterState(
        interface=interface,
        exists=bool(output.strip()),
        is_up="UP" in flags,
        lower_up="LOWER_UP" in flags,
        operstate=operstate_match.group(1) if operstate_match else "not decoded",
        can_state=can_state,
        bitrate=int(bitrate_match.group(1)) if bitrate_match else None,
        sample_point=float(sample_point_match.group(1)) if sample_point_match else None,
        restart_ms=int(restart_match.group(1)) if restart_match else None,
        raw=output,
    )


def parse_adapter_stats(output: str) -> AdapterStats:
    lines = output.splitlines()
    restarts = bus_errors = arbitration_lost = error_warning = error_passive = bus_off = 0
    rx_values: list[int] = []
    tx_values: list[int] = []

    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("re-started "):
            values = _next_int_line(lines, index)
            if len(values) >= 6:
                restarts, bus_errors, arbitration_lost, error_warning, error_passive, bus_off = values[:6]
        elif stripped.startswith("RX:"):
            rx_values = _next_int_line(lines, index)
        elif stripped.startswith("TX:"):
            tx_values = _next_int_line(lines, index)

    rx_values = _pad(rx_values, 6)
    tx_values = _pad(tx_values, 6)

    return AdapterStats(
        rx_bytes=rx_values[0],
        rx_packets=rx_values[1],
        rx_errors=rx_values[2],
        rx_dropped=rx_values[3],
        rx_missed=rx_values[4],
        rx_mcast=rx_values[5],
        tx_bytes=tx_values[0],
        tx_packets=tx_values[1],
        tx_errors=tx_values[2],
        tx_dropped=tx_values[3],
        tx_carrier=tx_values[4],
        tx_collsns=tx_values[5],
        restarts=restarts,
        bus_errors=bus_errors,
        arbitration_lost=arbitration_lost,
        error_warning=error_warning,
        error_passive=error_passive,
        bus_off=bus_off,
        raw=output,
    )


def _next_int_line(lines: list[str], index: int) -> list[int]:
    for candidate in lines[index + 1 : index + 4]:
        values = [int(token) for token in re.findall(r"\b\d+\b", candidate)]
        if values:
            return values
    return []


def _pad(values: list[int], size: int) -> list[int]:
    return values + [0] * max(0, size - len(values))
