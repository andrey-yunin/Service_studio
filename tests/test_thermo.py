import asyncio
import os
import struct
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication

from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id
from domain.thermo import (
    parse_thermo_exchange,
    serial_to_rom,
    crc8,
    validate_rom,
    ThermoExchange,
)
from infrastructure.socketcan_broadcast import _is_terminal_for, BroadcastExchangeResult
from application.conductor_emulator_service import ConductorEmulatorService
from views.conductor_emulator_view import (
    ConductorEmulatorView,
    DeviceControlPanelDialog,
)
from views.participant_views import ThermoParticipantView


def rx(kind, data, node=0x40, timestamp=0):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), data, timestamp=timestamp)


def transaction(cmd, payloads=(), ch=0, node=0x40, seq=None):
    ack = rx(1, struct.pack("<H", cmd) + bytes(6), node, 1.01)
    data = tuple(
        rx(3, bytes([2, (seq[i] if seq else 0x80)]) + b.ljust(6, b"\0"), node)
        for i, b in enumerate(payloads)
    )
    done = rx(
        3, bytes([1]) + struct.pack("<H", cmd) + bytes([ch]) + bytes(4), node, 1.03
    )
    return (ack, *data, done)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_compact_serial_and_crc_roundtrip():
    serial = bytes.fromhex("102B1A47240B")
    for cmd in (0xF102, 0xF104):
        result = parse_thermo_exchange(
            transaction(cmd, [serial], ch=3, node=0x4F), 0x4F, cmd, 3
        )
        assert result.ok and result.serial == serial
    rom = serial_to_rom(serial)
    assert len(rom) == 8 and rom[0] == 0x28 and crc8(rom) == 0
    assert validate_rom(rom) == rom
    with pytest.raises(ValueError):
        validate_rom(rom[:-1] + bytes([rom[-1] ^ 1]))


@pytest.mark.parametrize(
    "cmd,seq,length", [(0xF001, [0, 1, 0x82], 18), (0xF004, [0, 0x81], 12)]
)
def test_fragmented_uid(cmd, seq, length):
    uid = bytes(range(12))
    blob = bytes([2, 1, 2, 8]) + uid + bytes(2) if cmd == 0xF001 else uid
    frames = transaction(cmd, [blob[i : i + 6] for i in range(0, length, 6)], seq=seq)
    assert parse_thermo_exchange(frames, 0x40, cmd, 0).uid == uid
    bad = (
        frames[0],
        replace(frames[1], data=b"\x02\x80" + frames[1].data[2:]),
        *frames[2:],
    )
    assert not parse_thermo_exchange(bad, 0x40, cmd, 0).ok


def test_partial_get_all_signed_and_timestamp():
    tx = RawCanFrame(
        build_can_id(0, 0, 0x40, 0x10), bytes.fromhex("1090000000000000"), timestamp=1
    )
    frames = (
        tx,
        *transaction(
            0x9010,
            [b"\x00" + struct.pack("<h", -15), b"\x02" + struct.pack("<h", 370)],
            ch=255,
        ),
    )
    result = parse_thermo_exchange(frames, 0x40, 0x9010, 0)
    assert result.ok and result.temperatures == {0: -1.5, 2: 37}
    assert result.ack_ms == pytest.approx(10) and result.done_ms == pytest.approx(30)


@pytest.mark.parametrize("code", [0xE400, 0xE401, 0xE402, 0xE403])
def test_ack_nack_terminal_not_timeout(code):
    ack = transaction(0x9011)[0]
    nack = rx(2, struct.pack("<HHI", 0x9011, code, 0))
    result = parse_thermo_exchange((ack, nack), 0x40, 0x9011, 0)
    assert not result.ok and result.error_code == code and "NACK" in result.message


@pytest.mark.parametrize(
    "alter",
    [
        lambda f: f[1:],
        lambda f: f[:-1],
        lambda f: (f[0], f[-1]),
        lambda f: (f[0], f[1], f[1], f[2]),
        lambda f: (f[0], f[2], f[1]),
        lambda f: (f[0], replace(f[1], data=f[1].data[:-1]), f[2]),
        lambda f: (f[0], replace(f[1], data=b"\x02\x00" + f[1].data[2:]), f[2]),
    ],
)
def test_reject_incomplete_invalid_or_legacy_id(alter):
    frames = transaction(0xF104, [bytes(range(6))], ch=1)
    assert not parse_thermo_exchange(alter(frames), 0x40, 0xF104, 1).ok


def test_f007_all_metrics_and_no_false_temperature():
    chunks = [struct.pack("<HI", k, k + 100) for k in range(1, 19)]
    result = parse_thermo_exchange(transaction(0xF007, chunks), 0x40, 0xF007, 0)
    assert result.ok and len(result.metrics) == 18 and not result.temperatures
    assert not parse_thermo_exchange(
        transaction(0xF007, chunks[:-1]), 0x40, 0xF007, 0
    ).ok


