"""Common executor behaviour and offline domain evidence; no physical CAN."""
import asyncio
from dataclasses import replace
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from application.conductor_emulator_service import parse_system_scan_responders, ConductorEmulatorService
from domain.adapter_models import AdapterConfig
from domain.can_frame import RawCanFrame
from domain.common_services import ServiceResult
from domain.dds240_decoder import build_can_id, decode_frame
from domain.executor_profiles import EXECUTOR_PROFILES
from domain.observed_domain import ObservedDomainReply
from domain.sensor import SensorTransaction
from infrastructure.socketcan_broadcast import BroadcastExchangeResult


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def rx(node, kind, payload):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), payload)


def frames(node, command, blob=b"", param=0, selector=0):
    chunks = [blob[i:i+6] for i in range(0, len(blob), 6)]
    return (
        RawCanFrame(build_can_id(0, 0, node, 0x10), struct.pack("<H", command) + bytes([param]) + bytes(5)),
        rx(node, 1, struct.pack("<H", command) + bytes(6)),
        *(rx(node, 3, bytes([2, index | (0x80 if index == len(chunks)-1 else 0)]) + chunk.ljust(6, b"\0"))
          for index, chunk in enumerate(chunks)),
        rx(param if command == 0xF005 else node, 3, b"\x01" + struct.pack("<H", command)
           + bytes([param if command == 0xF005 else selector]) + bytes(4)),
    )


@pytest.mark.parametrize("type_id,profile", EXECUTOR_PROFILES.items())
def test_profile_matches_canonical_header(type_id, profile):
    header = (Path(__file__).resolve().parents[2] / "DDS-240_readme/DDS-240_eko_system/dds240_global_config.h").read_text()
    family = {1: "MOTOR", 2: "THERMO", 3: "PUMP", 4: "PHOTOMETER", 5: "SCANNER", 6: "LLD", 7: "HEATER_COOLER", 8: "SENSOR"}[type_id]
    for suffix, expected in (("BASE", profile.address_base), ("LAST", profile.address_last)):
        assert int(re.search(rf"#define CAN_ADDR_{family}_BOARD_{suffix}\s+(0x[0-9A-F]+)U", header)[1],16) == expected
    name = {1: "MOTION", 3: "FLUIDICS"}.get(type_id, family)
    assert int(re.search(rf"#define CAN_{name}_CHANNELS_DEFAULT\s+(\d+)U", header)[1]) == profile.channels


@pytest.mark.parametrize("type_id,profile", EXECUTOR_PROFILES.items())
@pytest.mark.parametrize("fault", [None, "no_ack", "missing_fragment", "wrong_sequence", "bad_padding", "wrong_family"])
def test_discovery_is_strict_for_every_executor(type_id, profile, fault):
    node = profile.address_last if fault != "wrong_family" else 0xAF
    blob = bytes([type_id, 1, 0, profile.channels]) + bytes(range(12))
    capture = frames(node, 0xF001, blob)
    if fault == "no_ack": capture = (capture[0], *capture[2:])
    if fault == "missing_fragment": capture = (*capture[:3], *capture[4:])
    if fault == "wrong_sequence": capture = (*capture[:3], replace(capture[3], data=b"\x02\x05"+capture[3].data[2:]), *capture[4:])
    if fault == "bad_padding": capture = (*capture[:-2], replace(capture[-2], data=capture[-2].data[:-1]+b"\x01"), capture[-1])
    info = parse_system_scan_responders(capture)[node]
    if fault:
        assert info["type_id"] is None and info["channels"] != profile.channels and "uid" not in info
    else:
        assert info["type_id"] == type_id and info["channels"] == profile.channels
        assert info["uid"] == bytes(range(12)).hex().upper()


@pytest.mark.parametrize("type_id,profile", EXECUTOR_PROFILES.items())
def test_control_panels_share_services_and_family_ranges(app, type_id, profile):
    from views.conductor_emulator_view import DeviceControlPanelDialog, ConductorEmulatorView
    from PySide6.QtWidgets import QPushButton
    parent = ConductorEmulatorView()
    panel = DeviceControlPanelDialog(profile.address_base, dict(type_id=type_id), parent)
    assert panel.ch_spin.maximum() == (0 if type_id == 8 else profile.channels-1)
    assert any("0xF001" in button.text() for button in panel.findChildren(QPushButton))
    sent=[]
    parent.emulator_command_requested.connect(lambda *args: sent.append(args))
    for node in (profile.address_base-1, profile.address_last+1):
        panel.param_spin.setValue(node)
        panel._make_sender(0xF005, False, True)()
    assert not sent
    for node in (profile.address_base, profile.address_last):
        panel.param_spin.setValue(node)
        panel._make_sender(0xF005, False, True)()
        panel._thermo_busy = False
    assert [s[3] for s in sent] == [profile.address_base, profile.address_last]
    panel.close()
    parent.close()


