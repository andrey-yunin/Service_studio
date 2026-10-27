"""Shared, directed executor services. Extend SERVICES to add common commands.

The registry describes response payloads, not permission or scheduling policy.
No values are inferred from missing frames; every instance owns one exchange.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from domain.can_status import CanStatusTransaction
from domain.dds240_decoder import decode_frame, error_name


def _identity(blob):
    if len(blob) != 18 or any(blob[16:]):
        raise ValueError("Incomplete or invalid device identity")
    return dict(uid=blob[4:16], identity=dict(
        type_id=blob[0], fw_version=f"{blob[1]}.{blob[2]}", channels=blob[3],
        uid=blob[4:16].hex().upper(), status="DONE"))


def _uid(blob):
    if len(blob) != 12:
        raise ValueError("Incomplete MCU UID")
    return dict(uid=blob)


def _diag_records(blob, *, caps=False):
    records = tuple(blob[i:i + 6] for i in range(0, len(blob), 6))
    keys = [int.from_bytes(record[:2], "little") for record in records]
    if any(len(r) != 6 for r in records) or (caps and len(keys) != len(set(keys))):
        raise ValueError("Malformed or duplicate diagnostic records")
    if caps and any(r[2] == 0 or not (r[3] & 1) or r[3] & ~0x83 or any(r[4:]) for r in records):
        raise ValueError("Invalid diagnostic capabilities")
    return {"diagnostic_records": records}


@dataclass(frozen=True)
class ServiceDefinition:
    sequences: tuple[int, ...] = ()
    decode_payload: Callable | None = None
    streamed: bool = False


SERVICES = MappingProxyType({
    0xF001: ServiceDefinition((0, 1, 0x82), _identity),
    0xF002: ServiceDefinition(),
    0xF003: ServiceDefinition(),
    0xF004: ServiceDefinition((0, 0x81), _uid),
    0xF005: ServiceDefinition(),
    0xF006: ServiceDefinition(),
    0xF007: ServiceDefinition(),  # Standalone records: CanStatusTransaction.
    # Optional read-only engineering services, not mandatory executor capabilities.
    0xF020: ServiceDefinition(decode_payload=lambda blob: _diag_records(blob, caps=True), streamed=True),
    0xF021: ServiceDefinition(decode_payload=_diag_records, streamed=True),
})


@dataclass(frozen=True)
class ServiceResult:
    ok: bool
    message: str
    uid: bytes | None = None
    identity: dict | None = None
    metrics: tuple[tuple[int, int], ...] = ()
    error_code: int | None = None
    ack_ms: float | None = None
    done_ms: float | None = None
    diagnostic_records: tuple[bytes, ...] = ()


class ServiceTransaction:
    def __init__(self, node, command, param=0, *, device_type=None, channels=None):
        self.definition = SERVICES[command]
        self.node, self.command, self.param = node, command, param
        self.device_type, self.channels = device_type, channels
        self.reply_node = param if command == 0xF005 else node
        self.ack = self.terminal = self.ok = False
        self.error = ""
        self.message = "Awaiting ACK"
        self.uid = self.identity = None
        self.metrics = {}
        self.chunks = []
        self.stream_eot = False
        self.diagnostic_records = ()
        self.error_code = self.ack_ms = self.done_ms = self.tx_time = None
        self.last_metric = None
        self._status = CanStatusTransaction(node) if command == 0xF007 else None

    def fail(self, message):
        if self._status is not None:
            self._status.fail(message)
        self.ok = False
        if not self.error:
            self.error = self.message = message

    def feed(self, raw):
        self.last_metric = None
        if self._status is not None:
            consumed = self._status.feed(raw)
            for name in ("ack", "terminal", "ok", "error", "message", "metrics",
                         "error_code", "ack_ms", "done_ms", "last_metric"):
                setattr(self, name, getattr(self._status, name))
            return consumed
        decoded = decode_frame(raw)
        f = decoded.id_fields
        if f is None:
            return False
        if (f.src == 0x10 and f.dst == self.node and decoded.frame_type == "COMMAND"
                and decoded.command_code == self.command):
            self.tx_time = raw.timestamp
            return False
        if f.dst != 0x10 or f.src not in (self.node, self.reply_node):
            return False
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            return False
        if raw.dlc != 8 or f.reserved:
            self.fail("Malformed service response")
        elif kind in ("DONE", "NACK") and decoded.command_code != self.command:
            return False  # A prior finite domain operation may finish here.
        elif kind == "ACK" and decoded.command_code != self.command:
            self.fail("Overlapping response: command mismatch")
        elif self.terminal:
            self.fail("Service response after terminal DONE/NACK")
        elif self.error:
            pass
        elif kind == "ACK":
            if self.ack or f.src != self.node or any(raw.data[2:]):
                self.fail("Invalid or duplicate service ACK")
            else:
                self.ack = True
                self.message = "ACK; awaiting result"
                if self.tx_time is not None and raw.timestamp:
                    self.ack_ms = (raw.timestamp - self.tx_time) * 1000
        elif kind == "NACK":
            self.terminal = True
            if f.src != self.node or any(raw.data[4:]):
                self.fail("Invalid service NACK")
            else:
                self.error_code = decoded.error_code
                self.fail(f"NACK 0x{self.error_code:04X}: {error_name(self.error_code)}")
        elif kind == "DATA":
            sequences = self.definition.sequences
            if not self.ack or f.src != self.node:
                self.fail("DATA without matching ACK")
            elif self.definition.streamed:
                sequence = decoded.sequence
                if (sequence is None or self.stream_eot or len(self.chunks) >= 128
                        or sequence & 0x7F != len(self.chunks)):
                    self.fail("Invalid diagnostic sequence/EOT")
                else:
                    self.chunks.append(decoded.payload)
                    self.stream_eot = bool(sequence & 0x80)
            elif len(self.chunks) >= len(sequences) or decoded.sequence != sequences[len(self.chunks)]:
                self.fail("Invalid service DATA/UID fragment sequence")
            else:
                self.chunks.append(decoded.payload)
        else:
            self.terminal = True
            selector = self.param if self.command == 0xF005 else 0
            if (not self.ack or f.src != self.reply_node
                    or decoded.payload != bytes([selector, 0, 0, 0, 0])):
                self.fail("Invalid DONE source/selector/padding or missing ACK")
            elif self.definition.streamed and ((self.chunks and not self.stream_eot)
                                                or (self.command == 0xF021 and not self.chunks)):
                self.fail("Incomplete diagnostic records/EOT")
            elif not self.definition.streamed and len(self.chunks) != len(self.definition.sequences):
                self.fail("Incomplete UID fragments")
            else:
                try:
                    if self.definition.decode_payload is not None:
                        values = self.definition.decode_payload(b"".join(self.chunks))
                        self.uid, self.identity = values.get("uid"), values.get("identity")
                        self.diagnostic_records = values.get("diagnostic_records", ())
                        if self.identity is not None:
                            if ((self.device_type is not None and self.identity["type_id"] != self.device_type)
                                    or (self.channels is not None and self.identity["channels"] != self.channels)):
                                raise ValueError("Invalid device identity type/channel capacity")
                            self.identity["addr"] = self.node
                    self.ok = True
                    self.message = "DONE"
                    if self.tx_time is not None and raw.timestamp:
                        self.done_ms = (raw.timestamp - self.tx_time) * 1000
                except ValueError as exc:
                    self.uid = self.identity = None
                    self.fail(str(exc))
        return True

    def result(self):
        if self._status is not None:
            status = self._status.result()
            return ServiceResult(status.ok, status.message, metrics=status.metrics,
                                 error_code=status.error_code, ack_ms=status.ack_ms,
                                 done_ms=status.done_ms)
        message = self.error or (self.message if self.terminal else
                                "No complete service response within exchange window")
        return ServiceResult(self.ok, message, self.uid if self.ok else None,
                             dict(self.identity) if self.ok and self.identity else None,
                             error_code=self.error_code, ack_ms=self.ack_ms, done_ms=self.done_ms,
                             diagnostic_records=self.diagnostic_records if self.ok else ())


def parse_service_exchange(frames, node, command, param=0, **identity):
    transaction = ServiceTransaction(node, command, param, **identity)
    for raw in frames:
        transaction.feed(raw)
    return transaction.result()


@dataclass(frozen=True, eq=False)
class _PanelOwner:
    node: int
    command: int
    reply: int


class PassiveServiceFilter:
    """Deduplicate only Studio-owned service captures in participant panels.

    Ownership is registered before sending. Passive delivery follows its own
    actual request/ACK/DONE order, even after the active capture has completed.
    Unowned traffic is left to the existing monitor path; Workbench is untouched.
    """
    def __init__(self):
        self.contexts = {}
        self.expected = []

    def expect(self, node, command, param=0):
        owner = _PanelOwner(node, command, param if command == 0xF005 else node)
        self.expected.append(owner)
        return owner

    def cancel(self, owner):
        if owner in self.expected:
            self.expected.remove(owner)
        if owner is not None and self.contexts.get(owner.node) is owner:
            del self.contexts[owner.node]

    def capture_complete(self, owner, frames):
        if owner is None:
            return
        for raw in frames:
            decoded = decode_frame(raw)
            f = decoded.id_fields
            if (f is not None and f.src == 0x10 and f.dst == owner.node
                    and decoded.frame_type == "COMMAND" and decoded.command_code == owner.command):
                return  # Leave ownership until its passive terminal arrives.
        self.cancel(owner)  # No captured transmission: do not hide a later request.

    def _take(self, node, command, reply=None):
        for owner in self.expected:
            if (owner.node == node and owner.command == command
                    and (reply is None or owner.reply == reply)):
                self.expected.remove(owner)
                self.contexts[node] = owner
                return owner
        return None

    def consumes(self, decoded):
        f = decoded.id_fields
        if f is None:
            return False
        kind, command = decoded.frame_type, decoded.command_code
        if f.src == 0x10 and kind == "COMMAND" and f.dst != 0:
            self.contexts.pop(f.dst, None)
            reply = decoded.raw.data[2] if command == 0xF005 and decoded.raw.dlc == 8 else f.dst
            return self._take(f.dst, command, reply) is not None
        if f.dst != 0x10:
            return False
        if kind == "ACK" and command in SERVICES:
            owner = self.contexts.get(f.src)
            return ((owner is not None and owner.command == command)
                    or self._take(f.src, command) is not None)
        for node, owner in tuple(self.contexts.items()):
            if kind == "DATA" and f.src == node:
                return True
            if kind in ("DONE", "NACK") and command == owner.command and f.src in (node, owner.reply):
                del self.contexts[node]
                return True
        return False