def test_transport_terminal_scoped_and_nack():
    request = RawCanFrame(
        build_can_id(0, 0, 0x40, 0x10), bytes.fromhex("0490030000000000")
    )
    done = transaction(0x9011, ch=3)[-1]
    assert _is_terminal_for(done, 0x9011, request)
    assert not _is_terminal_for(
        replace(done, arbitration_id=build_can_id(1, 3, 0x10, 0x41)), 0x9011, request
    )
    assert _is_terminal_for(
        rx(2, struct.pack("<HHI", 0x9011, 0xE401, 0)), 0x9011, request
    )


def test_node_reassignment_payload_and_source():
    class Port:
        async def exchange(self, interface, tx, window, **kw):
            assert tx.data == bytes.fromhex("05F04F0000000000")
            assert window == 2000 and kw["stop_after_done"] == 0xF005
            ack = transaction(0xF005)[0]
            done = transaction(0xF005, ch=0x4F, node=0x4F)[-1]
            assert _is_terminal_for(done, 0xF005, tx)
            return BroadcastExchangeResult(True, (tx, ack, done))

    async def run():
        result = await ConductorEmulatorService(Port()).send_command(
            "can0", 0x40, 0xF005, 0, 0x4F, window_ms=2000, complete_response=True
        )
        assert parse_thermo_exchange(result.frames, 0x40, 0xF005, 0, 0x4F).ok

    asyncio.run(run())


def test_partial_response_clears_old_value_but_not_rom(app):
    view = ThermoParticipantView()
    view.set_channel_rom(1, "102030405060")
    view.apply_exchange(0x9010, 0, ThermoExchange(True, "DONE", {0: 20, 1: 30}))
    view.apply_exchange(0x9010, 0, ThermoExchange(True, "DONE", {0: 21}))
    assert "30.0" not in view._map_widgets[1].text()
    assert "not returned" in view._map_widgets[1].text()
    assert view._roms[1] == "102030405060"
    view.apply_exchange(
        0x9011, 1, ThermoExchange(False, "NACK SENSOR_FAILURE", error_code=0xE400)
    )
    assert view._roms[1] == "102030405060"
    view.apply_exchange(
        0xF104, 1, ThermoExchange(False, "NACK SENSOR_NOT_FOUND", error_code=0xE401)
    )
    assert view._roms[1] is None


def test_dialog_compact_detect_poll_and_sequential_map(app):
    async def run():
        parent = ConductorEmulatorView()
        dialog = DeviceControlPanelDialog(0x40, {"type_id": 2}, parent)
        sent = []
        serial = bytes.fromhex("102B1A47240B")

        def reply(node, cmd, ch, param):
            sent.append((cmd, ch, param))
            outcome = ThermoExchange(
                True,
                "DONE",
                serial=serial if cmd in (0xF102, 0xF104) else None,
                scan_count=1 if cmd == 0xF101 else None,
            )
            parent.thermo_exchange_completed.emit(node, cmd, ch, outcome)

        parent.emulator_command_requested.connect(reply)
        await dialog._run_detect_all()
        assert dialog._detect_roms == [serial_to_rom(serial).hex().upper()]
        assert [c[0] for c in sent] == [0xF101, 0xF102]
        sent.clear()
        await dialog._run_write_map(2, serial_to_rom(serial))
        assert [c[0] for c in sent] == [0xF103, 0xF105, 0xF104]
        dialog._thermo_busy = True
        dialog._poll_temperatures()
        assert len(sent) == 3
        assert not dialog.temp_poll_timer.isActive()
        dialog.temp_poll_checkbox.setChecked(True)
        dialog.reject()
        assert not dialog.temp_poll_timer.isActive()

    asyncio.run(run())


def test_failed_first_map_phase_never_sends_second(app):
    async def run():
        parent = ConductorEmulatorView()
        dialog = DeviceControlPanelDialog(0x40, {"type_id": 2}, parent)
        sent = []

        def reject(node, cmd, ch, param):
            sent.append(cmd)
            parent.thermo_exchange_completed.emit(
                node, cmd, ch, ThermoExchange(False, "NACK", error_code=6)
            )

        parent.emulator_command_requested.connect(reject)
        await dialog._run_write_map(0, serial_to_rom(bytes(6)))
        assert sent == [0xF103]

    asyncio.run(run())


