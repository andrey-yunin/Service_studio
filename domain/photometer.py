"""Photometer wire contract for SCAN, SCAN_CHANNELS and SRV_SET_GAIN.

SCAN_CHANNELS returns one DATA frame per active channel. Every DATA uses the
same 0x80 sequence; the channel byte identifies the trace. A channel missing
from a complete capture stays missing: its raw value is never inferred or
zero-filled.

Scanned DATA byte 6 is the applied MCP41100 wiper code (protocol 1.10). The
wiper override lives on the service plane as 0xF401, never in a Conductor
recipe: gain is owned by the executor's calibration.
"""

from dataclasses import dataclass

from domain.dds240_decoder import decode_frame, error_name


CMD_PHOTOMETER_SCAN = 0x0401
CMD_PHOTOMETER_SCAN_CHANNELS = 0x0404
CMD_SRV_PHOTOMETER_SET_GAIN = 0xF401

# Legacy aliases kept while the 0x0404/0x0405 experiment is being retired.
CMD_PHOTOMETER_SCAN_ALL = CMD_PHOTOMETER_SCAN_CHANNELS
CMD_PHOTOMETER_SET_GAIN = CMD_SRV_PHOTOMETER_SET_GAIN

PHOTOMETER_CHANNEL_COUNT = 8
PHOTOMETER_SCAN_SEQUENCE = 0x80
PHOTOMETER_SCAN_DONE_SELECTOR = 0xFF
PHOTOMETER_ADC_MV_NUM = 5120
PHOTOMETER_ADC_MV_DEN = 65535

PHOTOMETER_WAVELENGTHS_NM = (340, 405, 450, 510, 546, 578, 630, 670)

SCAN_STATUS_NAMES = {
    0: "OK",
    1: "CAL_RECOMMENDED",
    2: "CAL_REQUIRED",
    3: "ADC_OVER_RANGE",
    4: "ADC_UNDER_RANGE",
    5: "LAMP_FAULT",
    6: "ADC_ERROR",
    7: "MCP_ERROR",
    8: "INVALID_WL_MASK",
    9: "BUSY",
    10: "NOT_READY",
}

COLOR_LIVE = "#1F8F3A"
COLOR_RANGE = "#B7791F"
COLOR_ERROR = "#B42318"
COLOR_UNKNOWN = "#777777"

SCAN_STATUS_COLORS = {
    0: COLOR_LIVE,
    1: COLOR_LIVE,
    2: COLOR_LIVE,
    3: COLOR_RANGE,
    4: COLOR_RANGE,
    5: COLOR_ERROR,
    6: COLOR_ERROR,
    7: COLOR_ERROR,
    8: COLOR_ERROR,
    9: COLOR_ERROR,
    10: COLOR_ERROR,
}

CALIBRATION_STATUSES = frozenset((1, 2))


def scan_status_name(status):
    return SCAN_STATUS_NAMES.get(status, "UNKNOWN")


def scan_status_color(status):
    return SCAN_STATUS_COLORS.get(status, COLOR_UNKNOWN)


def scan_status_is_live(status):
    """States 0/1/2 carry a valid live raw value; calibration is a badge."""
    return status in (0, 1, 2)


def calibration_badge(status):
    return "CAL" if status in CALIBRATION_STATUSES else ""


def raw_to_mv(raw):
    return raw * PHOTOMETER_ADC_MV_NUM / PHOTOMETER_ADC_MV_DEN


@dataclass(frozen=True)
class PhotometerReading:
    channel: int
    scan_status: int
    raw: int
    gain_code: int
    received_at: float | None = None

    @property
    def mv(self):
        return raw_to_mv(self.raw)