@pytest.mark.parametrize("type_id,profile", EXECUTOR_PROFILES.items())
@pytest.mark.parametrize("command", [0xF001, 0xF004, 0xF005])
def test_common_identity_uid_and_readdress_effects(app, type_id, profile, command):
    from main import AppController
    from views.main_window import MainWindow, PARTICIPANT_BY_DEVICE_TYPE
    from views.conductor_emulator_view import DeviceControlPanelDialog
    node, target = profile.address_base, profile.address_last
    uid = bytes(range(12))
    blob = bytes([type_id, 1, 0, profile.channels])+uid if command == 0xF001 else uid if command == 0xF004 else b""
    capture = frames(node, command, blob, target if command == 0xF005 else 0)
    controller = AppController()
    window = MainWindow(SimpleNamespace())
    controller.window = window
    info = dict(addr=node, type_id=type_id, channels=profile.channels, uid=uid.hex().upper(), fw_version="1.0")
    controller.discovery.discovered_nodes = {node: info}
    controller._apply_scan_nodes(controller.discovery.discovered_nodes)
    controller._set_health_polling(True)
    view = window.participant_views[PARTICIPANT_BY_DEVICE_TYPE[type_id]]
    panel = DeviceControlPanelDialog(node, info, window.conductor_emulator_view)
    window.conductor_emulator_view._active_dialogs[node] = panel
    received=[]
    window.conductor_emulator_view.command_result_received.connect(lambda *args: received.append(args))
    class Sender:
        async def send_command(self, *args, **kwargs):
            return BroadcastExchangeResult(True, capture)
        async def send_sensor_command(self, *args, **kwargs):
            for raw in capture: kwargs["on_frame"](raw)
            return await self.send_command(*args, **kwargs)
    controller.conductor_emulator = Sender()
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda raw: ()
    window.can_workbench_view = SimpleNamespace(
        apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
        service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None))
    async def run():
        if type_id == 8:
            await controller._run_sensor_command(SensorTransaction(node, command, param=target if command==0xF005 else 0))
        elif type_id == 2:
            panel._thermo_busy = True
            await controller._run_thermo_command(node, command, 0, target if command==0xF005 else 0)
        else:
            await controller._run_emulator_command(node, command, 0, target if command==0xF005 else 0)
    asyncio.run(run())
    final = target if command == 0xF005 else node
    assert controller.discovery.discovered_nodes[final]["uid"] == uid.hex().upper()
    assert view.current_node_id == final and view.identity_uid_label.text() == uid.hex().upper()
    assert final in controller.health_monitor.clients
    assert "CHECK" in panel.console.toPlainText()
    if command == 0xF005:
        assert node not in controller.discovery.discovered_nodes
        assert node not in controller.health_monitor.clients
        assert panel.node_id == target and window.conductor_emulator_view._active_dialogs[target] is panel
        assert view.stats_table.rowCount() == 0
    assert not panel._thermo_busy
    panel.close()
    window.close()


@pytest.mark.parametrize("type_id", [1, 4, 5, 6, 7])
def test_offline_and_replacement_do_not_display_invented_or_stale_states(app, type_id):
    from views.main_window import MainWindow, PARTICIPANT_BY_DEVICE_TYPE
    window = MainWindow(SimpleNamespace())
    view = window.participant_views[PARTICIPANT_BY_DEVICE_TYPE[type_id]]
    node = view.default_node_id
    view.update_identity(dict(addr=node, type_id=type_id, uid="first"))
    view.apply_can_status(node, ServiceResult(True, "DONE", metrics=((1, 99),)))
    view.channel_cells[0].state_label.setText("previous board data")
    view.channel_cells[0].level.setValue(77)
    if type_id == 5:
        view.show_barcode("OLD")
    if type_id == 6:
        view.update_f1(99)
    view.update_identity(dict(addr=node, type_id=type_id, uid="replacement"))
    assert view.stats_table.rowCount() == 0
    assert view.channel_cells[0].state_label.text() != "previous board data"
    assert view.channel_cells[0].level.value() == 0
    if type_id == 5: assert not view.barcode_display.toPlainText()
    if type_id == 6: assert view.f1_label.text() == "—"
    view.set_online(False)
    assert view.identity_uid_label.text() == "—"
    window.close()