def test_controller_active_thermo_without_listen_at_new_address(app):
    from main import AppController
    from domain.adapter_models import AdapterConfig

    async def run():
        controller = AppController()
        controller.discovery.discovered_nodes[0x4F] = {"type_id": 2}
        participant = ThermoParticipantView()
        participant.current_node_id = 0x4F
        conductor = ConductorEmulatorView()
        workbench = SimpleNamespace(
            service=SimpleNamespace(
                config=AdapterConfig(), get_adapter_snapshot=lambda: None
            ),
            apply_current_config=lambda: True,
            auto_file_logging_enabled=lambda: False,
        )
        controller.window = SimpleNamespace(
            can_workbench_view=workbench,
            conductor_emulator_view=conductor,
            thermo_view=participant,
            statusBar=lambda: SimpleNamespace(showMessage=lambda s: None),
        )
        controller._scan_readiness_error = lambda *args: ""
        controller._record_active_command_frames = lambda frames: ()

        class Sender:
            async def send_command(self, *args, **kwargs):
                return BroadcastExchangeResult(
                    True, transaction(0x9011, [struct.pack("<h", 375)], ch=3, node=0x4F)
                )

        controller.conductor_emulator = Sender()
        events = []
        conductor.device_log_received.connect(lambda node, decoded: events.append(decoded.frame_type))
        conductor.thermo_exchange_completed.connect(lambda *args: events.append("SUMMARY"))
        await controller._run_thermo_command(0x4F, 0x9011, 3, 0)
        assert "37.5" in participant._map_widgets[3].text()
        assert events == ["ACK", "DATA", "DONE", "SUMMARY"]
        # A delayed passive copy must not append frames after the summary.
        from domain.dds240_decoder import decode_frame
        for raw in transaction(0x9011, [struct.pack("<h", 375)], ch=3, node=0x4F):
            controller.handle_can_frame_for_fluidics(SimpleNamespace(raw=raw, decoded=decode_frame(raw)))
        assert events == ["ACK", "DATA", "DONE", "SUMMARY"]

    asyncio.run(run())


def test_thermo_discovery_validates_fragments_and_uid():
    from application.conductor_emulator_service import parse_system_scan_responders

    blob = bytes([2, 1, 2, 8]) + bytes(range(12)) + bytes(2)
    frames = transaction(
        0xF001, [blob[i : i + 6] for i in (0, 6, 12)], node=0x4F, seq=[0, 1, 0x82]
    )
    info = parse_system_scan_responders(frames)[0x4F]
    assert info["uid"] == bytes(range(12)).hex().upper() and info["channels"] == 8
    assert parse_system_scan_responders(frames[:-1])[0x4F]["channels"] != 8


def test_dialog_changed_address_and_required_profile(app):
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x40, {"type_id": 2}, parent)
    parent._active_dialogs[0x40] = dialog
    dialog._thermo_requested_param = 0x4F
    dialog._on_thermo_exchange(0x40, 0xF005, 0, ThermoExchange(True, "DONE"))
    assert dialog.node_id == 0x4F and parent._active_dialogs[0x4F] is dialog
    assert 0x40 not in parent._active_dialogs
    dialog._on_thermo_exchange(
        0x4F, 0x9010, 0, ThermoExchange(True, "DONE", {0: 21, 2: 23, 3: 24})
    )
    assert "missing required: [1]" in dialog.thermo_summary.text()
    dialog._on_thermo_exchange(
        0x4F, 0x9010, 0, ThermoExchange(True, "DONE", dict.fromkeys(range(4), 20))
    )
    assert "channels 0–3 present" in dialog.thermo_summary.text()


def test_mock_mode_blocks_all_thermo_commands(app):
    from main import AppController

    controller = AppController()
    controller.discovery.discovered_nodes[0x40] = {"type_id": 2}
    conductor = ConductorEmulatorView()
    conductor.mock_mode_check.setChecked(True)
    controller.window = SimpleNamespace(conductor_emulator_view=conductor)
    replies = []
    conductor.thermo_exchange_completed.connect(lambda *args: replies.append(args[-1]))
    controller.handle_emulator_command(0x40, 0xF006, 0, 0xDEAD)
    assert len(replies) == 1 and not replies[0].ok and not controller._thermo_pending


def test_map_waits_for_done_and_close_prevents_second_phase(app):
    async def run():
        parent = ConductorEmulatorView()
        dialog = DeviceControlPanelDialog(0x40, {"type_id": 2}, parent)
        sent = []
        parent.emulator_command_requested.connect(lambda *args: sent.append(args))
        dialog._map_task = asyncio.create_task(
            dialog._run_write_map(0, serial_to_rom(bytes(6)))
        )
        await asyncio.sleep(0)
        assert [entry[1] for entry in sent] == [0xF103]
        dialog._poll_temperatures()
        assert len(sent) == 1
        dialog.reject()
        await asyncio.sleep(0)
        assert dialog._map_task.cancelled()
        parent.thermo_exchange_completed.emit(
            0x40, 0xF103, 0, ThermoExchange(True, "DONE")
        )
        assert len(sent) == 1

    asyncio.run(run())


