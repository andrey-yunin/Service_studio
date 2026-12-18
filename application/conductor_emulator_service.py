from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import struct
from typing import Awaitable, Callable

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
from domain.executor_profiles import EXECUTOR_PROFILES
from domain.motion import MOTION_COMMANDS, motion_request


CMD_GET_DEVICE_INFO = 0xF001
ADDR_BROADCAST = 0x00
ADDR_CONDUCTOR_EMULATOR = 0x10
PRIORITY_HIGH = 0
MSG_TYPE_COMMAND = 0

# Sweep every allocated instance; DeviceType still comes from validated F001.
SEQUENTIAL_POLL_ADDRESSES = tuple(
    base + offset for base in range(0x20, 0x91, 0x10) for offset in range(16)
)
SEQUENTIAL_POLL_WINDOW_MS = 25

ROLE_BY_DEVICE_TYPE = {key: profile.role for key, profile in EXECUTOR_PROFILES.items()}



@dataclass(frozen=True)
class SystemScanResult:
    ok: bool
    responders: dict[int, dict] = field(default_factory=dict)
    frames: tuple[RawCanFrame, ...] = ()
    error: str = ""


class ConductorEmulatorService:
    def __init__(self, broadcast_port: SocketCanBroadcastPort | None = None):
        self.broadcast_port = broadcast_port or SocketCanBroadcastPort()
        self._exchange_lock = asyncio.Lock()

    async def _exchange(self, *args, **kwargs):
        # DATA has no command code: locally initiated exchanges must not overlap.
        async with self._exchange_lock:
            return await self.broadcast_port.exchange(*args, **kwargs)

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

            exchange = await self._exchange(cfg.interface, tx_frame, window_ms)
            responders = parse_system_scan_responders(exchange.frames)
            return SystemScanResult(
                ok=exchange.ok,
                responders=responders,
                frames=exchange.frames,
                error=exchange.error,
            )
        except Exception as exc:
            return SystemScanResult(ok=False, error=str(exc))

    async def sequential_poll(
        self,
        config: AdapterConfig,
        addresses: tuple[int, ...] = SEQUENTIAL_POLL_ADDRESSES,
        per_addr_window_ms: int = SEQUENTIAL_POLL_WINDOW_MS,
        progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> SystemScanResult:
        try:
            cfg = config.validated()
            responders: dict[int, dict] = {}
            all_frames: list[RawCanFrame] = []
            failures: list[str] = []
            done = 0
            for addr in addresses:
                if addr == ADDR_CONDUCTOR_EMULATOR:
                    continue
                done += 1
                tx_frame = RawCanFrame(
                    arbitration_id=build_can_id(
                        PRIORITY_HIGH,
                        MSG_TYPE_COMMAND,
                        addr,
                        ADDR_CONDUCTOR_EMULATOR,
                    ),
                    data=struct.pack("<H", CMD_GET_DEVICE_INFO) + bytes(6),
                    is_extended_id=True,
                )
                exchange = await self._exchange(
                    cfg.interface,
                    tx_frame,
                    per_addr_window_ms,
                    stop_after_done=CMD_GET_DEVICE_INFO,
                )
                all_frames.extend(exchange.frames)
                if exchange.ok:
                    responders.update(parse_system_scan_responders(exchange.frames))
                else:
                    failures.append(f"0x{addr:02X}: {exchange.error}")
                if progress is not None:
                    await progress(done, len(responders))
            return SystemScanResult(
                ok=not failures,
                responders=responders,
                frames=tuple(all_frames),
                error="; ".join(failures),
            )
        except Exception as exc:
            return SystemScanResult(ok=False, error=str(exc))

    async def send_sensor_command(self, interface, node, command, resource=0,
                                  param=0, *, window_ms=1000, on_frame=None):
        """Stream ordered frames onto the event loop while retaining TX ownership.

        Search uses an explicit bench capture window, never the legacy 150 ms
        command window. Window expiry does not cancel a search on the MCU.
        """
        from domain.sensor import sensor_request
        try:
            frame = RawCanFrame(
                build_can_id(PRIORITY_HIGH, MSG_TYPE_COMMAND, node, ADDR_CONDUCTOR_EMULATOR),
                sensor_request(node, command, resource, param))
            options = {"stop_after_done": command}
            if on_frame is not None:
                loop = asyncio.get_running_loop()
                options["on_frame"] = lambda raw: loop.call_soon_threadsafe(on_frame, raw)
            return await self._exchange(interface, frame, window_ms, **options)
        except Exception as exc:
            return BroadcastExchangeResult(False, error=str(exc))

    async def send_photometer_command(self, interface, node, cmd_code, channel=0,
                                      data0=0, *, window_ms=1000, on_frame=None):
        """Directed Photometer command: SCAN/SCAN_CHANNELS return channel DATA frames."""
        try:
            payload = struct.pack("<HBB4x", cmd_code, channel & 0xFF, data0 & 0xFF)
            frame = RawCanFrame(
                build_can_id(PRIORITY_HIGH, MSG_TYPE_COMMAND, node, ADDR_CONDUCTOR_EMULATOR),
                payload)
            options = {"stop_after_done": cmd_code}
            if on_frame is not None:
                loop = asyncio.get_running_loop()
                options["on_frame"] = lambda raw: loop.call_soon_threadsafe(on_frame, raw)
            return await self._exchange(interface, frame, window_ms, **options)
        except Exception as exc:
            return BroadcastExchangeResult(False, error=str(exc))

    async def send_command(
        self, interface: str, node_id: int, cmd_code: int, channel: int, param: int,
        *, window_ms: int = 150, complete_response: bool = False,
        motion_speed: int | None = None,
    ) -> BroadcastExchangeResult:
        try:
            # Payload: [0-1] CMD (LE), [2] CH, [3-6] PARAM (LE), [7] RSV
            payload = bytearray(8)
            payload[0] = cmd_code & 0xFF
            payload[1] = (cmd_code >> 8) & 0xFF
            payload[2] = param if cmd_code == 0xF005 else channel
            payload[3] = param & 0xFF
            payload[4] = (param >> 8) & 0xFF
            payload[5] = (param >> 16) & 0xFF
            payload[6] = (param >> 24) & 0xFF
            payload[7] = 0x00
            if cmd_code == 0xF005:
                payload[3:7] = bytes(4)
            if cmd_code == 0xF020:
                if channel != 0 or param != 0:
                    raise ValueError("GET_DIAG_CAPS has no parameters")
                payload = struct.pack("<H", cmd_code) + bytes(6)
            elif cmd_code == 0xF021:
                if channel != 0 or not isinstance(param, int) or not 0 <= param <= 0xFFFFFF:
                    raise ValueError("GET_DIAG_BLOCK requires block16/index8 and zero flags")
                payload = struct.pack("<HHB3x", cmd_code, param & 0xFFFF, param >> 16)
            if cmd_code in (0x0603, 0x0604):
                if channel or param:
                    raise ValueError("Scanner revision/BEEP has no parameters")
                payload[2:8] = bytes(6)
            if cmd_code == 0x0601:
                # Scanner timeout is uint16 at bytes 2..3, not generic param3..6.
                if not 0 <= param <= 65535:
                    raise ValueError("Scanner timeout must fit uint16 seconds")
                payload[2:8] = struct.pack("<H", param) + bytes(4)
            if cmd_code in MOTION_COMMANDS:
                payload = motion_request(node_id, cmd_code, channel, param, motion_speed)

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

            # Capture the immediate executor response; transport success alone
            # does not establish DONE or a valid domain status.
            options = {"stop_after_done": cmd_code} if complete_response else {}
            exchange = await self._exchange(interface, tx_frame, window_ms, **options)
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

    # Every known executor uses the same complete F001 validation. Metadata
    # from a partial DATA buffer is diagnostic only, never confirmed identity.
    from domain.common_services import parse_service_exchange
    from domain.executor_profiles import EXECUTOR_PROFILES
    for node, info in responders.items():
        type_id = info.get("type_id")
        profile = EXECUTOR_PROFILES.get(type_id)
        result = parse_service_exchange(frames, node, CMD_GET_DEVICE_INFO,
                                        device_type=type_id, channels=profile.channels if profile else None)
        address_valid = (profile is None or profile.address_base <= node <= profile.address_last)
        if result.ok and address_valid:
            info.update(result.identity)
            info["role"] = ROLE_BY_DEVICE_TYPE.get(info["type_id"], NO_LOCAL_LABEL)
        else:
            info.update(type_id=None, role=NO_LOCAL_LABEL, channels=NOT_DECODED,
                        fw_version=NOT_DECODED,
                        status=result.message if not result.ok else "NodeID outside assigned family")
            info.pop("uid", None)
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
