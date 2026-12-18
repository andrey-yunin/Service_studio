"""Offline Photometer SCAN_CHANNELS/SRV_SET_GAIN checks: wire format, parsing and UI."""

import asyncio
import os
import struct
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication

from application.conductor_emulator_service import ConductorEmulatorService
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id, decode_frame, parse_can_id
from domain.photometer import (
    CMD_PHOTOMETER_SCAN,
    CMD_PHOTOMETER_SCAN_CHANNELS,
    CMD_SRV_PHOTOMETER_SET_GAIN,
    PHOTOMETER_ADC_MV_DEN,
    PHOTOMETER_ADC_MV_NUM,
    PhotometerGainTransaction,
    PhotometerScanTransaction,
)
from infrastructure.socketcan_broadcast import BroadcastExchangeResult

NODE = 0x50


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def rx(kind, data, node=NODE, timestamp=0.0, reserved=0):
    return RawCanFrame(build_can_id(1, kind, 0x10, node) | reserved,
                       data, timestamp=timestamp)


def ack(command, node=NODE):
    return rx(1, struct.pack("<H", command) + bytes(6), node)


def done(command, selector, node=NODE):
    return rx(3, b"\x01" + struct.pack("<H", command)
              + bytes([selector]) + bytes(4), node)


def nack(command, error_code, node=NODE):
    return rx(2, struct.pack("<HH", command, error_code) + bytes(4), node)


def data(channel, status, raw, gain, sequence=0x80, node=NODE, timestamp=0.0,
         padding=0):
    payload = bytes([channel, status, raw & 0xFF, (raw >> 8) & 0xFF, gain, padding])
    return rx(3, bytes([2, sequence]) + payload, node, timestamp)


def scan_channels_frames(timestamp=1792652400.125):
    return (
        ack(CMD_PHOTOMETER_SCAN_CHANNELS),
        data(1, 0, 1234, 0x80, timestamp=timestamp),
        data(2, 1, 0, 0x90, timestamp=timestamp),
        data(3, 2, 65535, 0x40, timestamp=timestamp),
        done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF),
    )


def parse_scan(frames, command=CMD_PHOTOMETER_SCAN_CHANNELS, channel=None):
    transaction = PhotometerScanTransaction(NODE, command, channel)
    for raw in frames:
        transaction.feed(raw)
    return transaction


def test_scan_channels_parses_ack_multiple_data_and_done():
    frames = scan_channels_frames()
    transaction = parse_scan(frames)
    assert transaction.ok and transaction.terminal and not transaction.error
    assert transaction.data_count == 3
    assert set(transaction.readings) == {1, 2, 3}

    first = transaction.readings[1]
    assert (first.channel, first.scan_status, first.raw, first.gain_code) == (
        1, 0, 1234, 0x80)
    assert first.received_at == 1792652400.125
    assert first.mv == pytest.approx(1234 * PHOTOMETER_ADC_MV_NUM / PHOTOMETER_ADC_MV_DEN)
    assert transaction.readings[2].scan_status == 1
    assert transaction.readings[3].raw == 65535

    # The outgoing COMMAND frame is present in the capture but is not a reply.
    tx = RawCanFrame(build_can_id(0, 0, NODE, 0x10),
                     bytes.fromhex("0404000000000000"))
    assert transaction.feed(tx) is False


@pytest.mark.parametrize("frames, expected", [
    ((data(1, 0, 10, 0x80), done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "ACK"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS), data(1, 0, 10, 0x80),
      data(1, 0, 20, 0x80), done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "Duplicate"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS), data(1, 0, 10, 0x80, sequence=0x81),
      done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "sequence"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS), data(1, 0, 10, 0x80),
      done(CMD_PHOTOMETER_SCAN_CHANNELS, 0x00)),
     "DONE"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS), data(1, 0, 10, 0x80, padding=1),
      done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "padding"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS),
      RawCanFrame(build_can_id(1, 3, 0x10, NODE), bytes([2, 0x80, 1, 0, 0, 0])),
      done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "Malformed"),
    ((ack(CMD_PHOTOMETER_SCAN_CHANNELS),
      rx(3, bytes([2, 0x80, 1, 0, 0, 0, 0x80, 0]), reserved=1),
      done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF)),
     "Malformed"),
])
def test_scan_channels_rejects_invalid_capture(frames, expected):
    transaction = parse_scan(frames)
    assert not transaction.ok
    assert expected in transaction.error