class PhotometerScanTransaction:
    """Validate a directed Photometer SCAN/SCAN_CHANNELS capture.

    The transaction never substitutes a value for a missing channel. Its owner
    decides whether an incomplete capture is displayed as unknown.
    """

    def __init__(self, node, command=CMD_PHOTOMETER_SCAN_CHANNELS, channel=None):
        if command not in (CMD_PHOTOMETER_SCAN, CMD_PHOTOMETER_SCAN_CHANNELS):
            raise ValueError("Unsupported Photometer scan command")
        if command == CMD_PHOTOMETER_SCAN:
            if channel is None or not 0 <= channel < PHOTOMETER_CHANNEL_COUNT:
                raise ValueError("Photometer SCAN channel must be 0..7")
            self.selector = channel
        else:
            self.selector = PHOTOMETER_SCAN_DONE_SELECTOR
        self.node, self.command, self.channel = node, command, channel
        self.ack = self.terminal = self.ok = False
        self.error = ""
        self.message = "Awaiting ACK"
        self.error_code = None
        self.error_name = ""
        self.readings = {}

    @property
    def data_count(self):
        return len(self.readings)

    def fail(self, message):
        self.error = self.message = message
        self.ok = False

    def feed(self, raw):
        """Return True for a consumed response; ignore unrelated bus traffic."""
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None or fields.dst != 0x10 or fields.src != self.node:
            return False
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            return False
        if raw.dlc != 8 or fields.reserved:
            self.fail("Malformed Photometer response")
            return True
        if kind == "ACK":
            if decoded.command_code != self.command:
                self.fail("Overlapping response: command mismatch")
                return True
        elif kind in ("DONE", "NACK") and decoded.command_code != self.command:
            return False  # A prior finite domain operation may finish here.
        if self.terminal:
            self.fail("Response after terminal DONE/NACK")
            return True
        if self.error:
            return True

        if kind == "ACK":
            if self.ack or any(raw.data[2:]):
                self.fail("Invalid or duplicate ACK")
            else:
                self.ack = True
                self.message = "ACK; awaiting result"
        elif kind == "NACK":
            self.terminal = True
            self.error_code = decoded.error_code
            self.error_name = error_name(decoded.error_code) if decoded.error_code is not None else ""
            if not self.ack or any(raw.data[4:]):
                self.fail("Invalid NACK or missing ACK")
            else:
                self.fail(f"NACK 0x{decoded.error_code:04X}: {self.error_name}")
        elif kind == "DATA":
            if not self.ack:
                self.fail("DATA without matching ACK")
            elif decoded.sequence != PHOTOMETER_SCAN_SEQUENCE:
                self.fail("Invalid Photometer DATA sequence")
            else:
                try:
                    self._data(decoded.payload, raw.timestamp)
                except ValueError as exc:
                    self.fail(str(exc))
        else:
            self.terminal = True
            if (not self.ack
                    or decoded.payload != bytes([self.selector, 0, 0, 0, 0])):
                self.fail("Invalid DONE source/selector or missing ACK")
            else:
                try:
                    self._finish()
                except ValueError as exc:
                    self.fail(str(exc))
                if not self.error:
                    self.ok = True
                    self.message = "DONE"
        return True

    def _data(self, payload, timestamp=0):
        if len(payload) != 6:
            raise ValueError("Photometer DATA payload must be six bytes")
        channel, status, raw_lo, raw_hi, gain, padding = payload
        if padding:
            raise ValueError("Photometer DATA padding must be zero")
        if channel >= PHOTOMETER_CHANNEL_COUNT:
            raise ValueError("Photometer channel must be 0..7")
        if self.command == CMD_PHOTOMETER_SCAN and channel != self.channel:
            raise ValueError("Photometer SCAN channel mismatch")
        if channel in self.readings:
            raise ValueError(f"Duplicate Photometer channel {channel}")
        raw_value = raw_lo | (raw_hi << 8)
        self.readings[channel] = PhotometerReading(
            channel, status, raw_value, gain,
            timestamp if timestamp > 0 else None)
        self.message = f"DATA ch{channel}: {scan_status_name(status)}"

    def _finish(self):
        if not self.readings:
            raise ValueError("DONE without Photometer DATA")
        if (self.command == CMD_PHOTOMETER_SCAN
                and self.channel not in self.readings):
            raise ValueError("DONE without the requested Photometer channel")


class PhotometerGainTransaction:
    """SET_GAIN is ACK followed by DONE(selector=channel) or a terminal NACK."""

    def __init__(self, node, channel, gain_code):
        if not 1 <= channel < PHOTOMETER_CHANNEL_COUNT:
            raise ValueError("Photometer SET_GAIN channel must be 1..7")
        if not 0 <= gain_code <= 0xFF:
            raise ValueError("Photometer gain must be 0..255")
        self.node, self.channel, self.gain_code = node, channel, gain_code
        self.ack = self.terminal = self.ok = False
        self.error = ""
        self.message = "Awaiting ACK"
        self.error_code = None
        self.error_name = ""

    def fail(self, message):
        self.error = self.message = message
        self.ok = False

    def feed(self, raw):
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None or fields.dst != 0x10 or fields.src != self.node:
            return False
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            return False
        if raw.dlc != 8 or fields.reserved:
            self.fail("Malformed Photometer response")
            return True
        if kind == "ACK":
            if decoded.command_code != CMD_PHOTOMETER_SET_GAIN:
                self.fail("Overlapping response: command mismatch")
                return True
        elif kind in ("DONE", "NACK") and decoded.command_code != CMD_PHOTOMETER_SET_GAIN:
            return False
        if self.terminal:
            self.fail("Response after terminal DONE/NACK")
            return True
        if self.error:
            return True

        if kind == "ACK":
            if self.ack or any(raw.data[2:]):
                self.fail("Invalid or duplicate ACK")
            else:
                self.ack = True
                self.message = "ACK; awaiting result"
        elif kind == "NACK":
            self.terminal = True
            self.error_code = decoded.error_code
            self.error_name = error_name(decoded.error_code) if decoded.error_code is not None else ""
            if not self.ack or any(raw.data[4:]):
                self.fail("Invalid NACK or missing ACK")
            else:
                self.fail(f"NACK 0x{decoded.error_code:04X}: {self.error_name}")
        elif kind == "DATA":
            self.fail("Unexpected SET_GAIN DATA")
        else:
            self.terminal = True
            if (not self.ack
                    or decoded.payload != bytes([self.channel, 0, 0, 0, 0])):
                self.fail("Invalid DONE source/selector or missing ACK")
            else:
                self.ok = True
                self.message = f"DONE; channel {self.channel} gain 0x{self.gain_code:02X}"
        return True
