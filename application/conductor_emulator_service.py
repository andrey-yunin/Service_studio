from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import struct

from domain.adapter_models import AdapterConfig
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import (
    CAN_MSG_TYPE_ACK,
    CAN_MSG_TYPE_DATA_DONE_LOG,
    CAN_MSG_TYPE_NACK,
    CAN_SUB_TYPE_DATA,
    CAN_SUB_TYPE_DONE,
    NO_LOCAL_LABEL,
    NOT_DECODED,
    build_can_id,
    parse_can_id,
)
from infrastructure.socketcan_broadcast import SocketCanBroadcastPort, BroadcastExchangeResult


CMD_GET_DEVICE_INFO = 0xF001
ADDR_BROADCAST = 0x00
ADDR_CONDUCTOR_EMULATOR = 0x10
PRIORITY_HIGH = 0
MSG_TYPE_COMMAND = 0

ROLE_BY_DEVICE_TYPE = {
    0x01: "Step Motors",
    0x02: "Thermo",
    0x03: "Fluidics",
    0x04: "Photometer",
    0x05: "Scanner",
}



@dataclass(frozen=True)
class SystemScanResult:
    ok: bool
    responders: dict[int, dict] = field(default_factory=dict)
    frames: tuple[RawCanFrame, ...] = ()
    error: str = ""


class ConductorEmulatorService:
    def __init__(self, broadcast_port: SocketCanBroadcastPort | None = None):
        self.broadcast_port = broadcast_port or SocketCanBroadcastPort()

    async def system_scan(self, config: AdapterConfig, window_ms: int) -> SystemScanResult:
        try:
            cfg = config.validated()
            tx_frame = RawCanFrame(
                arbitration_id=build_can_id(
                    PRIORITY_HIGH,
                    MSG_TYPE_COMMAND,
                    ADDR_BROADCAST,
                    ADDR_CONDUCTOR_EMULATOR,
                ),
                data=struct.pack("<H", CMD_GET_DEVICE_INFO) + bytes(6),
                is_extended_id=True,
            )

            exchange = await self.broadcast_port.exchange(cfg.interface, tx_frame, window_ms)
            responders = parse_system_scan_responders(exchange.frames)
            return SystemScanResult(
                ok=exchange.ok,
                responders=responders,
                frames=exchange.frames,
                error=exchange.error,
            )
        except Exception as exc:
            return SystemScanResult(ok=False, error=str(exc))

    async def send_command(
        self, interface: str, node_id: int, cmd_code: int, channel: int, param: int
    ) -> BroadcastExchangeResult:
        try:
            # Payload: [0-1] CMD (LE), [2] CH, [3-6] PARAM (LE), [7] RSV
            payload = bytearray(8)
            payload[0] = cmd_code & 0xFF
            payload[1] = (cmd_code >> 8) & 0xFF
            payload[2] = channel
            payload[3] = param & 0xFF
            payload[4] = (param >> 8) & 0xFF
            payload[5] = (param >> 16) & 0xFF
            payload[6] = (param >> 24) & 0xFF
            payload[7] = 0x00

            tx_frame = RawCanFrame(
                arbitration_id=build_can_id(
                    PRIORITY_HIGH,
                    MSG_TYPE_COMMAND,
                    node_id,
                    ADDR_CONDUCTOR_EMULATOR,
                ),
                data=bytes(payload),
                is_extended_id=True,
            )

            # Wait 150ms for ACK response from the pump board
            exchange = await self.broadcast_port.exchange(interface, tx_frame, 150)
            return BroadcastExchangeResult(
                ok=exchange.ok,
                frames=exchange.frames,
                error=exchange.error,
            )
        except Exception as exc:
            return BroadcastExchangeResult(ok=False, error=str(exc))


def parse_system_scan_responders(frames: tuple[RawCanFrame, ...]) -> dict[int, dict]:
    buffers: dict[int, bytearray] = {}
    responders: dict[int, dict] = {}

    for raw in frames:
        if not raw.is_extended_id:
            continue

        fields = parse_can_id(raw.arbitration_id)
        if fields.dst != ADDR_CONDUCTOR_EMULATOR:
            continue
        if fields.src in (ADDR_BROADCAST, ADDR_CONDUCTOR_EMULATOR):
            continue

        if fields.msg_type == CAN_MSG_TYPE_ACK:
            command = _read_u16(raw.data, 0)
            if command != CMD_GET_DEVICE_INFO:
                continue
            responders[fields.src] = _merge_responder(
                responders.get(fields.src),
                fields.src,
                status="ACK",
                timestamp=raw.timestamp,
            )
            continue

        if fields.msg_type == CAN_MSG_TYPE_NACK:
            command = _read_u16(raw.data, 0)
            if command != CMD_GET_DEVICE_INFO:
                continue
            error_code = _read_u16(raw.data, 2)
            error_text = f"NACK 0x{error_code:04X}" if error_code is not None else "NACK"
            responders[fields.src] = _merge_responder(
                responders.get(fields.src),
                fields.src,
                status=error_text,
                timestamp=raw.timestamp,
            )
            continue

        if fields.msg_type != CAN_MSG_TYPE_DATA_DONE_LOG or not raw.data:
            continue

        subtype = raw.data[0]
        if subtype == CAN_SUB_TYPE_DATA:
            buffers.setdefault(fields.src, bytearray()).extend(raw.data[2:])
            responders[fields.src] = _merge_responder(
                responders.get(fields.src),
                fields.src,
                payload=bytes(buffers[fields.src]),
                status="DATA",
                timestamp=raw.timestamp,
            )
            continue

        if subtype == CAN_SUB_TYPE_DONE:
            command = _read_u16(raw.data, 1)
            if command not in (CMD_GET_DEVICE_INFO, None):
                continue
            responders[fields.src] = _merge_responder(
                responders.get(fields.src),
                fields.src,
                payload=bytes(buffers.get(fields.src, b"")),
                status="DONE",
                timestamp=raw.timestamp,
            )

    return dict(sorted(responders.items()))


def _merge_responder(
    existing: dict | None,
    node_id: int,
    payload: bytes | None = None,
    status: str = "DONE",
    timestamp: float = 0.0,
) -> dict:
    info = dict(existing or {})
    if payload:
        info.update(_decode_device_info(node_id, payload))
    else:
        info.setdefault("addr", node_id)
        info.setdefault("role", NO_LOCAL_LABEL)
        info.setdefault("type_id", None)
        info.setdefault("fw_version", NOT_DECODED)
        info.setdefault("channels", NOT_DECODED)

    info["status"] = status
    info["last_seen"] = _timestamp_text(timestamp)
    return info


def _decode_device_info(node_id: int, payload: bytes) -> dict:
    type_id = payload[0] if len(payload) >= 1 else None
    fw_version = NOT_DECODED
    if len(payload) >= 3:
        fw_version = f"{payload[1]}.{payload[2]}"

    channels = payload[3] if len(payload) >= 4 else NOT_DECODED
    return {
        "addr": node_id,
        "type_id": type_id,
        "role": ROLE_BY_DEVICE_TYPE.get(type_id, NO_LOCAL_LABEL),
        "fw_version": fw_version,
        "channels": channels,
    }


def _read_u16(data: bytes, offset: int) -> int | None:
    if len(data) < offset + 2:
        return None
    return struct.unpack_from("<H", data, offset)[0]


def _timestamp_text(timestamp: float) -> str:
    if timestamp <= 0:
        return NOT_DECODED
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")