def test_scan_channels_nack_is_terminal_and_named():
    transaction = parse_scan((
        ack(CMD_PHOTOMETER_SCAN_CHANNELS), nack(CMD_PHOTOMETER_SCAN_CHANNELS, 0xE500)))
    assert transaction.terminal and not transaction.ok
    assert transaction.error_code == 0xE500
    assert transaction.error_name == "CAN_ERR_PHOT_CALIBRATION_REQUIRED"
    assert "CALIBRATION_REQUIRED" in transaction.error
    assert transaction.data_count == 0


def test_scan_rejects_foreign_source_and_requires_requested_channel():
    transaction = PhotometerScanTransaction(NODE, CMD_PHOTOMETER_SCAN, 1)
    assert transaction.feed(ack(CMD_PHOTOMETER_SCAN, node=0x51)) is False
    transaction.feed(ack(CMD_PHOTOMETER_SCAN))
    transaction.feed(data(2, 0, 10, 0x80))
    assert not transaction.ok and "channel" in transaction.error

    missing = PhotometerScanTransaction(NODE, CMD_PHOTOMETER_SCAN, 1)
    missing.feed(ack(CMD_PHOTOMETER_SCAN))
    missing.feed(done(CMD_PHOTOMETER_SCAN, 1))
    assert missing.terminal and not missing.ok
    assert "DONE without" in missing.error


def test_set_gain_ack_done_and_nack():
    transaction = PhotometerGainTransaction(NODE, 1, 0x80)
    for raw in (ack(CMD_SRV_PHOTOMETER_SET_GAIN),
                done(CMD_SRV_PHOTOMETER_SET_GAIN, 1)):
        transaction.feed(raw)
    assert transaction.ok and transaction.terminal
    assert "gain 0x80" in transaction.message

    failed = PhotometerGainTransaction(NODE, 1, 0x80)
    for raw in (ack(CMD_SRV_PHOTOMETER_SET_GAIN),
                nack(CMD_SRV_PHOTOMETER_SET_GAIN, 0xE50A)):
        failed.feed(raw)
    assert failed.terminal and not failed.ok
    assert failed.error_code == 0xE50A
    assert "UNSUPPORTED_WAVELENGTH" in failed.error


def test_send_photometer_command_exact_payloads():
    class Port:
        def __init__(self):
            self.calls = []

        async def exchange(self, interface, frame, window_ms, **options):
            self.calls.append((frame, window_ms, options))
            return BroadcastExchangeResult(True, (frame,))

    port = Port()
    service = ConductorEmulatorService(port)

    async def run():
        await service.send_photometer_command("can0", NODE, CMD_PHOTOMETER_SCAN, 1, 0)
        await service.send_photometer_command("can0", NODE, CMD_PHOTOMETER_SCAN_CHANNELS)
        await service.send_photometer_command(
            "can0", NODE, CMD_SRV_PHOTOMETER_SET_GAIN, 1, 0x80)

    asyncio.run(run())
    assert [frame.data.hex() for frame, _, _ in port.calls] == [
        "0104010000000000",
        "0404000000000000",
        "01f4018000000000",
    ]
    for (frame, window_ms, options), command in zip(
            port.calls,
            (CMD_PHOTOMETER_SCAN, CMD_PHOTOMETER_SCAN_CHANNELS, CMD_SRV_PHOTOMETER_SET_GAIN)):
        fields = parse_can_id(frame.arbitration_id)
        assert (fields.priority, fields.msg_type, fields.dst, fields.src) == (
            0, 0, NODE, 0x10)
        assert window_ms == 1000
        assert options["stop_after_done"] == command


