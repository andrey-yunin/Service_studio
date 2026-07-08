import asyncio
import can
import struct
import logging
from typing import Dict, Optional, List

from domain.dds240_decoder import (
    CAN_MSG_TYPE_ACK,
    CAN_MSG_TYPE_NACK,
    CAN_MSG_TYPE_DATA_DONE_LOG,
    CAN_SUB_TYPE_DONE,
    CAN_SUB_TYPE_DATA,
    CAN_ADDR_HOST,
    build_can_id,
    parse_can_id,
)


PRIORITY_HIGH = 0
MSG_TYPE_COMMAND = 0


class Transaction:
    def __init__(self, cmd_code: int, dst: int):
        self.cmd_code = cmd_code
        self.dst = dst
        self.ack_received: asyncio.Future = asyncio.Future()
        self.done_received: asyncio.Future = asyncio.Future()
        self.data_frames: List[bytes] = []
        self.error_code: Optional[int] = None


class TransactionManager:
    def __init__(self, bus: can.BusABC, host_id: int = CAN_ADDR_HOST):
        self.bus = bus
        self.host_id = host_id
        self.active_transactions: Dict[int, Transaction] = {}
        self._lock = asyncio.Lock()

    def _get_key(self, dst: int, cmd_code: int) -> int:
        return (dst << 16) | cmd_code

    async def process_incoming(self, msg: can.Message):
        header = parse_can_id(msg.arbitration_id)
        if header.dst != self.host_id:
            return

        msg_type = header.msg_type
        src = header.src

        if msg_type == CAN_MSG_TYPE_ACK:
            cmd_code = struct.unpack("<H", msg.data[0:2])[0]
            key = self._get_key(src, cmd_code)
            if key in self.active_transactions:
                self.active_transactions[key].ack_received.set_result(True)

        elif msg_type == CAN_MSG_TYPE_NACK:
            cmd_code, err = struct.unpack("<HH", msg.data[0:4])
            key = self._get_key(src, cmd_code)
            if key in self.active_transactions:
                self.active_transactions[key].error_code = err
                if not self.active_transactions[key].ack_received.done():
                    self.active_transactions[key].ack_received.set_result(False)

        elif msg_type == CAN_MSG_TYPE_DATA_DONE_LOG:
            if not msg.data:
                return
            sub_type = msg.data[0]
            if sub_type == CAN_SUB_TYPE_DONE:
                cmd_code = struct.unpack("<H", msg.data[1:3])[0]
                key = self._get_key(src, cmd_code)
                if key in self.active_transactions:
                    self.active_transactions[key].done_received.set_result(True)

            elif sub_type == CAN_SUB_TYPE_DATA:
                for key, trans in self.active_transactions.items():
                    if (key >> 16) == src:
                        trans.data_frames.append(msg.data[2:])
                        break

    async def send_command(
        self, dst: int, cmd_code: int, data: bytes = b"", timeout: float = 1.0
    ) -> dict:
        key = self._get_key(dst, cmd_code)
        trans = Transaction(cmd_code, dst)

        async with self._lock:
            self.active_transactions[key] = trans

        try:
            can_id = build_can_id(PRIORITY_HIGH, MSG_TYPE_COMMAND, dst, self.host_id)
            payload = struct.pack("<H", cmd_code) + data
            msg = can.Message(arbitration_id=can_id, data=payload, is_extended_id=True)
            self.bus.send(msg)

            try:
                await asyncio.wait_for(trans.ack_received, timeout=0.2)
                if not trans.ack_received.result():
                    return {"status": "NACK", "error": trans.error_code}
            except asyncio.TimeoutError:
                return {"status": "TIMEOUT_ACK"}

            try:
                await asyncio.wait_for(trans.done_received, timeout=timeout)
                return {
                    "status": "OK",
                    "data": b"".join(trans.data_frames),
                }
            except asyncio.TimeoutError:
                return {"status": "TIMEOUT_DONE"}

        finally:
            async with self._lock:
                if key in self.active_transactions:
                    del self.active_transactions[key]
