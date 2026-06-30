from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import can

from domain.can_frame import FrameDirection, RawCanFrame


FrameCallback = Callable[[RawCanFrame], None | Awaitable[None]]


class PythonCanMonitor:
    def __init__(self, backend: str = "socketcan"):
        self.backend = backend
        self._bus: can.BusABC | None = None
        self._task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self, channel: str, on_frame: FrameCallback) -> None:
        if self._running:
            raise RuntimeError("CAN monitor is already running")

        self._bus = can.interface.Bus(interface=self.backend, channel=channel)
        self._running = True
        self._task = asyncio.create_task(self._read_loop(channel, on_frame))

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

        if self._bus is not None:
            self._bus.shutdown()
            self._bus = None

    async def _read_loop(self, channel: str, on_frame: FrameCallback) -> None:
        assert self._bus is not None
        while self._running:
            message = await asyncio.to_thread(self._bus.recv, 0.1)
            if message is None:
                continue

            raw = RawCanFrame(
                arbitration_id=message.arbitration_id,
                data=bytes(message.data),
                timestamp=message.timestamp,
                channel=message.channel or channel,
                is_extended_id=message.is_extended_id,
                direction=_message_direction(message),
            )
            result = on_frame(raw)
            if asyncio.iscoroutine(result):
                await result


def _message_direction(message: can.Message) -> FrameDirection:
    is_rx = getattr(message, "is_rx", None)
    if is_rx is True:
        return FrameDirection.RX
    if is_rx is False:
        return FrameDirection.TX
    return FrameDirection.UNKNOWN