@pytest.mark.parametrize("node,commands", [(0x6F, (0x0601,0x0602)), (0x7F, (0x0701,0x0702,0x0703))])
def test_service_fragments_cannot_be_domain_results(node, commands):
    observer = ObservedDomainReply(node, commands)
    service = frames(node,0xF001,bytes([5,1,0,1])+bytes(range(12)))
    assert all(observer.feed(decode_frame(raw)) is None for raw in service)
    service = frames(node,0xF007,struct.pack("<HI",1,123))
    assert all(observer.feed(decode_frame(raw)) is None for raw in service)


@pytest.mark.parametrize("fault", [None,"missing","sequence","no_ack"])
def test_lld_never_zero_fills_a_partial_status(fault):
    capture=frames(0x7F,0x0701,struct.pack("<iiiiB",100,120,20,18,1),selector=6)
    if fault=="missing": capture=(*capture[:3],*capture[4:])
    if fault=="sequence": capture=(*capture[:3],replace(capture[3],data=b"\x02\x01"+capture[3].data[2:]),*capture[3:])
    if fault=="no_ack": capture=(capture[0],*capture[2:])
    observer=ObservedDomainReply(0x7F,(0x0701,0x0702,0x0703))
    results=[result for raw in capture if (result:=observer.feed(decode_frame(raw))) is not None]
    assert len(results)==1 and results[0].ok is (fault is None)
    if not fault: assert struct.unpack("<iiiiB",results[0].payload)==(100,120,20,18,1)


def test_scanner_payload_and_timeout_are_the_current_firmware_contract():
    observer=ObservedDomainReply(0x6F,(0x0601,0x0602))
    results=[r for raw in frames(0x6F,0x0602,b"ABC-12345") if (r:=observer.feed(decode_frame(raw))) is not None]
    assert len(results)==1 and results[0].ok and results[0].payload==b"ABC-12345"
    class Port:
        async def exchange(self, interface, request, *args, **kwargs):
            assert request.data==bytes.fromhex("01060A0000000000")
            return BroadcastExchangeResult(True,(request,))
    asyncio.run(ConductorEmulatorService(Port()).send_command("can0",0x6F,0x0601,0,10))


@pytest.mark.parametrize("type_id,command", [(5,0x0602),(6,0x0701)])
def test_domain_views_use_discovered_address_and_require_complete_reply(app, type_id, command):
    from main import AppController
    from views.main_window import MainWindow
    controller=AppController()
    window=MainWindow(SimpleNamespace())
    controller.window=window
    profile=EXECUTOR_PROFILES[type_id]
    node=profile.address_last
    controller.discovery.discovered_nodes={node:dict(addr=node,type_id=type_id,uid="actual",fw_version="1.0")}
    controller._apply_scan_nodes(controller.discovery.discovered_nodes)
    view=window.scanner_view if type_id==5 else window.lld_view
    handler=controller._handle_scanner_frames if type_id==5 else controller._handle_lld_frames
    def feed(capture):
        for raw in capture:
            decoded=decode_frame(raw)
            handler(decoded.id_fields,decoded,raw)
    blob=b"XYZ12345" if type_id==5 else struct.pack("<iiiiB",100,120,20,18,1)
    capture=frames(node,command,blob,selector=6 if type_id==6 else 0)
    feed(capture[:-1])
    if type_id==5: assert not view.barcode_display.toPlainText()
    else: assert view.f1_label.text()=="—"
    feed(capture[-1:])
    if type_id==5: assert view.barcode_display.toPlainText()=="XYZ12345"
    else: assert view.f1_label.text()=="100 Hz" and view.state_label.text()=="ARMED"
    feed(frames(node,0xF007,struct.pack("<HI",1,999)))
    if type_id==5: assert view.barcode_display.toPlainText()=="XYZ12345"
    else: assert view.f1_label.text()=="100 Hz"
    # Short LLD/barcode reply must not replace the previous received values.
    bad=frames(node,command,b"",selector=6 if type_id==6 else 0)
    feed(bad)
    if type_id==5:
        assert view.barcode_display.toPlainText()=="XYZ12345"
        assert "Incomplete" in view.scan_state_label.text()
    else:
        assert view.f1_label.text()=="100 Hz" and "Incomplete" in view.state_label.text()
    window.close()


