"""Read-only Scanner/LLD reply assembly, isolated from common service DATA.

Scanner ASCII fragments follow the current executor report and firmware.
LLD GET_STATUS has 17 payload bytes; TOUCH_EVENT is committed only with its
matching terminal. No missing bytes or states are replaced with zeroes.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ObservedResult:
    command: int
    ok: bool
    message: str
    payload: bytes = b""
    error_code: int | None = None


class ObservedDomainReply:
    def __init__(self, node, commands, identity=None):
        self.node, self.commands, self.identity = node, commands, identity
        self._start(None)
        self.event = None

    def _start(self, command):
        self.command, self.ack = command, False
        self.chunks, self.eot, self.error = [], False, ""

    def feed(self, decoded):
        f, raw = decoded.id_fields, decoded.raw
        if f is None:
            return None
        request = f.src == 0x10 and f.dst == self.node and decoded.frame_type == "COMMAND"
        response = f.src == self.node and f.dst == 0x10
        if not (request or response):
            return None
        if not raw.is_extended_id or raw.dlc != 8 or f.reserved:
            self.error = "Malformed domain frame"
            return None
        kind, command = decoded.frame_type, decoded.command_code
        if request:
            # Includes service and foreign commands: their DATA is ignored, so
            # an unrelated outgoing request must not capture this observer.
            self._start(command if command in self.commands else None)
            self.event = None
        elif kind == "ACK":
            if command not in self.commands:
                return None
            if self.command != command:
                self._start(command)
            if self.ack:
                self.error = "Duplicate ACK"
            if any(raw.data[2:]):
                self.error = "Malformed ACK padding"
            self.ack = True
        elif kind == "DATA":
            if self.command in self.commands:
                if not self.ack or self.eot or (raw.data[1] & 0x7F) != len(self.chunks):
                    self.error = "Invalid DATA sequence or missing ACK"
                self.chunks.append(raw.data[2:])
                self.eot = bool(raw.data[1] & 0x80)
            elif self.command is None and 0x0701 in self.commands and raw.data[1] == 0x80:
                self.event = raw.data[2:]
        elif kind in ("DONE", "NACK"):
            if kind == "DONE" and command == 0x0704 and self.event is not None:
                event, self.event = self.event, None
                valid = event[4] == 2 and event[5] == 0 and raw.data[3] == 6 and not any(raw.data[4:])
                return ObservedResult(command, valid, "TOUCH_EVENT" if valid else "Malformed TOUCH_EVENT", event)
            if command != self.command:
                return None
            if command not in self.commands:
                self._start(None)
                self.event = None
                return None
            payload = b"".join(self.chunks)
            error = self.error
            if kind == "NACK":
                result = ObservedResult(command, False, decoded.description, error_code=decoded.error_code)
            else:
                if not self.ack or any(raw.data[4:]):
                    error = error or "Missing ACK or malformed DONE"
                if raw.data[3] != (6 if command in (0x0701,0x0702,0x0703) else 0):
                    error = error or "Invalid DONE selector"
                needs_data = command in (0x0601, 0x0602, 0x0603, 0x0604, 0x0701)
                if needs_data and (not self.chunks or not self.eot):
                    error = error or "Incomplete domain DATA"
                if not needs_data and self.chunks:
                    error = error or "Unexpected domain DATA"
                if command == 0x0701:
                    if len(payload) != 18 or payload[-1:] != b"\x00" or payload[16:17] > b"\x03":
                        error = error or "Incomplete or malformed LLD status"
                    payload = payload[:17]
                elif command in (0x0603, 0x0604):
                    from domain.scanner import parse_scanner_revision_capture
                    try:
                        parse_scanner_revision_capture(payload)
                    except ValueError as exc:
                        error = error or str(exc)
                elif command in (0x0601, 0x0602):
                    value, _, padding = payload.partition(b"\x00")
                    if any(padding) or not 1 <= len(value) <= 128 or any(b < 32 or b > 126 for b in value):
                        error = error or "Malformed Scanner ASCII payload"
                    payload = value
                result = ObservedResult(command, not error, error or "DONE", payload)
            self._start(None)
            return result
        return None
