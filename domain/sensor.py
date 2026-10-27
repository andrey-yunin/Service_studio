"""Sensor wire contract, CAN Protocol §5 and Sensor requirements, 2026-10-21.

Only dispenser START is implemented. A transaction owns its DATA context;
search snapshots are exposed immediately, without waiting for DONE.
"""

from dataclasses import dataclass
import struct
from types import MappingProxyType

from domain.common_services import SERVICES, ServiceTransaction
from domain.dds240_decoder import (
    CAN_ADDR_SENSOR_BOARD_BASE, CAN_ADDR_SENSOR_BOARD_LAST,
    CAN_CMD_SENSOR_GET_INSTALLED_MASK as GET_MASK,
    CAN_CMD_SENSOR_SET_INSTALLED_MASK as SET_MASK,
    CAN_CMD_SENSOR_SEARCH_POSITION as SEARCH,
    CAN_CMD_SENSOR_READ_STATE as READ_STATE,
    CAN_SENSOR_RESOURCE_DISPENSER_DISC,
    CAN_SENSOR_RESOURCE_MIXER_DISC,
    CAN_SENSOR_RESOURCE_REAGENT_ROTOR,
    CAN_SENSOR_RESOURCE_REACTION_ROTOR,
    decode_frame, error_name,
)

SENSOR_COMMANDS = frozenset((GET_MASK, SET_MASK, SEARCH, READ_STATE))
SENSOR_SERVICES = frozenset(SERVICES)


@dataclass(frozen=True)
class SensorResource:
    label: str
    channels: tuple[int, ...]
    read_implemented: bool = False


# Resource IDs: global config; input assignments: Sensor device_mapping.h.
# Only dispenser START has a read/search implementation today.
SENSOR_RESOURCES = MappingProxyType({
    CAN_SENSOR_RESOURCE_DISPENSER_DISC: SensorResource("Дозатор", (5, 6), True),
    CAN_SENSOR_RESOURCE_MIXER_DISC: SensorResource("Миксер", (2, 3)),
    CAN_SENSOR_RESOURCE_REAGENT_ROTOR: SensorResource("Ротор образцов и реагентов", (8,)),
    CAN_SENSOR_RESOURCE_REACTION_ROTOR: SensorResource("Реакционный ротор", (9, 10)),
})


def valid_installed_mask(mask):
    return (isinstance(mask, int) and 0 <= mask <= 0xFFFFF
            and all(mask & pair in (0, pair) for pair in (0x06, 0x30)))


def sensor_request(node, command, resource=0, param=0):
    """Build exactly eight bytes; service selectors retain their own layout."""
    if not CAN_ADDR_SENSOR_BOARD_BASE <= node <= CAN_ADDR_SENSOR_BOARD_LAST:
        raise ValueError("Sensor NodeID must be 0x90..0x9F")
    if command not in SENSOR_COMMANDS | SENSOR_SERVICES:
        raise ValueError("Unsupported Sensor command")
    data = bytearray(struct.pack("<H", command) + bytes(6))
    if command in (SEARCH, READ_STATE):
        if resource != 0 or param != 0:
            raise ValueError("Only dispenser START / position 0 is implemented")
    elif command == SET_MASK:
        if not valid_installed_mask(param):
            raise ValueError("Mask must use channels 1..20 and whole pairs 2/3, 5/6")
        data[3:7] = struct.pack("<I", param)
    elif command == 0xF005:
        if not CAN_ADDR_SENSOR_BOARD_BASE <= param <= CAN_ADDR_SENSOR_BOARD_LAST:
            raise ValueError("New Sensor NodeID must be 0x90..0x9F")
        data[2] = param
    elif command in (0xF002, 0xF006):
        if not 0 <= param <= 0xFFFF:
            raise ValueError("Service key must fit uint16")
        # Preserve the entered key, including incorrect values. The executor
        # validates it and returns INVALID_KEY; Studio must not substitute it.
        data[3:5] = struct.pack("<H", param)
    return bytes(data)


@dataclass(frozen=True)
class SensorSnapshot:
    pair_state: int
    found: bool
    sequence: int
    source: str
    resource: int = CAN_SENSOR_RESOURCE_DISPENSER_DISC
    received_at: float | None = None


