from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, 
    QSplitter, QStatusBar, QTabWidget
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from views.discovery_panel import DiscoveryPanel
from views.log_console import LogConsole
from views.can_workbench_view import CanWorkbenchView
from views.conductor_emulator_view import ConductorEmulatorView
from views.host_emulator_view import HostEmulatorView
from views.sensor_view import SensorView
from views.participant_views import (
    FluidicsView, HeaterCoolerView, LldView, PhotometerView, ScannerView, StepMotorsView, ThermoParticipantView,
)


PARTICIPANT_BY_DEVICE_TYPE = {
    0x01: "step_motors",
    0x02: "thermo",
    0x03: "fluidics",
    0x04: "photometer",
    0x05: "scanner",
    0x06: "lld",
    0x07: "heater_cooler",
    0x08: "sensors",
}


class MainWindow(QMainWindow):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        
        self.setWindowTitle("Analyzer Service Studio - DDS-240")
        self.resize(1100, 750)
        
        central_widget = QWidget()
        main_layout = QVBoxLayout(central_widget)
        
        self.h_splitter = QSplitter(Qt.Horizontal)
        
        self.discovery = DiscoveryPanel()
        self.h_splitter.addWidget(self.discovery)
        self.h_splitter.setStretchFactor(0, 1)
        
        # Workspace with Tabs
        self.tabs = QTabWidget()
        self.can_workbench_view = CanWorkbenchView()
        self.conductor_emulator_view = ConductorEmulatorView()
        self.host_emulator_view = HostEmulatorView()
        self.thermo_view = ThermoParticipantView()
        self.step_motors_view = StepMotorsView()
        self.fluidics_view = FluidicsView()
        self.photometer_view = PhotometerView()
        self.scanner_view = ScannerView()
        self.lld_view = LldView()
        self.heater_cooler_view = HeaterCoolerView()
        self.sensor_view = SensorView()
        self.participant_views = {
            "thermo": self.thermo_view,
            "step_motors": self.step_motors_view,
            "fluidics": self.fluidics_view,
            "photometer": self.photometer_view,
            "scanner": self.scanner_view,
            "lld": self.lld_view,
            "heater_cooler": self.heater_cooler_view,
            "sensors": self.sensor_view,
        }
        self.participant_tab_indexes = {}
        
        self.tabs.addTab(self.can_workbench_view, "CAN Workbench")
        self.tabs.addTab(self.conductor_emulator_view, "Conductor Emulator")
        self.tabs.addTab(self.host_emulator_view, "Host Emulator")
        self._add_participant_tab("thermo", self.thermo_view, "Thermo")
        self._add_participant_tab("step_motors", self.step_motors_view, "Step Motors")
        self._add_participant_tab("fluidics", self.fluidics_view, "Fluidics")
        self._add_participant_tab("photometer", self.photometer_view, "Photometer")
        self._add_participant_tab("scanner", self.scanner_view, "Scanner")
        self._add_participant_tab("lld", self.lld_view, "LLD")
        self._add_participant_tab("heater_cooler", self.heater_cooler_view, "Heater/Cooler")
        self._add_participant_tab("sensors", self.sensor_view, "Sensors")
        
        self.h_splitter.addWidget(self.tabs)
        self.h_splitter.setStretchFactor(1, 4)
        
        self.v_splitter = QSplitter(Qt.Vertical)
        self.v_splitter.addWidget(self.h_splitter)
        
        self.console = LogConsole()
        self.v_splitter.addWidget(self.console)
        self.v_splitter.setStretchFactor(0, 4)
        self.v_splitter.setStretchFactor(1, 1)
        
        main_layout.addWidget(self.v_splitter)
        self.setCentralWidget(central_widget)
        
        self.statusBar().showMessage("Ready")

    def _add_participant_tab(self, key: str, widget: QWidget, title: str):
        index = self.tabs.addTab(widget, title)
        self.participant_tab_indexes[key] = index
        self.set_participant_online(key, False)

    def set_participant_online(self, key: str, online: bool):
        index = self.participant_tab_indexes.get(key)
        view = self.participant_views.get(key)
        if index is None or view is None:
            return

        view.set_online(online)
        color = QColor("#1F8F3A") if online else QColor("#777777")
        self.tabs.setTabIcon(index, _status_icon(color))

    def update_participants_from_nodes(self, nodes: dict[int, dict]):
        discovered_keys = set()
        for node_id, info in nodes.items():
            key = participant_key_for_info(node_id, info)
            if key is not None:
                discovered_keys.add(key)
                self.participant_views[key].update_identity(info)
                self.set_participant_online(key, True)

        for key in self.participant_views:
            if key not in discovered_keys:
                self.set_participant_online(key, False)

    def select_participant_for_info(self, node_id: int, info: dict):
        key = participant_key_for_info(node_id, info)
        if key is None:
            return
        self.participant_views[key].update_identity(info)
        self.set_participant_online(key, True)
        self.tabs.setCurrentWidget(self.participant_views[key])


def participant_key_for_info(node_id: int, info: dict) -> str | None:
    type_id = info.get("type_id")
    return PARTICIPANT_BY_DEVICE_TYPE.get(type_id)


def _status_icon(color: QColor) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(color)
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, 10, 10)
    painter.end()
    return QIcon(pixmap)
