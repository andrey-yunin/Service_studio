import asyncio
import logging
from typing import Dict


MOCK_EXECUTORS: dict[int, dict] = {
    0x80: {
        "addr": 0x80,
        "type_id": 0x07,
        "role": "Heater/Cooler",
        "fw_version": "1.0",
        "channels": 4,
        "status": "Online",
        "uid": "HEATER-COOLER-MOCK-UID",
        "last_seen": "mock",
    },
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
    0x70: {
        "addr": 0x70,
        "type_id": 0x06,
        "role": "LLD",
        "fw_version": "1.0",
        "channels": 1,
        "status": "Online",
        "uid": "LLD-MOCK-UID",
        "last_seen": "mock",
    },
}


class DiscoveryManager:
    def __init__(self):
        self.discovered_nodes: Dict[int, dict] = {}

    async def scan_bus(self) -> Dict[int, dict]:
        self.discovered_nodes.clear()
        self.discovered_nodes.update(
            {k: dict(v) for k, v in MOCK_EXECUTORS.items()}
        )
        logging.info(
            "Mock scan complete: %d responder(s).", len(self.discovered_nodes)
        )
        await asyncio.sleep(0.5)
        return self.discovered_nodes