def test_lld_touch_event_is_not_committed_without_its_terminal(app):
    observer=ObservedDomainReply(0x7F,(0x0701,0x0702,0x0703))
    event=rx(0x7F,3,b"\x02\x80"+struct.pack("<iBB",37,2,0))
    assert observer.feed(decode_frame(event)) is None
    terminal=rx(0x7F,3,bytes.fromhex("0104070600000000"))
    result=observer.feed(decode_frame(terminal))
    assert result.ok and result.command==0x0704 and struct.unpack_from("<i",result.payload)[0]==37


@pytest.mark.parametrize("type_id", [1,3,4,5,6])
def test_legacy_executor_mock_discovery_never_sends_commands(app, type_id):
    from main import AppController
    from views.conductor_emulator_view import ConductorEmulatorView
    controller=AppController()
    panel=ConductorEmulatorView()
    panel.mock_mode_check.setChecked(True)
    controller.window=SimpleNamespace(conductor_emulator_view=panel,
        statusBar=lambda:SimpleNamespace(showMessage=lambda text:None))
    node=EXECUTOR_PROFILES[type_id].address_base
    controller.discovery.discovered_nodes={node:dict(type_id=type_id)}
    # No workbench/backend stub: touching transport would fail this check.
    asyncio.run(controller._run_emulator_command(node,0xF007,0,0))
    panel.close()


def test_health_clients_exclude_incomplete_discovery():
    from application.health_monitor import HealthMonitor
    monitor=HealthMonitor()
    monitor.sync({0x50:dict(type_id=4,status="ACK"),0x60:dict(type_id=None,status="Missing DATA"),
                  0x70:dict(type_id=6,status="DONE",uid="lld")},0)
    assert set(monitor.clients)=={0x70}


def test_current_lld_service_done_selector_is_not_silently_accepted():
    # STM32F103_lld task_dispatcher uses device type 6 in F001 DONE;
    # common service selector is reserved zero. Keep the mismatch observable.
    capture=frames(0x70,0xF001,bytes([6,1,0,1])+bytes(range(12)),selector=6)
    info=parse_system_scan_responders(capture)[0x70]
    assert info["type_id"] is None and "uid" not in info
    assert info["status"] != "DONE"

@pytest.mark.parametrize("payload,ok", [(b"A" * 64, True), (b"A" * 65, True),
    (b"A" * 128, True), (b"A" * 129, False), (b"A\x01", False), (b"", False)])
def test_scanner_ascii_limit_matches_firmware_shadow_buffer(payload, ok):
    observer = ObservedDomainReply(0x6F, (0x0601, 0x0602))
    results = [r for raw in frames(0x6F, 0x0602, payload) if (r := observer.feed(decode_frame(raw))) is not None]
    assert len(results) == 1 and results[0].ok is ok


def test_passive_observer_ignores_untracked_scanner_commands():
    observer = ObservedDomainReply(0x6F, (0x0601, 0x0602))
    for raw in frames(0x6F, 0x0603, bytes(12)):
        assert observer.feed(decode_frame(raw)) is None
    assert observer.command is None

PHOTOMETER_DOMAIN_ERRORS = {
    0xE500: "CAN_ERR_PHOT_CALIBRATION_REQUIRED",
    0xE501: "CAN_ERR_PHOT_ADC_OVER_RANGE",
    0xE502: "CAN_ERR_PHOT_ADC_UNDER_RANGE",
    0xE503: "CAN_ERR_PHOT_GAIN_LIMIT",
    0xE504: "CAN_ERR_PHOT_BAD_REFERENCE",
    0xE505: "CAN_ERR_PHOT_LAMP_NOT_STABLE",
    0xE506: "CAN_ERR_PHOT_ADC_ERROR",
    0xE507: "CAN_ERR_PHOT_MCP_ERROR",
    0xE508: "CAN_ERR_PHOT_SPI_ERROR",
    0xE509: "CAN_ERR_PHOT_CALIBRATION_FAILED",
    0xE50A: "CAN_ERR_PHOT_UNSUPPORTED_WAVELENGTH",
    0xE50B: "CAN_ERR_PHOT_NOT_READY",
}


@pytest.mark.parametrize("error_code,name", PHOTOMETER_DOMAIN_ERRORS.items())
def test_photometer_domain_nack_is_named(error_code, name):
    raw = RawCanFrame(build_can_id(1, 2, 0x10, 0x50),
                      struct.pack("<HH", 0x0401, error_code) + bytes(4))
    decoded = decode_frame(raw)
    assert decoded.frame_type == "NACK"
    assert decoded.command_code == 0x0401
    assert name in decoded.description
