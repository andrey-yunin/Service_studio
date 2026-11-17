"""Current Motion firmware menu/wire compatibility; never accesses hardware."""
import asyncio
import os
import struct
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from application.conductor_emulator_service import ConductorEmulatorService
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id
from domain.motion import ROTATE, HOME, CONTINUOUS, STOP, motion_request
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize('command,motor,param,speed,expected', [
    (ROTATE, 0, 100, 200, '0101006400000032'),
    (ROTATE, 1, 20, 100, '0101011400000019'),
    (ROTATE, 0, -100, 200, '0101009cffffff32'),
    (HOME, 2, 500, None, '020102f401000000'),
    (CONTINUOUS, 3, 1000, None, '0301030a00000000'),
    (STOP, 7, 0, None, '0401070000000000'),
])
def test_wire_packets_from_real_service(command, motor, param, speed, expected):
    calls = []

    class Port:
        async def exchange(self, interface, frame, window_ms, **options):
            calls.append(frame)
            return BroadcastExchangeResult(True, (frame,))

    result = asyncio.run(ConductorEmulatorService(Port()).send_command(
        'unused', 0x20, command, motor, param, motion_speed=speed))
    assert result.ok and len(calls) == 1
    assert calls[0].arbitration_id == 0x00201000
    assert calls[0].is_extended_id
    assert calls[0].data.hex() == expected


@pytest.mark.parametrize('motor', range(8))
@pytest.mark.parametrize('steps', [100, -100])
def test_each_output_has_its_own_motor_selector(motor, steps):
    raw = motion_request(0x2F, ROTATE, motor, steps, 200)
    assert len(raw) == 8 and raw[2] == motor
    assert struct.unpack('<i', raw[3:7])[0] == steps
    assert raw[7] << 2 == 200


@pytest.mark.parametrize('command,param,speed', [
    (ROTATE, 100, None), (ROTATE, 100, 0), (ROTATE, 100, 3),
    (ROTATE, 100, 201), (ROTATE, 100, 1024),
    (ROTATE, -0x80000000, 200), (ROTATE, 0x80000000, 200),
    (HOME, 0, None), (HOME, 20001, None), (HOME, 200, 200),
    (CONTINUOUS, 0, None), (CONTINUOUS, 250, None),
    (CONTINUOUS, 20100, None), (STOP, 1, None), (STOP, 0, 200),
])
def test_invalid_settings_never_reach_transport(command, param, speed):
    class Port:
        async def exchange(self, *args, **kwargs):
            pytest.fail('Invalid settings must not send any CAN frame')

    result = asyncio.run(ConductorEmulatorService(Port()).send_command(
        'unused', 0x20, command, 0, param, motion_speed=speed))
    assert not result.ok and result.error and not result.frames


@pytest.mark.parametrize('node,motor', [(0x1F, 0), (0x30, 0), (0x20, -1), (0x20, 8)])
def test_unassigned_address_or_output_rejected(node, motor):
    with pytest.raises(ValueError):
        motion_request(node, ROTATE, motor, 100, 200)


def test_representable_boundaries():
    assert motion_request(0x20, ROTATE, 0, 0x7FFFFFFF, 1020)[3:] == bytes.fromhex('ffffff7fff')
    assert motion_request(0x20, ROTATE, 0, -0x7FFFFFFF, 4)[3:] == bytes.fromhex('0100008001')
    assert motion_request(0x20, HOME, 0, 20000)[3:] == bytes.fromhex('204e000000')
    assert motion_request(0x20, CONTINUOUS, 0, 20000)[3:] == bytes.fromhex('c800000000')


