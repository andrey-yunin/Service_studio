import logging
import serial
import threading
import time
from PySide6.QtCore import QObject, Signal

TYPE_NAMES = {
    0x00: "NACK",
    0x01: "ACK",
    0x02: "DONE",
    0x03: "DATA",
    0x04: "ERROR",
}

COMMAND_NAMES = {
    0x1000: "GET_STATUS",
    0x1001: "RESET",
    0x1002: "INIT",
    0x1003: "GET_VERSION",
    0x1004: "SET_DATETIME",
    0x1005: "GET_DATETIME",
    0x1010: "EMERGENCY_STOP",
    0x2000: "DISPENSER_WASH",
    0x2100: "DISPENSER_ASPIRATE",
    0x2200: "DISPENSER_DISPENSE",
    0x3100: "MIXER_MIX",
    0x4000: "WASH_STATION_WASH",
    0x4100: "WASH_STATION_FILL",
    0x5000: "REAGENT_ROTATE",
    0x5110: "SAMPLE_ROTATE",
    0x6000: "PHOTOMETER_SCAN_ALL",
    0x6100: "PHOTOMETER_SCAN_SINGLE",
    0x6200: "PHOTOMETER_CALIBRATE",
    0x6300: "PHOTOMETER_GET_WAVELENGTHS",
    0x8000: "THERMO_GET_TEMP_LEGACY",
    0x9010: "SENSOR_GET_ALL_TEMPS",
    0x9011: "SENSOR_GET_TEMP",
    0x7700: "TEST_FLUIDICS_RECIPE",
}


