"""Read-only UART use case, independent of widgets and CAN transport.

The caller submits requests through the existing Conductor command path and
passes validated ServiceResult objects back. That path owns capture, timeout,
serialization and ACK/DATA/DONE/NACK validation; this service owns only the
multi-request diagnostic procedure. One instance is one consumer/session.
"""
from domain.executor_profiles import EXECUTOR_PROFILES
from domain.uart_diagnostics import (
    UART_PROFILES, UartBlockResult, UartDiagnosticState, select_uart_blocks,
)


class UartDiagnosticsService:
    def __init__(self, send_request, publish):
        self._send_request = send_request
        self._publish = publish
        self.state = None
        self._pending = None
        self._blocks = ()
        self._missing = ()
        self._position = 0
        self._profile = None

    @property
    def busy(self):
        return self._pending is not None

    def invalidate(self):
        """Drop session state on identity/reset/close; does not cancel hardware."""
        self._pending = None
        self.state = None
        self._blocks = ()
        self._missing = ()
        self._position = 0
        self._profile = None

    def start(self, node, device_type, index=0, *, mock=False):
        if self.busy:
            return False
        self.invalidate()
        self.state = UartDiagnosticState(node, device_type, index, "pending", "")
        if mock:
            self._finish("mock", "Mock: запрос не отправлен.")
            return False
        self._profile = UART_PROFILES.get(device_type)
        if self._profile is None:
            self._finish("unsupported", "Для этого DeviceType нет реализованного UART-контракта. "
                         "Состояние RX неизвестно; требуется поддержка в прошивке.")
            return False
        if not isinstance(node, int) or not 1 <= node <= 127 or node == 0x10:
            self._finish("error", "Некорректный адрес исполнителя.")
            return False
        if index not in self._profile.indices:
            self._finish("unsupported", "Этот UART index пока не поддерживается контрактом прошивки.")
            return False
        executor = EXECUTOR_PROFILES.get(device_type)
        if executor is not None and not executor.address_base <= node <= executor.address_last:
            self._finish("error", "Адрес вне семейства этого DeviceType.")
            return False
        self._request(0xF020, 0, "Проверка поддерживаемых UART-блоков…")
        return True

    def _set_state(self, status, message, blocks=None):
        old = self.state
        self.state = UartDiagnosticState(old.node, old.device_type, old.index, status,
                                         message, old.blocks if blocks is None else blocks)
        self._publish(self.state)

    def _finish(self, status, message):
        self._pending = None
        self._set_state(status, message)

    def _request(self, command, param, message):
        self._pending = (self.state.node, command, param)
        self._set_state("pending", message)
        try:
            self._send_request(self.state.node, command, 0, param)
        except Exception as exc:
            self._finish("error", f"Запрос диагностики не отправлен: {exc}")

    def accept(self, node, command, param, result):
        if self._pending != (node, command, param):
            return False
        if not result.ok:
            prefix = "\n\n".join(b.text for b in self.state.blocks)
            self._finish("error", (prefix + "\n\n" if prefix else "") +
                         "Диагностика не получена: " + result.message)
            return True
        try:
            if command == 0xF020:
                self._blocks, self._missing = select_uart_blocks(self._profile, result.diagnostic_records)
            else:
                block = self._blocks[self._position]
                records = tuple(result.diagnostic_records)
                decoded = UartBlockResult(block.selector, records, block.formatter(records, self.state.index))
                old = self.state
                self.state = UartDiagnosticState(old.node, old.device_type, old.index,
                                                "pending", old.message, old.blocks + (decoded,))
                self._position += 1
        except ValueError as exc:
            self._finish("error", f"Диагностика отклонена: {exc}")
            return True
        if self._position < len(self._blocks):
            block = self._blocks[self._position]
            message = "\n\n".join(b.text for b in self.state.blocks)
            self._request(0xF021, block.selector | self.state.index << 16,
                          (message + "\n\n" if message else "") + f"Чтение {block.name}…")
        else:
            message = "\n\n".join([b.text for b in self.state.blocks] + list(self._missing))
            self._finish("partial" if self._missing else "complete", message)
        return True
