"""Heater/Cooler wire contract: ecosystem standard §3.2.6 (2026-09-24)."""

from dataclasses import dataclass

from domain.can_frame import RawCanFrame
from domain.dds240_decoder import decode_frame, error_name


HEATER_COMMANDS = frozenset((0x0801, 0x0802, 0x0803, 0x0804, 0x0810, 0x08FF))
CHANNEL_NAMES = ("Sample disk / SSR", "Reagent 1 / Peltier",
                 "Reagent 2 / Peltier", "Scanner glass / SSR")
STATE_NAMES = {0: "OFF", 1: "ENABLED", 2: "FAULT"}


@dataclass(frozen=True)
class HeaterStatus:
    channel: int
    duty: int
    feedback_mv: int | None
    faults: int
    state: int

    @property
    def fault_text(self) -> str:
        names = [name for bit, name in ((1, "RES"), (2, "ADC"), (4, "PWM_START"))
                 if self.faults & bit]
        return " | ".join(names) or "none"

    @property
    def summary(self) -> str:
        feedback = "unavailable" if self.feedback_mv is None else f"{self.feedback_mv} mV"
        return (f"Channel {self.channel}: {STATE_NAMES[self.state]}, "
                f"output={self.duty}%, feedback={feedback}, faults={self.fault_text}")


def decode_heater_status(payload: bytes) -> HeaterStatus:
    """Decode only the six-byte channel payload, never an uncorrelated DATA."""
    if len(payload) != 6:
        raise ValueError("expected six status bytes")
    channel, duty, lo, hi, faults, state = payload
    if channel > 3 or duty > 100 or state not in STATE_NAMES or faults & ~7:
        raise ValueError("invalid channel, duty, state or reserved fault bits")
    if channel in (0, 3) and duty not in (0, 100):
        raise ValueError("SSR duty must be 0 or 100")
    if state != 1 and duty != 0:
        raise ValueError("disabled/fault channel has nonzero duty")
    if bool(faults) != (state == 2):
        raise ValueError("fault flags and state disagree")
    feedback = lo | (hi << 8)
    return HeaterStatus(channel, duty, None if feedback == 0xFFFF else feedback, faults, state)


@dataclass(frozen=True)
class HeaterExchange:
    ok: bool
    message: str
    status: HeaterStatus | None = None
    metrics: tuple[tuple[int, int], ...] = ()


def parse_heater_exchange(frames: tuple[RawCanFrame, ...], node_id: int,
                          command: int, channel: int) -> HeaterExchange:
    """Accept ACK → DATA → DONE for one directed request, or report failure.

    The caller supplies frames from its serialized exchange, not a last-command
    guess from a passive monitor. DATA is published only after matching DONE.
    """
    ack = False
    status = None
    metrics = {}
    for raw in frames:
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None or fields.src != node_id or fields.dst != 0x10:
            continue
        if raw.dlc != 8 or fields.reserved:
            return HeaterExchange(False, "Malformed executor response")
        if decoded.frame_type in ("ACK", "NACK", "DONE"):
            if decoded.command_code != command:
                return HeaterExchange(False, "Overlapping response: command mismatch")
        if decoded.frame_type == "NACK":
            return HeaterExchange(False, f"NACK: {error_name(decoded.error_code)}")
        if decoded.frame_type == "ACK":
            if ack:
                return HeaterExchange(False, "Duplicate ACK")
            ack = True
        elif decoded.frame_type == "DATA" and command == 0x0810:
            if not ack or status is not None or decoded.sequence != 0x80:
                return HeaterExchange(False, "Invalid status DATA order/sequence")
            try:
                status = decode_heater_status(decoded.payload)
            except ValueError as exc:
                return HeaterExchange(False, f"Invalid status: {exc}")
            if status.channel != channel:
                return HeaterExchange(False, "Status channel mismatch")
        elif decoded.frame_type == "DATA" and command == 0xF007:
            if not ack or decoded.sequence != 0x80:
                return HeaterExchange(False, "Invalid diagnostic DATA order/sequence")
            metric = int.from_bytes(decoded.payload[:2], "little")
            if metric in metrics:
                return HeaterExchange(False, "Duplicate diagnostic metric")
            metrics[metric] = int.from_bytes(decoded.payload[2:], "little")
        elif decoded.frame_type == "DONE":
            expected_channel = 0 if command == 0x08FF else channel
            if not ack or decoded.payload[0] != expected_channel:
                return HeaterExchange(False, "Invalid DONE/ACK or channel mismatch")
            if command == 0x0810 and status is None:
                return HeaterExchange(False, "DONE without status DATA")
            if command == 0xF007 and not metrics:
                return HeaterExchange(False, "DONE without diagnostic DATA")
            return HeaterExchange(True, status.summary if status else "DONE", status,
                                  tuple(metrics.items()))
    return HeaterExchange(False, "No complete response within exchange window")
