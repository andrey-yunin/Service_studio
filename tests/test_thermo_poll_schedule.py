import re
from pathlib import Path

from application.thermo_poll_schedule import (
    ThermoPollSchedule, THERMO_POLL_PERIOD_MS, MONITOR_TICK_MS,
)


def test_constants_match_conductor_sources():
    root = Path(__file__).resolve().parents[2] / 'STM32H723_mother_board/App'
    pairs = [
        ('Inc/Dispatcher/thermo_monitor.h', 'THERMO_MONITOR_POLL_PERIOD_MS', THERMO_POLL_PERIOD_MS),
        ('Src/Tasks/task_jobs_monitor.c', 'JOBS_MONITOR_PERIOD_MS', MONITOR_TICK_MS),
    ]
    for path, name, expected in pairs:
        source = (root / path).read_text()
        match = re.search(r'^#define\s+' + name + r'\s+(\d+)U?\b', source, re.MULTILINE)
        assert match and int(match[1]) == expected, f'Conductor setting changed: {name}'


def test_busy_preserves_due_time_and_no_catchup_burst():
    schedule = ThermoPollSchedule(0)
    assert not schedule.start_if_due(1900, False)
    for now in range(2000, 6000, 100):
        assert not schedule.start_if_due(now, True)
    assert schedule.last_cycle_ms == 0
    assert schedule.start_if_due(6000, False)
    assert not schedule.start_if_due(6100, False)
    schedule.finish(6200, True)
    assert not schedule.start_if_due(8100, False)
    assert schedule.start_if_due(8200, False)


def test_failure_uses_attempt_time_not_completion():
    schedule = ThermoPollSchedule(0)
    assert schedule.start_if_due(2000, False)
    schedule.finish(3000, False)
    assert not schedule.start_if_due(3900, False)
    assert schedule.start_if_due(4000, False)


def test_service_completion_does_not_reset_poll_deadline():
    schedule = ThermoPollSchedule(0)
    schedule.finish(1900, True)
    assert schedule.start_if_due(2000, False)
