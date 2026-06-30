import can
import time
import struct
import logging
from core.protocol import (
    CanPriority, CanMsgType, CanSubType, CanAddr, 
    CanCmd, CanError, build_can_id, parse_can_id
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s [SIM] %(message)s')

class ExecutorSimulator:
    def __init__(self, interface='virtual', channel='vcan0', node_id=0x40):
        self.interface = interface
        self.channel = channel
        self.node_id = node_id
        self.bus = None
        self.uid = [0xAA, 0xBB, 0xCC, 0xDD, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]
        
    def start(self):
        try:
            self.bus = can.interface.Bus(interface=self.interface, channel=self.channel, bitrate=500000)
            logging.info(f"Simulator started on {self.channel} with NodeID 0x{self.node_id:02X}")
            self.run_loop()
        except Exception as e:
            logging.error(f"Failed to start simulator: {e}")

    def send_msg(self, msg_type, dst, data):
        can_id = build_can_id(CanPriority.NORMAL, msg_type, dst, self.node_id)
        msg = can.Message(arbitration_id=can_id, data=data, is_extended_id=True)
        self.bus.send(msg)

    def run_loop(self):
        while True:
            msg = self.bus.recv(1.0)
            if msg:
                header = parse_can_id(msg.arbitration_id)
                # Фильтруем сообщения не нам (и не широковещательные)
                if header["dst"] != self.node_id and header["dst"] != CanAddr.BROADCAST:
                    continue
                
                if header["msg_type"] == CanMsgType.COMMAND:
                    self.handle_command(msg, header)

    def handle_command(self, msg, header):
        cmd_code = struct.unpack("<H", msg.data[0:2])[0]
        logging.info(f"Received Command: 0x{cmd_code:04X} from 0x{header['src']:02X}")
        
        # 1. Сначала всегда ACK
        self.send_ack(cmd_code, header["src"])
        
        # 2. Логика обработки конкретных команд
        if cmd_code == CanCmd.SRV_GET_DEVICE_INFO:
            self.handle_get_info(header["src"])
        elif cmd_code == CanCmd.SRV_REBOOT:
            magic = struct.unpack("<H", msg.data[2:4])[0]
            if magic == 0xDEAD:
                logging.info("REBOOTING... (simulated)")
            else:
                self.send_nack(cmd_code, CanError.INVALID_KEY, header["src"])
        
        # 3. В конце DONE (если не было ошибки)
        # Для простоты шлем сразу
        self.send_done(cmd_code, header["src"])

    def send_ack(self, cmd_code, dst):
        data = struct.pack("<H", cmd_code) + b"\x00\x00"
        self.send_msg(CanMsgType.ACK, dst, data)

    def send_nack(self, cmd_code, error_code, dst):
        data = struct.pack("<HH", cmd_code, error_code)
        self.send_msg(CanMsgType.NACK, dst, data)

    def send_done(self, cmd_code, dst):
        data = struct.pack("<BH", CanSubType.DONE, cmd_code)
        self.send_msg(CanMsgType.DATA_DONE_LOG, dst, data)

    def handle_get_info(self, dst):
        # DATA: Type ID (1), FW (2), UID (12)
        # В DDS-240 DATA разбивается на пакеты. Для теста упростим до одного пакета 
        # (хотя в реальности их будет несколько).
        payload = struct.pack("<B B H", CanSubType.DATA, 0x80, 0x40) # EOT=1, Type=0x40
        payload += struct.pack("<H", 0x0100) # FW 1.0
        self.send_msg(CanMsgType.DATA_DONE_LOG, dst, payload)

if __name__ == "__main__":
    sim = ExecutorSimulator()
    sim.start()