@pytest.mark.parametrize('node', [0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80])
def test_panel_capture_order_and_other_node_isolation(app, node):
    from main import AppController
    from domain.dds240_decoder import decode_frame
    controller = AppController()
    conductor = ConductorEmulatorView()
    controller.window = SimpleNamespace(conductor_emulator_view=conductor)
    events = []
    conductor.device_log_received.connect(lambda addr, decoded: events.append((addr, decoded.frame_type)))
    frames = transaction(0xF004, [bytes(6)], node=node)
    controller._emit_panel_exchange(node, (frames[0], rx(1, bytes(8), node=0x99), *frames[1:]))
    assert events == [(node, decode_frame(raw).frame_type) for raw in frames]


def test_legacy_panel_keeps_late_passive_done(app):
    from main import AppController
    from domain.dds240_decoder import decode_frame
    controller = AppController()
    conductor = ConductorEmulatorView()
    controller.window = SimpleNamespace(conductor_emulator_view=conductor)
    controller._handle_fluidics_frames = lambda *args: None
    controller._handle_scanner_frames = lambda *args: None
    controller._handle_lld_frames = lambda *args: None
    events = []
    conductor.device_log_received.connect(lambda node, decoded: events.append((node, decoded.frame_type)))
    raw = transaction(0x0201, node=0x30)[-1]
    controller.handle_can_frame_for_fluidics(SimpleNamespace(raw=raw, decoded=decode_frame(raw)))
    assert events == [(0x30, 'DONE')]


def test_conductor_poll_defaults_and_busy_retry(app):
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x40, {'type_id': 2}, parent)
    now = [0]
    dialog._poll_clock_ms = lambda: now[0]
    sent = []
    parent.emulator_command_requested.connect(lambda *args: sent.append(args))
    assert dialog.temp_poll_interval.value() == 2000
    assert not dialog.temp_poll_interval.isEnabled()
    assert not dialog.poll_checkbox.isEnabled()
    dialog.poll_checkbox.setChecked(True)
    assert not dialog.poll_timer.isActive()
    dialog.temp_poll_checkbox.setChecked(True)
    assert dialog.temp_poll_timer.interval() == 100
    dialog._send_thermo(0xF007, 0, 0)  # manual service operation
    now[0] = 2000
    dialog._poll_temperatures()
    assert [x[1] for x in sent] == [0xF007]
    parent.thermo_exchange_completed.emit(0x40, 0xF007, 0, ThermoExchange(True, 'DONE'))
    now[0] = 2100
    dialog._poll_temperatures()
    assert [x[1] for x in sent] == [0xF007, 0x9010]
    now[0] = 2200
    parent.thermo_exchange_completed.emit(0x40, 0x9010, 0, ThermoExchange(True, 'DONE'))
    now[0] = 4100
    dialog._poll_temperatures()
    assert len(sent) == 2
    now[0] = 4200
    dialog._poll_temperatures()
    assert len(sent) == 3
    dialog.reject()
    now[0] = 10000
    dialog._poll_temperatures()
    assert len(sent) == 3


def test_poll_mode_change_stops_bench_timers_and_restores_firmware_period(app):
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x40, {'type_id': 2}, parent)
    dialog.thermo_bench_mode.setChecked(True)
    dialog.temp_poll_interval.setValue(1000)
    dialog.temp_poll_checkbox.setChecked(True)
    dialog.poll_checkbox.setChecked(True)
    assert dialog.temp_poll_timer.isActive() and dialog.poll_timer.isActive()
    dialog.thermo_bench_mode.setChecked(False)
    assert not dialog.temp_poll_timer.isActive() and not dialog.poll_timer.isActive()
    assert dialog.temp_poll_interval.value() == 2000
    assert dialog._thermo_schedule.period_ms == 2000
    dialog.reject()


def test_due_poll_waits_for_local_arbiter_without_losing_deadline(app):
    parent = ConductorEmulatorView()
    allowed = [False]
    parent.thermo_poll_allowed = lambda node: allowed[0]
    dialog = DeviceControlPanelDialog(0x40, {'type_id': 2}, parent)
    now = [0]
    dialog._poll_clock_ms = lambda: now[0]
    sent = []
    parent.emulator_command_requested.connect(lambda *args: sent.append(args))
    dialog.temp_poll_checkbox.setChecked(True)
    now[0] = 5000
    dialog._poll_temperatures()
    assert not sent
    allowed[0] = True
    now[0] = 5100
    dialog._poll_temperatures()
    assert len(sent) == 1
    dialog.reject()
