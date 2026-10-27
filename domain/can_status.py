"""Common F007 contract, mirrored from ecosystem dds240_global_config.h.

Only definitions are shared. Each transaction owns its received values and
validates them through DONE; unknown IDs are retained for forward compatibility.
"""

from dataclasses import dataclass
import struct
from types import MappingProxyType

from domain.dds240_decoder import CMD_SRV_GET_STATUS, decode_frame, error_name


@dataclass(frozen=True)
class MetricDefinition:
    symbol: str
    name: str
    required: bool = True


METRICS = MappingProxyType({
    0x0001: MetricDefinition("CAN_STATUS_RX_TOTAL", "RX_TOTAL"),
    0x0002: MetricDefinition("CAN_STATUS_TX_TOTAL", "TX_TOTAL"),
    0x0003: MetricDefinition("CAN_STATUS_RX_QUEUE_OVERFLOW", "RX_Q_OVF"),
    0x0004: MetricDefinition("CAN_STATUS_TX_QUEUE_OVERFLOW", "TX_Q_OVF"),
    0x0005: MetricDefinition("CAN_STATUS_DISPATCHER_OVERFLOW", "DISPATCH_OVF"),
    0x0006: MetricDefinition("CAN_STATUS_DROP_NOT_EXT", "DROP_NOT_EXT"),
    0x0007: MetricDefinition("CAN_STATUS_DROP_WRONG_DST", "DROP_WRONG_DST"),
    0x0008: MetricDefinition("CAN_STATUS_DROP_WRONG_TYPE", "DROP_WRONG_TYPE"),
    0x0009: MetricDefinition("CAN_STATUS_DROP_WRONG_DLC", "DROP_WRONG_DLC"),
    0x000A: MetricDefinition("CAN_STATUS_TX_MAILBOX_TIMEOUT", "TX_MB_TOUT"),
    0x000B: MetricDefinition("CAN_STATUS_TX_HAL_ERROR", "TX_HAL_ERR"),
    0x000C: MetricDefinition("CAN_STATUS_ERROR_CALLBACK", "ERR_CB"),
    0x000D: MetricDefinition("CAN_STATUS_ERROR_WARNING", "ERR_WARN"),
    0x000E: MetricDefinition("CAN_STATUS_ERROR_PASSIVE", "ERR_PASSIVE"),
    0x000F: MetricDefinition("CAN_STATUS_BUS_OFF", "BUS_OFF"),
    0x0010: MetricDefinition("CAN_STATUS_LAST_HAL_ERROR", "LAST_HAL_ERR"),
    0x0011: MetricDefinition("CAN_STATUS_LAST_ESR", "LAST_ESR"),
    0x0012: MetricDefinition("CAN_STATUS_APP_QUEUE_OVERFLOW", "APP_Q_OVF"),
})
REQUIRED_METRICS = frozenset(key for key, definition in METRICS.items() if definition.required)


def metric_name(metric_id):
    definition = METRICS.get(metric_id)
    return definition.name if definition else f"0x{metric_id:04X}"


@dataclass(frozen=True)
class CanStatusResult:
    ok: bool
    message: str
    metrics: tuple[tuple[int, int], ...] = ()
    error_code: int | None = None
    ack_ms: float | None = None
    done_ms: float | None = None


class CanStatusTransaction:
    def __init__(self, node):
        self.node = node
        self.ack = self.terminal = self.ok = False
        self.error = ""
        self.message = "Awaiting ACK"
        self.metrics = {}
        self.last_metric = None
        self.error_code = self.ack_ms = self.done_ms = self.tx_time = None

    def fail(self, message):
        self.ok = False
        if not self.error:
            self.error = self.message = message

    def feed(self, raw):
        self.last_metric = None
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None:
            return False
        if (fields.src == 0x10 and fields.dst == self.node
                and decoded.frame_type == "COMMAND"
                and decoded.command_code == CMD_SRV_GET_STATUS):
            self.tx_time = raw.timestamp
            return False
        if fields.src != self.node or fields.dst != 0x10:
            return False
        kind = decoded.frame_type
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            return False
        if raw.dlc != 8 or fields.reserved:
            self.fail("Malformed F007 response")
            return True
        # A previous finite domain operation can finish during service polling.
        if kind in ("DONE", "NACK") and decoded.command_code != CMD_SRV_GET_STATUS:
            return False
        if kind == "ACK" and decoded.command_code != CMD_SRV_GET_STATUS:
            self.fail("Overlapping response: command mismatch")
        elif self.terminal:
            self.fail("F007 response after terminal DONE/NACK")
        elif self.error:
            pass
        elif kind == "ACK":
            if self.ack or any(raw.data[2:]):
                self.fail("Invalid or duplicate F007 ACK")
            else:
                self.ack = True
                self.message = "ACK; awaiting F007 metrics and DONE"
                if self.tx_time is not None and raw.timestamp:
                    self.ack_ms = (raw.timestamp - self.tx_time) * 1000
        elif kind == "NACK":
            self.terminal = True
            if any(raw.data[4:]):
                self.fail("Invalid F007 NACK")
            else:
                self.error_code = decoded.error_code
                self.fail(f"NACK {error_name(self.error_code)}")
        elif kind == "DATA":
            if not self.ack or decoded.sequence != 0x80:
                self.fail("Invalid F007 DATA order/sequence")
            else:
                metric, value = struct.unpack("<HI", decoded.payload)
                if metric in self.metrics:
                    self.fail(f"Duplicate F007 metric 0x{metric:04X}")
                else:
                    self.metrics[metric] = value
                    self.last_metric = (metric, value)
        elif kind == "DONE":
            self.terminal = True
            if not self.ack or any(decoded.payload):
                self.fail("Invalid F007 DONE selector/padding or missing ACK")
            else:
                missing = REQUIRED_METRICS.difference(self.metrics)
                if missing:
                    self.fail("Incomplete F007: missing " + ", ".join(
                        f"0x{metric:04X}" for metric in sorted(missing)))
                else:
                    self.ok = True
                    self.message = "DONE"
                    if self.tx_time is not None and raw.timestamp:
                        self.done_ms = (raw.timestamp - self.tx_time) * 1000
        return True

    def result(self):
        message = self.error or (self.message if self.terminal else
                                "No complete F007 response within exchange window")
        return CanStatusResult(self.ok, message, tuple(self.metrics.items()),
                               self.error_code, self.ack_ms, self.done_ms)


def parse_can_status_exchange(frames, node):
    transaction = CanStatusTransaction(node)
    for raw in frames:
        transaction.feed(raw)
    return transaction.result()