class HostEmulatorService(QObject):
    log_received = Signal(str, str)  # text, direction ("TX", "RX", "INFO", "ERROR")
    state_changed = Signal(bool)     # connected

    def __init__(self):
        super().__init__()
        self.serial_port = None
        self.is_connected = False
        self._listener_thread = None
        self._stop_event = threading.Event()

    def connect(self, port: str, baudrate: int) -> bool:
        if self.is_connected:
            self.disconnect()
        
        try:
            self.serial_port = serial.Serial(port, baudrate, timeout=0.1)
            self.is_connected = True
            self._stop_event.clear()
            self._listener_thread = threading.Thread(target=self._listen_loop, daemon=True)
            self._listener_thread.start()
            self.log_received.emit(f"Successfully connected to {port} at {baudrate} baud.", "INFO")
            self.state_changed.emit(True)
            return True
        except Exception as e:
            logging.error(f"Host Emulator connection failed: {e}")
            self.log_received.emit(f"Failed to connect to {port}: {e}", "ERROR")
            self.state_changed.emit(False)
            return False

    def disconnect(self):
        if not self.is_connected:
            return
        
        self._stop_event.set()
        if self._listener_thread:
            self._listener_thread.join(timeout=1.0)
            self._listener_thread = None
            
        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.close()
            except Exception:
                pass
        self.serial_port = None
        self.is_connected = False
        self.log_received.emit("Disconnected.", "INFO")
        self.state_changed.emit(False)

    def send_command(self, cmd_code: int, params: bytes = b""):
        if not self.is_connected or not self.serial_port:
            self.log_received.emit("Cannot send: not connected.", "ERROR")
            return
            
        try:
            # Build command packet
            header = b"CM>"
            command_bytes = cmd_code.to_bytes(2, "big")
            crc_payload = command_bytes + params
            payload_len = len(crc_payload) + 1  # payload + crc byte
            crc = self._calculate_crc(crc_payload).to_bytes(1, "big")
            packet = header + payload_len.to_bytes(2, "big") + crc_payload + crc
            
            self.serial_port.write(packet)
            self.serial_port.flush()
            
            cmd_name = COMMAND_NAMES.get(cmd_code, f"0x{cmd_code:04X}")
            param_hex = params.hex(' ').upper() if params else "None"
            self.log_received.emit(f"Sent COMMAND {cmd_name} with params={param_hex} [Raw: {packet.hex(' ').upper()}]", "TX")
        except Exception as e:
            self.log_received.emit(f"Send error: {e}", "ERROR")

    def _calculate_crc(self, data: bytes) -> int:
        crc = 0
        for byte in data:
            crc ^= byte
        return crc

    def _parse_response_packet(self, raw_data: bytes) -> tuple[dict | None, bytes]:
        if len(raw_data) < 8 or not raw_data.startswith(b"CM>"):
            return None, raw_data

        try:
            payload_len = int.from_bytes(raw_data[3:5], "big")
            if len(raw_data) < 5 + payload_len:
                return None, raw_data

            packet_payload = raw_data[5 : 5 + payload_len]
            command_code = int.from_bytes(packet_payload[0:2], "big")
            response_type = packet_payload[2]
            status = int.from_bytes(packet_payload[3:5], "big")
            data = packet_payload[5:-1]

            received_crc = packet_payload[-1]
            calculated_crc = self._calculate_crc(packet_payload[:-1])
            if calculated_crc != received_crc:
                return {
                    "error": True,
                    "message": f"CRC mismatch: expected 0x{calculated_crc:02X}, got 0x{received_crc:02X}",
                    "raw": raw_data[: 5 + payload_len],
                }, raw_data[5 + payload_len :]

            return {
                "error": False,
                "command_code": command_code,
                "response_type": response_type,
                "status": status,
                "data": data,
                "raw": raw_data[: 5 + payload_len],
            }, raw_data[5 + payload_len :]
        except Exception:
            return None, raw_data

    def _handle_parsed_response(self, response: dict):
        if response.get("error"):
            self.log_received.emit(f"Packet Error: {response['message']} (Raw: {response['raw'].hex(' ').upper()})", "ERROR")
            return
            
        cmd_code = response["command_code"]
        resp_type = response["response_type"]
        status = response["status"]
        data = response["data"]
        
        cmd_name = COMMAND_NAMES.get(cmd_code, f"0x{cmd_code:04X}")
        type_name = TYPE_NAMES.get(resp_type, f"TYPE_0x{resp_type:02X}")
        
        if resp_type == 0x03:  # DATA
            # We display status and the hex data payload
            detail = f"status=0x{status:04X} payload={data.hex(' ').upper()}"
            
            # Decoders for specific system status commands
            if cmd_code == 0x1003 and len(data) >= 4:
                major = data[0]
                minor = data[1]
                build = int.from_bytes(data[2:4], "big")
                date_str = data[4:].decode("utf-8", errors="ignore")
                detail += f" [Decoded: FW v{major}.{minor} Build {build} Date {date_str}]"
            elif cmd_code == 0x1000 and len(data) >= 3:
                state_val = data[0]
                err_val = int.from_bytes(data[1:3], "big")
                states = {0: "Off", 1: "Ready", 2: "Busy", 3: "Error"}
                state_name = states.get(state_val, f"Unknown ({state_val})")
                detail += f" [Decoded: state={state_name}, error_code=0x{err_val:04X}]"
        else:
            detail = f"status=0x{status:04X}"
            
        log_msg = f"{type_name} cmd={cmd_name} ({detail}) [Raw: {response['raw'].hex(' ').upper()}]"
        self.log_received.emit(log_msg, "RX")

    def _listen_loop(self):
        buffer = b""
        while not self._stop_event.is_set():
            if not self.serial_port or not self.serial_port.is_open:
                break
            try:
                data = self.serial_port.read(64)
                if not data:
                    time.sleep(0.01)
                    continue
                
                buffer += data
                
                while True:
                    cm_index = buffer.find(b"CM>")
                    if cm_index >= 0:
                        if cm_index > 0:
                            # Log any text before CM> (e.g. bootloader or printfs)
                            text = buffer[:cm_index].decode("utf-8", errors="ignore").strip()
                            if text:
                                self.log_received.emit(text, "INFO")
                            buffer = buffer[cm_index:]
                        
                        response, remaining = self._parse_response_packet(buffer)
                        if response is None:
                            # Not complete packet, wait for more data
                            break
                        
                        self._handle_parsed_response(response)
                        buffer = remaining
                        continue
                    
                    # No CM> found. Look for newline-terminated text
                    newline_index = buffer.find(b"\n")
                    if newline_index < 0:
                        break
                    
                    text = buffer[:newline_index].decode("utf-8", errors="ignore").strip()
                    if text:
                        self.log_received.emit(text, "INFO")
                    buffer = buffer[newline_index + 1 :]
                    
            except Exception as e:
                # Do not notify if we are intentionally stopping
                if not self._stop_event.is_set():
                    self.log_received.emit(f"Read error: {e}", "ERROR")
                break
        self.state_changed.emit(False)