def test_photometer_view_applies_live_status_colors_and_gaps(app):
    from views.participant_views import PhotometerView

    view = PhotometerView()
    view.update_identity(dict(addr=NODE, type_id=4, channels=8))
    transaction = parse_scan((
        ack(CMD_PHOTOMETER_SCAN_CHANNELS),
        data(1, 0, 1000, 0x80),
        data(2, 1, 500, 0x80),
        data(3, 2, 2000, 0x80),
        data(4, 3, 10, 0x80),
        data(5, 6, 0, 0x80),
        done(CMD_PHOTOMETER_SCAN_CHANNELS, 0xFF),
    ))
    view.apply_scan(transaction)

    assert not view.channel_cells[0].isEnabled()
    assert "no diode" in view.channel_cells[0].state_label.text().lower()
    assert "CAL" in view.channel_cells[2].state_label.text()
    assert "CAL" in view.channel_cells[3].state_label.text()
    assert "#1F8F3A" in view.channel_cells[1].state_label.styleSheet()
    assert "#B7791F" in view.channel_cells[4].state_label.styleSheet()
    assert "#B42318" in view.channel_cells[5].state_label.styleSheet()
    assert "not returned" in view.channel_cells[6].state_label.text()
    assert "Gain 0x80" in view.channel_cells[1].state_label.text()

    samples = view.graph.samples()
    assert view.graph.sample_count() == 1
    assert samples[0][1] == {1: 1000.0, 2: 500.0, 3: 2000.0, 4: 10.0}
    view.close()


def test_photometer_view_start_stop_and_csv(app, tmp_path):
    from views.participant_views import PhotometerView

    view = PhotometerView()
    view.update_identity(dict(addr=NODE, type_id=4, channels=8))
    scans = []
    view.scan_requested.connect(scans.append)

    view.start_scan()
    assert scans == [NODE]
    assert view.scan_button.text() == "Stop"
    view.stop_scan()
    assert view.scan_button.text() == "Start"

    view.apply_scan(parse_scan(scan_channels_frames()))
    path = view.export_csv(tmp_path / "photometer.csv")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == (
        "timestamp_iso,ch1_raw,ch2_raw,ch3_raw,ch4_raw,ch5_raw,ch6_raw,ch7_raw,"
        "ch1_mv,ch2_mv,ch3_mv,ch4_mv,ch5_mv,ch6_mv,ch7_mv")
    columns = lines[1].split(",")
    assert columns[1:4] == ["1234", "0", "65535"]
    assert columns[4:8] == ["", "", "", ""]
    assert columns[8].startswith("96.")
    view.close()


def test_photometer_node_panel_mixer_sends_service_gain(app):
    """Gain control lives in the node panel and writes 0xF401 per channel."""
    from views.conductor_emulator_view import (
        ConductorEmulatorView, DeviceControlPanelDialog)

    panel = ConductorEmulatorView()
    sent = []
    batch = []
    panel.emulator_command_requested.connect(
        lambda node, cmd, ch, value: sent.append((node, cmd, ch, value)))
    panel.photometer_mixer_requested.connect(
        lambda node, gains: batch.append((node, dict(gains))))

    dialog = DeviceControlPanelDialog(NODE, {"type_id": 0x04}, panel)
    spin = dialog._photometer_gain_widgets[1][1]
    spin.setValue(0x90)
    dialog._send_photometer_gain(1)
    assert sent == [(NODE, CMD_SRV_PHOTOMETER_SET_GAIN, 1, 0x90)]

    dialog._send_photometer_gain_all()
    node, gains = batch[-1]
    assert node == NODE
    assert set(gains) == set(range(1, 8))
    assert gains[1] == 0x90
    assert gains[2] == 0x80

    dialog._reset_photometer_gain()
    assert batch[-1][1] == {channel: 0x80 for channel in range(1, 8)}
    assert dialog._photometer_gain_widgets[1][1].value() == 0x80
    dialog.close()
    panel.close()