class SensorTransaction:
    """Validate a single directed exchange, including partial SEARCH results.

    This object never invents cancellation on a host capture timeout.
    Its owner retains it if the executor's terminal response is still missing.
    """

    def __init__(self, node, command, resource=0, param=0):
        sensor_request(node, command, resource, param)
        self.node, self.command, self.resource, self.param = node, command, resource, param
        self.ack = self.terminal = self.ok = False
        self.error = ""
        self.message = "Awaiting ACK"
        self.mask = None
        self.snapshot = None
        self.metrics = {}
        self.uid = None
        self.identity = None
        self.data_count = 0
        self._service = (ServiceTransaction(node, command, param, device_type=8, channels=20)
                         if command in SERVICES else None)

    @property
    def service_result(self):
        return self._service.result() if self._service is not None else None

    def fail(self, message):
        if self._service is not None:
            self._service.fail(message)
        self.error = self.message = message
        self.ok = False

    def feed(self, raw):
        """Return True for a consumed response; ignore unrelated bus traffic."""
        if self._service is not None:
            consumed = self._service.feed(raw)
            for name in ("ack", "terminal", "ok", "error", "message", "metrics", "uid", "identity"):
                setattr(self, name, getattr(self._service, name))
            if self.identity is not None:
                self.identity["role"] = "Sensors"
            return consumed
        decoded = decode_frame(raw)
        f = decoded.id_fields
        reply_node = self.param if self.command == 0xF005 else self.node
        if f is None or f.dst != 0x10 or f.src not in (self.node, reply_node):
            return False
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            return False
        if raw.dlc != 8 or f.reserved:
            self.fail("Malformed Sensor response")
            return True
        if kind != "DATA" and decoded.command_code != self.command:
            self.fail("Overlapping response: command mismatch")
            return True
        if self.terminal:
            self.fail("Response after terminal DONE/NACK")
            return True
        if kind == "ACK":
            if self.ack or f.src != self.node or any(raw.data[2:]):
                self.fail("Invalid or duplicate ACK")
            else:
                self.ack = True
                self.message = "ACK; awaiting result"
        elif kind == "NACK":
            if not self.ack or f.src != self.node or any(raw.data[4:]):
                self.fail("Invalid NACK")
            else:
                self.terminal = True
                self.fail(f"NACK 0x{decoded.error_code:04X}: {error_name(decoded.error_code)}")
        elif kind == "DATA":
            if not self.ack or f.src != self.node or self.error:
                self.fail("DATA without matching ACK or invalid transaction")
            else:
                try:
                    self._data(decoded.sequence, decoded.payload, raw.timestamp)
                except ValueError as exc:
                    self.fail(str(exc))
        else:
            selector = self.param if self.command == 0xF005 else self.resource if self.command in (SEARCH, READ_STATE) else 0
            if not self.ack or f.src != reply_node or decoded.payload != bytes([selector, 0, 0, 0, 0]):
                self.fail("Invalid DONE source/selector or missing ACK")
                return True
            self.terminal = True
            try:
                self._finish()
            except ValueError as exc:
                self.fail(str(exc))
            if not self.error:
                self.ok = True
                self.message = "DONE"
        return True

    def _data(self, sequence, payload, timestamp=0):
        if self.command in (SEARCH, READ_STATE):
            resource, position_type, position, pair, found, reserved = payload
            if (resource, position_type, position, reserved) != (0, 0, 0, 0) or pair > 3 or found not in (0, 1) or bool(found) != (pair == 0):
                raise ValueError("Invalid dispenser START snapshot")
            if self.command == READ_STATE:
                valid = self.data_count == 0 and sequence == 0x80
                source = "Fresh GPIO read"
            elif self.data_count == 0:
                valid = sequence == (0x80 if found else 0)
                source = "Initial detection" if found else "Search ready"
            else:
                valid = self.data_count == 1 and self.snapshot.sequence == 0 and sequence == 0x81 and found
                source = "Detection snapshot"
            if not valid:
                raise ValueError("Invalid Sensor DATA order/sequence")
            self.snapshot = SensorSnapshot(pair, bool(found), sequence, source,
                                           resource, timestamp if timestamp > 0 else None)
            self.message = source
        elif self.command == GET_MASK:
            mask = int.from_bytes(payload[:4], "little")
            if self.data_count or sequence != 0x80 or any(payload[4:]) or not valid_installed_mask(mask):
                raise ValueError("Invalid installed-mask DATA")
            self.mask = mask
        else:
            raise ValueError("Unexpected DATA for command")
        self.data_count += 1

    def _finish(self):
        if self.command in (SEARCH, READ_STATE):
            if self.snapshot is None or not self.snapshot.sequence & 0x80:
                raise ValueError("DONE without final snapshot")
        elif self.command == GET_MASK and self.mask is None:
            raise ValueError("DONE without installed mask")
