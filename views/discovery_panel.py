from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QListWidget, QListWidgetItem, 
    QLabel
)
from PySide6.QtCore import Signal

class DiscoveryPanel(QWidget):
    node_selected = Signal(int)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        
        layout.addWidget(QLabel("<b>Inventory</b>"))
        self.status_label = QLabel("Run System Scan in the Conductor Emulator tab")
        layout.addWidget(self.status_label)
        
        self.node_list = QListWidget()
        self.node_list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.node_list)

    def _on_item_clicked(self, item):
        addr = item.data(100)
        self.node_selected.emit(addr)

    def update_nodes(self, nodes_dict):
        self.node_list.clear()
        for addr, info in nodes_dict.items():
            role = info.get("role", "Executor")
            text = f"{role} 0x{addr:02X} ({info['fw_version']})"
            item = QListWidgetItem(text)
            item.setData(100, addr)
            self.node_list.addItem(item)
        self.status_label.setText(f"{self.node_list.count()} responder(s)")

    def set_scanning(self, is_scanning):
        self.status_label.setText("Scanning..." if is_scanning else f"{self.node_list.count()} responder(s)")
