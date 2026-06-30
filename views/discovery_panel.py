from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QListWidget, QListWidgetItem, 
    QPushButton, QLabel
)
from PySide6.QtCore import Signal

class DiscoveryPanel(QWidget):
    node_selected = Signal(int) # Передает адрес выбранного узла
    scan_requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        
        layout.addWidget(QLabel("<b>Network Explorer</b>"))
        
        self.node_list = QListWidget()
        self.node_list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.node_list)
        
        self.scan_btn = QPushButton("Scan Bus")
        self.scan_btn.clicked.connect(self.scan_requested.emit)
        layout.addWidget(self.scan_btn)

    def _on_item_clicked(self, item):
        addr = item.data(100) # Пользовательские данные (NodeID)
        self.node_selected.emit(addr)

    def update_nodes(self, nodes_dict):
        self.node_list.clear()
        for addr, info in nodes_dict.items():
            text = f"Node 0x{addr:02X} ({info['fw_version']})"
            item = QListWidgetItem(text)
            item.setData(100, addr)
            self.node_list.addItem(item)

    def set_scanning(self, is_scanning):
        self.scan_btn.setEnabled(not is_scanning)
        self.scan_btn.setText("Scanning..." if is_scanning else "Scan Bus")