def test_menu_selects_all_outputs_and_validates_speed_without_rounding(app):
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x20, {'type_id': 1}, parent)
    sent, generic = [], []
    parent.motion_command_requested.connect(lambda *args: sent.append(args))
    parent.emulator_command_requested.connect(lambda *args: generic.append(args))
    assert dialog.motion_output.count() == 8
    for motor in range(8):
        dialog.motion_output.setCurrentIndex(motor)
        dialog._make_sender(ROTATE, True, True)()
    assert [(s[2], s[3], s[4]) for s in sent] == [(i, 100, 200) for i in range(8)]
    assert not generic
    dialog.motion_direction.setCurrentIndex(1)
    dialog._make_sender(ROTATE, True, True)()
    assert sent[-1] == (0x20, ROTATE, 7, -100, 200)
    dialog.motion_rotate_speed.setValue(201)
    dialog._make_sender(ROTATE, True, True)()
    assert len(sent) == 9 and 'NOT SENT' in dialog.console.toPlainText()
    dialog.motion_continuous_speed.setValue(250)
    dialog._make_sender(CONTINUOUS, True, True)()
    assert len(sent) == 9
    # STOP does not inherit bad speed, direction, steps, or service parameters.
    dialog.param_spin.setValue(12345)
    dialog._make_sender(STOP, True, False)()
    assert sent[-1] == (0x20, STOP, 7, 0, None)
    home_buttons = [b for b in dialog.findChildren(QPushButton) if 'программному нулю' in b.text()]
    assert home_buttons and not home_buttons[0].isEnabled()
    dialog.close()
    parent.close()


def test_menu_continuous_uses_explicit_step_rate_and_home_is_rejected(app):
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x20, {'type_id': 1}, parent)
    sent = []
    parent.motion_command_requested.connect(lambda *args: sent.append(args))
    dialog.motion_home_speed.setValue(500)
    dialog._make_sender(HOME, True, True)()
    assert sent == []
    assert 'NOT SENT' in dialog.console.toPlainText()
    dialog.motion_continuous_speed.setValue(1000)
    dialog._make_sender(CONTINUOUS, True, True)()
    assert sent == [(0x20, CONTINUOUS, 0, 1000, None)]
    dialog.close()
    parent.close()


@pytest.mark.parametrize('mock_mode', [False, True])
@pytest.mark.parametrize('exchange_ok', [False, True])
def test_menu_controller_service_path_and_no_false_completion(app, mock_mode, exchange_ok):
    controller = AppController()
    panel = ConductorEmulatorView()
    panel.mock_mode_enabled = lambda: mock_mode
    info = {'type_id': 1, 'channels': 8, 'addr': 0x20}
    dialog = DeviceControlPanelDialog(0x20, info, panel)
    controller.discovery.discovered_nodes = {0x20: info}
    controller._scan_readiness_error = lambda *_: ''
    controller._record_active_command_frames = lambda frames: tuple(SimpleNamespace(raw=f) for f in frames)
    controller.window = SimpleNamespace(
        conductor_emulator_view=panel, heater_cooler_view=None,
        statusBar=lambda: SimpleNamespace(showMessage=lambda _: None),
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(config=SimpleNamespace(interface='unused'),
                                    get_adapter_snapshot=lambda: None,
                                    monitor=SimpleNamespace(is_running=False))))
    sent = []

    class Port:
        async def exchange(self, interface, frame, window_ms, **options):
            sent.append(frame)
            if not exchange_ok:
                return BroadcastExchangeResult(False, (), error='offline transport failure')
            # ACK alone must never be turned into DONE/physical movement.
            ack = RawCanFrame(build_can_id(1, 1, 0x10, 0x20), frame.data[:2] + bytes(6))
            return BroadcastExchangeResult(True, (frame, ack))

    controller.conductor_emulator = ConductorEmulatorService(Port())
    panel.motion_command_requested.connect(controller.handle_emulator_command)

    async def run():
        dialog.motion_output.setCurrentIndex(1)
        dialog.motion_direction.setCurrentIndex(1)
        dialog._make_sender(ROTATE, True, True)()
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if tasks:
            await asyncio.gather(*tasks)
        assert controller._generic_pending == 0

    asyncio.run(run())
    if mock_mode:
        assert not sent
    else:
        assert [f.data.hex() for f in sent] == ['0101019cffffff32']
        if exchange_ok:
            assert 'Listen выключен' in dialog.console.toPlainText()
        else:
            assert 'Exchange failed: offline transport failure' in dialog.console.toPlainText()
            assert 'Запрос передан' not in dialog.console.toPlainText()
        assert 'DONE received' not in dialog.console.toPlainText()
    dialog.close()
    panel.close()
