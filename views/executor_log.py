"""One parser/formatter entry point for every executor command panel."""

from datetime import datetime

from domain.can_status import metric_name
from domain.common_services import SERVICES, ServiceTransaction
from domain.dds240_decoder import command_name


def format_service_result(command, result):
    text = f"CHECK 0x{command:04X} {command_name(command)}: {result.message}"
    if result.ok and getattr(result, "uid", None) is not None:
        text += f" | UID={result.uid.hex().upper()}"
    if command == 0xF007:
        text += f" | received_metrics={len(result.metrics)}"
    for attr, label in (("ack_ms", "ACK"), ("done_ms", "DONE")):
        value = getattr(result, attr, None)
        if value is not None:
            text += f" | {label}={value:.3f} ms"
    return text


class ExecutorLog:
    def __init__(self, node, *, device_type=None, channels=None):
        self.node = node
        self.device_type, self.channels = device_type, channels
        self.service = None

    def format(self, decoded):
        """Filter by addresses, parse by transaction context, then format bytes.

        No DATA context is inferred from a device type or a UI last-command value.
        A standalone DATA without a matching request/ACK stays a raw frame.
        """
        f = decoded.id_fields
        if f is None:
            return None
        kind, command = decoded.frame_type, decoded.command_code
        if f.src == 0x10 and f.dst == self.node and kind == "COMMAND":
            self.service = (ServiceTransaction(
                self.node, command, decoded.raw.data[2] if command == 0xF005 and decoded.raw.dlc == 8 else 0,
                device_type=self.device_type, channels=self.channels) if command in SERVICES else None)
        reply = self.service.reply_node if self.service is not None else self.node
        request = f.src == 0x10 and f.dst == self.node
        response = f.dst == 0x10 and f.src in (self.node, reply)
        if not (request or response):
            return None
        # ACK identifies its command even if capture started after TX.
        if (response and kind == "ACK" and command in SERVICES
                and self.service is None):
            self.service = ServiceTransaction(self.node, command,
                                              device_type=self.device_type, channels=self.channels)
        consumed = self.service.feed(decoded.raw) if self.service is not None else False
        stamp = (datetime.fromtimestamp(decoded.raw.timestamp)
                 if decoded.raw.timestamp else datetime.now()).strftime("%H:%M:%S.%f")
        text = f"[{stamp}] {'TX' if request else 'RX'}: {decoded.description}"
        payload = decoded.payload
        if request or kind in ("ACK", "NACK"):
            text += f" data={decoded.raw.data.hex().upper()}"
        elif payload:
            text += f" data={payload.hex().upper()}"
        if kind == "DONE" and payload:
            text += f" | selector={payload[0]}"
        if consumed and kind == "DATA" and not self.service.error:
            if self.service.last_metric is not None:
                metric, value = self.service.last_metric
                text += f" | metric=0x{metric:04X} {metric_name(metric)}={value}"
            elif self.service.definition.sequences:
                text += f" | fragment={len(self.service.chunks) - 1}"
        if consumed and self.service.error:
            text += f" | validation={self.service.error}"
        return text
