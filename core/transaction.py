import asyncio
import can
import struct
import logging
from typing import Dict, Optional, List
from core.protocol import (
    CanPriority, CanMsgType, CanSubType, CanAddr, 
    CanCmd, CanError, build_can_id, parse_can_id
)

class Transaction:
    def __init__(self, cmd_code: int, dst: int):
        self.cmd_code = cmd_code
        self.dst = dst
        self.ack_received = asyncio.Future()
        self.done_received = asyncio.Future()
        self.data_frames: List[bytes] = []
        self.error_code: Optional[int] = None

class TransactionManager:
    def __init__(self, transport, host_id=CanAddr.HOST):
        self.transport = transport
        self.host_id = host_id
        self.active_transactions: Dict[int, Transaction] = {} # key: (dst << 16 | cmd_code)
        self._lock = asyncio.Lock()

    def _get_key(self, dst: int, cmd_code: int) -> int:
        return (dst << 16) | cmd_code

    async def process_incoming(self, msg: can.Message):
        """
        Должен вызываться из цикла обработки CAN-сообщений.
        """
        header = parse_can_id(msg.arbitration_id)
        if header["dst"] != self.host_id:
            return

        msg_type = header["msg_type"]
        src = header["src"]

        if msg_type == CanMsgType.ACK:
            cmd_code = struct.unpack("<H", msg.data[0:2])[0]
            key = self._get_key(src, cmd_code)
            if key in self.active_transactions:
                self.active_transactions[key].ack_received.set_result(True)

        elif msg_type == CanMsgType.NACK:
            cmd_code, err = struct.unpack("<HH", msg.data[0:4])
            key = self._get_key(src, cmd_code)
            if key in self.active_transactions:
                self.active_transactions[key].error_code = err
                if not self.active_transactions[key].ack_received.done():
                    self.active_transactions[key].ack_received.set_result(False)

        elif msg_type == CanMsgType.DATA_DONE_LOG:
            sub_type = msg.data[0]
            if sub_type == CanSubType.DONE:
                cmd_code = struct.unpack("<H", msg.data[1:3])[0]
                key = self._get_key(src, cmd_code)
                if key in self.active_transactions:
                    self.active_transactions[key].done_received.set_result(True)
            
            elif sub_type == CanSubType.DATA:
                # В реальности нужно найти cmd_code. 
                # В DDS-240 DATA фрейм не содержит cmd_code, 
                # поэтому мы сопоставляем его с активной транзакцией для этого src.
                for key, trans in self.active_transactions.items():
                    if (key >> 16) == src:
                        trans.data_frames.append(msg.data[2:]) # Пропускаем SubType и Seq
                        break

    async def send_command(self, dst: int, cmd_code: int, data: bytes = b"", timeout=1.0):
        key = self._get_key(dst, cmd_code)
        trans = Transaction(cmd_code, dst)
        
        async with self._lock:
            self.active_transactions[key] = trans

        try:
            # Сборка CAN ID и отправка
            can_id = build_can_id(CanPriority.HIGH, CanMsgType.COMMAND, dst, self.host_id)
            payload = struct.pack("<H", cmd_code) + data
            msg = can.Message(arbitration_id=can_id, data=payload, is_extended_id=True)
            self.transport.send(msg)

            # 1. Ждем ACK
            try:
                await asyncio.wait_for(trans.ack_received, timeout=0.2)
                if not trans.ack_received.result():
                    return {"status": "NACK", "error": trans.error_code}
            except asyncio.TimeoutError:
                return {"status": "TIMEOUT_ACK"}

            # 2. Ждем DONE (если команда предполагает завершение)
            try:
                await asyncio.wait_for(trans.done_received, timeout=timeout)
                return {
                    "status": "OK", 
                    "data": b"".join(trans.data_frames)
                }
            except asyncio.TimeoutError:
                return {"status": "TIMEOUT_DONE"}

        finally:
            async with self._lock:
                if key in self.active_transactions:
                    del self.active_transactions[key]
