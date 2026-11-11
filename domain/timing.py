"""Capture windows and poll cadence in one place, each traced to its source.

Service and background-read values follow `DDS-240_ECOSYSTEM_STANDARD.md`,
section "Предлагаемый общий стартовый профиль (PROPOSED)": ACK timeout 100 ms,
background read completion 1000 ms (counted from the send and including the ACK
wait; terminal DONE/NACK), F007 period 10000 ms. That table is PROPOSED, not
AGREED, and its numbers are not yet copied into firmware or global config.

Scanner values follow `SCANNER.md` §6.2 and §8 (firmware behaviour).

Values without a documented contract are marked as such instead of being
presented as normative.
"""

# Background/cached read completion, including the ACK wait (contract row).
SERVICE_WINDOW_MS = 1000

# Thermo measurement commands F101-F105: the contract gives no value; this is
# the previous Studio value and remains unconfirmed by any contract.
THERMO_MEASUREMENT_WINDOW_MS = 2000

# Sensor cached read/status: the same contract completion row as services.
SENSOR_DOMAIN_WINDOW_MS = 1000

# Scanner 0601: preparation budget plus the read timeout in seconds (SCANNER.md §6.2).
SCANNER_PREP_MS = 6000
SCANNER_READ_DEFAULT_SEC = 4

# Scanner 0603/0604: fixed 3 s engine capture (SCANNER.md §8, firmware).
SCANNER_CAPTURE_MS = 3000
# The contract defines no scanner window, so the capture is extended by the
# generic completion timeout to let the terminal frame reach the host.
SCANNER_CAPTURE_MARGIN_MS = SERVICE_WINDOW_MS

# Extended diagnostics F007 cadence (contract row).
POLL_PERIOD_MS = 10_000


def scanner_window_ms(command_code: int, param: int) -> int:
    if command_code == 0x0601:
        return SCANNER_PREP_MS + (param or SCANNER_READ_DEFAULT_SEC) * 1000
    return SCANNER_CAPTURE_MS + SCANNER_CAPTURE_MARGIN_MS
