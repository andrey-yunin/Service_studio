from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import select
import socket
import struct
import time
from typing import Callable

from domain.can_frame import FrameDirection, RawCanFrame


CAN_EFF_FLAG = 0x80000000
CAN_SFF_MASK = 0x000007FF
CAN_EFF_MASK = 0x1FFFFFFF
CAN_MTU = 16
CAN_FRAME_STRUCT = struct.Struct("=IB3x8s")


@dataclass(frozen=True)
class BroadcastExchangeResult:
    ok: bool
    frames: tuple[RawCanFrame, ...] = ()
    error: str = ""


class SocketCanBroadcastPort:
    def __init__(self, send_timeout_s: float = 0.2):
        self.send_timeout_s = send_timeout_s

    async def exchange(
        self,
        interface: str,
        tx_frame: RawCanFrame,
        window_ms: int,
        stop_after_done: int | None = None,
        on_frame: Callable[[RawCanFrame], None] | None = None,
    ) -> BroadcastExchangeResult:
        return await asyncio.to_thread(
            self._exchange_sync, interface, tx_frame, window_ms, stop_after_done, on_frame
        )

    def _exchange_sync(
        self,
        interface: str,
        tx_frame: RawCanFrame,
        window_ms: int,
        stop_after_done: int | None = None,
        on_frame: Callable[[RawCanFrame], None] | None = None,
    ) -> BroadcastExchangeResult:
        sock: socket.socket | None = None
        try:
            sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
            sock.bind((interface,))
        except Exception as exc:
            return BroadcastExchangeResult(ok=False, error=str(exc))

        frames: list[RawCanFrame] = []
        try:
            stamped_tx = replace(
                tx_frame,
                timestamp=time.time(),
                channel=interface,
                direction=FrameDirection.TX,
            )
            sock.settimeout(self.send_timeout_s)
            sock.send(_pack_can_frame(stamped_tx))
            frames.append(stamped_tx)
            if on_frame is not None:
                on_frame(stamped_tx)

            sock.setblocking(False)
            deadline = time.monotonic() + max(window_ms, 0) / 1000.0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                readable, _, _ = select.select([sock], [], [], min(0.05, remaining))
                if not readable:
                    continue
                raw_frame = sock.recv(CAN_MTU)
                if len(raw_frame) < CAN_MTU:
                    continue
                received = _unpack_can_frame(raw_frame, interface)
                frames.append(received)
                if on_frame is not None:
                    on_frame(received)
                if stop_after_done is not None and _is_terminal_for(
                        received, stop_after_done, tx_frame):
                    break
        except Exception as exc:
            return BroadcastExchangeResult(ok=False, frames=tuple(frames), error=str(exc))
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass

        return BroadcastExchangeResult(ok=True, frames=tuple(frames))


def _pack_can_frame(raw: RawCanFrame) -> bytes:
    if raw.dlc > 8:
        raise ValueError(f"classic CAN frame payload is too long: {raw.dlc}")

    can_id = raw.arbitration_id
    if raw.is_extended_id:
        can_id = (can_id & CAN_EFF_MASK) | CAN_EFF_FLAG
    else:
        can_id &= CAN_SFF_MASK

    return CAN_FRAME_STRUCT.pack(can_id, raw.dlc, raw.data.ljust(8, b"\x00"))


def _unpack_can_frame(frame: bytes, default_channel: str) -> RawCanFrame:
    can_id, dlc, data = CAN_FRAME_STRUCT.unpack(frame[:CAN_MTU])
    is_extended_id = bool(can_id & CAN_EFF_FLAG)
    arbitration_id = can_id & (CAN_EFF_MASK if is_extended_id else CAN_SFF_MASK)
    return RawCanFrame(
        arbitration_id=arbitration_id,
        data=data[:dlc],
        timestamp=time.time(),
        channel=default_channel,
        is_extended_id=is_extended_id,
        direction=FrameDirection.RX,
    )


def _is_done_for(frame: RawCanFrame, command: int) -> bool:
    if not frame.is_extended_id or len(frame.data) < 3:
        return False
    if (frame.arbitration_id >> 24) & 0x03 != 0x03:  # DATA_DONE_LOG
        return False
    if frame.data[0] != 0x01:  # DONE
        return False
    return int.from_bytes(frame.data[1:3], "little") == command


def _is_terminal_for(frame: RawCanFrame, command: int, request: RawCanFrame) -> bool:
    """A different board's DONE must not terminate a directed exchange."""
    if not frame.is_extended_id or frame.dlc != 8:
        return False
    src = (frame.arbitration_id >> 8) & 0xFF
    dst = (frame.arbitration_id >> 16) & 0xFF
    request_dst = (request.arbitration_id >> 16) & 0xFF
    request_src = (request.arbitration_id >> 8) & 0xFF
    kind = (frame.arbitration_id >> 24) & 3
    if dst != request_src:
        return False
    if kind == 2:  # NACK terminates without DONE.
        return src == request_dst and int.from_bytes(frame.data[:2], "little") == command
    reply_src = request.data[2] if command == 0xF005 else request_dst
    return src == reply_src and _is_done_for(frame, command)
