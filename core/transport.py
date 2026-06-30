import can
import logging

class CanTransport:
    """
    Абстракция над физическим CAN-адаптером через python-can.
    """
    def __init__(self, interface='virtual', channel='vcan0', bitrate=500000):
        self.interface = interface
        self.channel = channel
        self.bitrate = bitrate
        self.bus = None

    def connect(self):
        try:
            self.bus = can.interface.Bus(
                interface=self.interface,
                channel=self.channel,
                bitrate=self.bitrate
            )
            logging.info(f"Connected to {self.interface}:{self.channel}")
            return True
        except Exception as e:
            logging.error(f"Failed to connect: {e}")
            return False

    def disconnect(self):
        if self.bus:
            self.bus.shutdown()
            self.bus = None

    def send(self, msg: can.Message):
        if self.bus:
            self.bus.send(msg)

    def recv(self, timeout=0.1):
        if self.bus:
            return self.bus.recv(timeout)
        return None
