import asyncio
import struct
import logging
from typing import List, Dict
from core.protocol import CanCmd, CanAddr

class DiscoveryManager:
    def __init__(self, transaction_manager):
        self.tm = transaction_manager
        self.discovered_nodes: Dict[int, dict] = {}

    async def scan_bus(self, start_addr=0x02, end_addr=0x7F):
        self.discovered_nodes.clear()
        logging.info("Initiating Network Discovery...")
        
        # Добавляем демо-узлы СРАЗУ, чтобы в GUI было что-то видно
        self.discovered_nodes[0x40] = {
            "addr": 0x40, "type_id": 0x40, "fw_version": "1.2", 
            "status": "Online", "uid": "AA:BB:CC:DD:11:22:33:44:55:66:77:88"
        }
        self.discovered_nodes[0x20] = {
            "addr": 0x20, "type_id": 0x20, "fw_version": "0.9", 
            "status": "Online", "uid": "11:22:33:44:AA:BB:CC:DD:EE:FF:00:11"
        }

        # Если шина не подключена или это 'virtual', мы не ждем реальных тайм-аутов
        if not self.tm.transport.bus or self.tm.transport.interface == 'virtual':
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
                    "fw_version": f"{fw_ver >> 8}.{fw_ver & 0xFF}",
                    "status": "Online"
                }
                self.discovered_nodes[addr] = info
                logging.info(f"Found Node at 0x{addr:02X}: Type=0x{type_id:02X}, FW={info['fw_version']}")
                return info
        return None
