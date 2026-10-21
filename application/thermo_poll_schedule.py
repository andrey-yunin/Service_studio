"""ThermoMonitor cadence from STM32H723_mother_board (not a full MCU model).

Source: App/Inc/Dispatcher/thermo_monitor.h and
App/Src/Dispatcher/thermo_monitor.c, ThermoMonitor_Run/HandleDone.
The monitor retains the deadline while blocked and resets it on successful DONE.
Tests compare the constants with firmware to expose subsequent divergence.
"""
from dataclasses import dataclass

THERMO_POLL_PERIOD_MS = 2000
MONITOR_TICK_MS = 100


@dataclass
class ThermoPollSchedule:
    last_cycle_ms: int
    period_ms: int = THERMO_POLL_PERIOD_MS
    active: bool = False

    def start_if_due(self, now_ms: int, blocked: bool) -> bool:
        if self.active or blocked or now_ms - self.last_cycle_ms < self.period_ms:
            return False
        self.last_cycle_ms = now_ms
        self.active = True
        return True

    def finish(self, now_ms: int, successful_done: bool) -> None:
        if not self.active:
            return
        if successful_done:
            self.last_cycle_ms = now_ms
        self.active = False