def test_controller_photometer_scan_updates_graph_once(app):
    from main import AppController
    from views.participant_views import PhotometerView

    controller = AppController()
    view = PhotometerView()
    view.update_identity(dict(addr=NODE, type_id=4, channels=8))
    reported = []
    controller.discovery.discovered_nodes = {NODE: dict(addr=NODE, type_id=4)}
    controller._scan_readiness_error = lambda *_: ""
    controller._record_active_command_frames = lambda _: ()
    controller._emit_panel_exchange = lambda *_: None
    controller.window = SimpleNamespace(
        photometer_view=view,
        statusBar=lambda: SimpleNamespace(showMessage=lambda _: None),
        conductor_emulator_view=SimpleNamespace(
            mock_mode_enabled=lambda: False,
            command_result_received=SimpleNamespace(
                emit=lambda *args: reported.append(args))),
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True,
            auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(
                config=SimpleNamespace(interface="unused"),
                get_adapter_snapshot=lambda: None)))

    class Service:
        async def send_photometer_command(self, interface, node, command,
                                          channel=0, data0=0, **kwargs):
            assert (node, command, channel, data0) == (
                NODE, CMD_PHOTOMETER_SCAN_CHANNELS, 0, 0)
            return BroadcastExchangeResult(True, scan_channels_frames())

    controller.conductor_emulator = Service()
    asyncio.run(controller._run_photometer_command(NODE, CMD_PHOTOMETER_SCAN_CHANNELS))
    assert view.graph.sample_count() == 1
    assert not controller._photometer_pending
    assert reported[-1][0] == NODE and "DONE" in reported[-1][1]
    view.close()


def test_controller_sets_all_gains_sequentially(app):
    from main import AppController
    from views.participant_views import PhotometerView

    controller = AppController()
    view = PhotometerView()
    view.update_identity(dict(addr=NODE, type_id=4, channels=8))
    controller.discovery.discovered_nodes = {NODE: dict(addr=NODE, type_id=4)}
    controller._scan_readiness_error = lambda *_: ""
    controller._record_active_command_frames = lambda _: ()
    controller._emit_panel_exchange = lambda *_: None
    controller.window = SimpleNamespace(
        photometer_view=view,
        statusBar=lambda: SimpleNamespace(showMessage=lambda _: None),
        conductor_emulator_view=SimpleNamespace(
            mock_mode_enabled=lambda: False,
            command_result_received=SimpleNamespace(emit=lambda *_: None)),
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True,
            auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(
                config=SimpleNamespace(interface="unused"),
                get_adapter_snapshot=lambda: None)))
    sent = []

    class Service:
        async def send_photometer_command(self, interface, node, command,
                                          channel=0, data0=0, **kwargs):
            sent.append((command, channel, data0, kwargs.get("window_ms")))
            return BroadcastExchangeResult(True, (
                ack(CMD_SRV_PHOTOMETER_SET_GAIN),
                done(CMD_SRV_PHOTOMETER_SET_GAIN, channel)))

    controller.conductor_emulator = Service()
    asyncio.run(controller._set_all_photometer_gains(NODE, 0x80))
    assert sent == [(CMD_SRV_PHOTOMETER_SET_GAIN, channel, 0x80, 1000)
                    for channel in range(1, 8)]
    assert not controller._photometer_pending
    view.close()


def test_passive_photometer_frames_do_not_update_the_graph(app):
    from main import AppController
    from views.participant_views import PhotometerView

    controller = AppController()
    view = PhotometerView()
    view.update_identity(dict(addr=NODE, type_id=4, channels=8))
    controller.window = SimpleNamespace(photometer_view=view)
    controller.discovery.discovered_nodes = {NODE: dict(addr=NODE, type_id=4)}
    for raw in scan_channels_frames():
        controller.handle_can_frame_for_fluidics(
            SimpleNamespace(raw=raw, decoded=decode_frame(raw)))
    assert view.graph.sample_count() == 0
    view.close()
