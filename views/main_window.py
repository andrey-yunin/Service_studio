from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, 
    QSplitter, QStatusBar, QTabWidget
)
from PySide6.QtCore import Qt

from views.discovery_panel import DiscoveryPanel
from views.log_console import LogConsole
from views.base_node_view import BaseNodeView
from views.thermo_view import ThermoView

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
        self.base_view = BaseNodeView()
        self.thermo_view = ThermoView()
        
        self.tabs.addTab(self.base_view, "Base Info")
        self.tabs.addTab(self.thermo_view, "Thermo Control")
        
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
