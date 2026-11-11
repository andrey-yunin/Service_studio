from domain.timing import (
    POLL_PERIOD_MS, SCANNER_CAPTURE_MS, SCANNER_CAPTURE_MARGIN_MS, SCANNER_PREP_MS,
    SENSOR_DOMAIN_WINDOW_MS, SERVICE_WINDOW_MS, THERMO_MEASUREMENT_WINDOW_MS,
    scanner_window_ms)


def test_scanner_windows_follow_the_firmware_contract():
    assert scanner_window_ms(0x0601, 0) == 10_000
    assert scanner_window_ms(0x0601, 3) == 9_000
    assert scanner_window_ms(0x0601, 10) == 16_000
    assert scanner_window_ms(0x0603, 0) == 4_000
    assert scanner_window_ms(0x0604, 5) == 4_000


def test_service_windows_follow_the_ecosystem_profile():
    assert SERVICE_WINDOW_MS == 1_000
    assert SENSOR_DOMAIN_WINDOW_MS == SERVICE_WINDOW_MS
    assert POLL_PERIOD_MS == 10_000
    assert SCANNER_CAPTURE_MARGIN_MS == SERVICE_WINDOW_MS


def test_thermo_measurement_window_is_not_contract_derived():
    assert THERMO_MEASUREMENT_WINDOW_MS == 2_000


def test_scanner_budget_stays_firmware_derived():
    assert SCANNER_PREP_MS == 6_000
    assert SCANNER_CAPTURE_MS == 3_000
