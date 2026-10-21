"""Thermo wire contracts; DATA belongs to one serialized active exchange."""

from dataclasses import dataclass, field
import struct

from domain.can_frame import RawCanFrame
from domain.dds240_decoder import decode_frame

ERROR_NAMES = {
    0xE400: "SENSOR_FAILURE",
    0xE401: "SENSOR_NOT_FOUND",
    0xE402: "COMM",
    0xE403: "CONVERSION_TIMEOUT",
    1: "UNKNOWN_CMD",
    2: "INVALID_DEVICE_ID",
    3: "DEVICE_BUSY",
    4: "INVALID_KEY",
    5: "FLASH_WRITE",
    6: "INVALID_PARAM",
}


def crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    return crc


def serial_to_rom(serial: bytes) -> bytes:
    if len(serial) != 6:
        raise ValueError("Expected six serial bytes")
    body = b"\x28" + serial
    return body + bytes([crc8(body)])


def validate_rom(rom: bytes) -> bytes:
    if len(rom) != 8 or (
        rom != b"\xff" * 8 and (rom[0] != 0x28 or crc8(rom[:7]) != rom[7])
    ):
        raise ValueError("ROM must have family 28 and a valid CRC, or FF × 8")
    return rom


@dataclass(frozen=True)
class ThermoExchange:
    ok: bool
    message: str
    temperatures: dict[int, float] = field(default_factory=dict)
    serial: bytes | None = None
    scan_count: int | None = None
    metrics: tuple[tuple[int, int], ...] = ()
    uid: bytes | None = None
    error_code: int | None = None
    ack_ms: float | None = None
    done_ms: float | None = None


def parse_thermo_exchange(
    frames: tuple[RawCanFrame, ...],
    node_id: int,
    command: int,
    channel: int,
    param: int = 0,
) -> ThermoExchange:
    ack = done = False
    chunks = []
    temperatures = {}
    metrics = {}
    serial = uid = count = None
    ack_ms = done_ms = None
    tx_time = None
    reply_node = param if command == 0xF005 else node_id
    selector = (
        0xFF
        if command == 0x9010
        else (
            param
            if command == 0xF005
            else channel if command in (0x9011, 0xF102, 0xF103, 0xF104, 0xF105) else 0
        )
    )

    def fail(message, code=None):
        return ThermoExchange(False, message, error_code=code, ack_ms=ack_ms)

    for raw in frames:
        decoded = decode_frame(raw)
        f = decoded.id_fields
        if f is None:
            continue
        if f.src == 0x10 and f.dst == node_id and f.msg_type == 0:
            if decoded.command_code == command:
                tx_time = raw.timestamp
            continue
        if f.dst != 0x10 or f.src not in (node_id, reply_node):
            continue
        if not raw.is_extended_id or raw.dlc != 8 or f.reserved:
            return fail("Malformed executor response")
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            continue
        if done:
            return fail("Response after DONE")
        if kind in ("ACK", "NACK", "DONE") and decoded.command_code != command:
            return fail("Overlapping response: command mismatch")
        if kind == "NACK":
            code = decoded.error_code
            return fail(f"NACK {ERROR_NAMES.get(code, f'0x{code:04X}')}", code)
        if kind == "ACK":
            if ack or f.src != node_id:
                return fail("Duplicate or wrong-source ACK")
            ack = True
            if tx_time and raw.timestamp:
                ack_ms = (raw.timestamp - tx_time) * 1000
        elif kind == "DATA":
            if not ack or f.src != node_id:
                return fail("DATA without matching ACK")
            payload = decoded.payload
            sequence = decoded.sequence
            if command in (0xF001, 0xF004):
                sequences = (0, 1, 0x82) if command == 0xF001 else (0, 0x81)
                if len(chunks) >= len(sequences) or sequence != sequences[len(chunks)]:
                    return fail("Invalid UID fragment sequence")
                chunks.append(payload)
            else:
                if sequence != 0x80:
                    return fail("Expected standalone DATA with sequence 80")
                chunks.append(payload)
                if command in (0xF102, 0xF104):
                    if serial is not None:
                        return fail("Duplicate compact ID DATA")
                    serial = payload
                elif command == 0xF101:
                    if count is not None or payload[0] > 8 or any(payload[1:]):
                        return fail("Invalid scan DATA")
                    count = payload[0]
                elif command in (0x9010, 0x9011):
                    ch = payload[0] if command == 0x9010 else channel
                    offset = 1 if command == 0x9010 else 0
                    if (
                        ch not in range(8)
                        or ch in temperatures
                        or any(payload[offset + 2 :])
                    ):
                        return fail("Invalid or duplicate temperature channel")
                    temperatures[ch] = struct.unpack_from("<h", payload, offset)[0] / 10
                elif command == 0xF007:
                    metric, value = struct.unpack("<HI", payload)
                    if metric not in range(1, 19) or metric in metrics:
                        return fail("Invalid or duplicate metric")
                    metrics[metric] = value
                else:
                    return fail("Unexpected DATA for command")
        elif kind == "DONE":
            expected = count if command == 0xF101 else selector
            if not ack or f.src != reply_node or decoded.payload[0] != expected:
                return fail("Invalid DONE source/selector or missing ACK/DATA")
            done = True
            if tx_time and raw.timestamp:
                done_ms = (raw.timestamp - tx_time) * 1000

    if not done:
        return fail("No complete response within exchange window")
    if command in (0x9010, 0x9011) and not temperatures:
        return fail("DONE without temperature DATA")
    if command in (0xF102, 0xF104) and serial is None:
        return fail("DONE without compact ID DATA")
    if command == 0xF007 and len(metrics) != 18:
        return fail("Incomplete F007: expected all 18 metrics")
    if command in (0xF001, 0xF004):
        if len(chunks) != (3 if command == 0xF001 else 2):
            return fail("Incomplete UID fragments")
        blob = b"".join(chunks)
        if command == 0xF001:
            if blob[0] != 2 or blob[3] != 8 or any(blob[16:]):
                return fail("Invalid Thermo identity")
            uid = blob[4:16]
        else:
            uid = blob
    return ThermoExchange(
        True,
        "DONE",
        temperatures,
        serial,
        count,
        tuple(metrics.items()),
        uid,
        ack_ms=ack_ms,
        done_ms=done_ms,
    )
