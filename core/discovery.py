import asyncio
import struct
import logging
from typing import Dict
from core.protocol import CanCmd


MOCK_EXECUTORS = {
    0x20: {
        "addr": 0x20,
        "type_id": 0x01,
        "role": "Step Motors",
        "fw_version": "1.0",
        "channels": 8,
        "status": "Online",
        "uid": "MOTION-MOCK-UID",
        "last_seen": "mock",
    },
    0x30: {
        "addr": 0x30,
        "type_id": 0x03,
        "role": "Fluidics",
        "fw_version": "1.1",
        "channels": 16,
        "status": "Online",
        "uid": "FLUIDICS-MOCK-UID",
        "last_seen": "mock",
    },
    0x40: {
        "addr": 0x40,
        "type_id": 0x02,
        "role": "Thermo",
        "fw_version": "1.2",
        "channels": 8,
        "status": "Online",
        "uid": "THERMO-MOCK-UID",
        "last_seen": "mock",
    },
    0x50: {
        "addr": 0x50,
        "type_id": 0x04,
        "role": "Photometer",
        "fw_version": "0.8",
        "channels": 8,
        "status": "Online",
        "uid": "PHOTOMETER-MOCK-UID",
        "last_seen": "mock",
    },
}

ROLE_BY_DEVICE_TYPE = {
    0x01: "Step Motors",
    0x02: "Thermo",
    0x03: "Fluidics",
    0x04: "Photometer",
}

CHANNELS_BY_DEVICE_TYPE = {
    0x01: 8,
    0x02: 8,
    0x03: 16,
    0x04: 8,
}

class DiscoveryManager:
    def __init__(self, transaction_manager):
        self.tm = transaction_manager
        self.discovered_nodes: Dict[int, dict] = {}

    async def scan_bus(self, start_addr=0x02, end_addr=0x7F):
        self.discovered_nodes.clear()
        logging.info("Initiating Network Discovery...")
        
        # Если шина не подключена или это 'virtual', мы не ждем реальных тайм-аутов
        if not self.tm.transport.bus or self.tm.transport.interface == 'virtual':
            self.discovered_nodes.update(MOCK_EXECUTORS)
            logging.info("Virtual/Mock mode active. Nodes added instantly.")
            await asyncio.sleep(0.5) # Небольшая пауза для эффекта работы
            return self.discovered_nodes

        # Реальное сканирование (для socketcan/pcan)
        semaphore = asyncio.Semaphore(10)
        async def sem_probe(addr):
            async with semaphore:
                return await self._probe_node(addr)

        await asyncio.gather(*(sem_probe(addr) for addr in range(start_addr, end_addr + 1)))
        return self.discovered_nodes

    async def _probe_node(self, addr):
        result = await self.tm.send_command(addr, CanCmd.SRV_GET_DEVICE_INFO, timeout=0.5)
        
        if result["status"] == "OK":
            data = result["data"]
            if len(data) >= 4:
                # Парсим базовый ответ: Type ID, FW Version
                # Напомню структуру из симулятора: SubType(1) + Seq(1) + TypeID(1) + FW(2) + ...
                # TransactionManager уже убрал SubType и Seq из data
                type_id = data[0]
                fw_ver = struct.unpack("<H", data[1:3])[0]
                
                info = {
                    "addr": addr,
                    "type_id": type_id,
                    "role": ROLE_BY_DEVICE_TYPE.get(type_id, "Executor"),
                    "fw_version": f"{fw_ver >> 8}.{fw_ver & 0xFF}",
                    "channels": CHANNELS_BY_DEVICE_TYPE.get(type_id, "not decoded"),
                    "status": "Online",
                    "last_seen": "scan",
                }
                self.discovered_nodes[addr] = info
                logging.info(f"Found Node at 0x{addr:02X}: Type=0x{type_id:02X}, FW={info['fw_version']}")
                return info
        return None
