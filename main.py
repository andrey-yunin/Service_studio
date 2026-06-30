import sys
import asyncio
import logging
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from core.transport import CanTransport
from core.transaction import TransactionManager
from core.discovery import DiscoveryManager
from views.main_window import MainWindow
from views.log_console import LogHandler

class AppController:
    """
    Класс-контроллер для связи UI и бизнес-логики.
    """
    def __init__(self, transport, tm, discovery):
        self.transport = transport
        self.tm = tm
        self.discovery = discovery
        self.window = None

    def set_window(self, window):
        self.window = window
        # Подключаем сигналы UI к методам контроллера
        self.window.discovery.scan_requested.connect(self.handle_scan)
        self.window.discovery.node_selected.connect(self.handle_node_selected)

    def handle_scan(self):
        asyncio.create_task(self._run_scan_task())

    async def _run_scan_task(self):
        self.window.discovery.set_scanning(True)
        self.window.statusBar().showMessage("Scanning network...")
        logging.info("Scanning...")
        
        nodes = await self.discovery.scan_bus()
        self.window.discovery.update_nodes(nodes)
        
        self.window.discovery.set_scanning(False)
        self.window.statusBar().showMessage(f"Scan complete. Found {len(nodes)} nodes.")
        logging.info(f"Found {len(nodes)} nodes.")

    def handle_node_selected(self, addr):
        self.selected_addr = addr
        info = self.discovery.discovered_nodes.get(addr)
        if info:
            self.window.base_view.update_info(info)
            # Если это термоплата, переключаем на вкладку Thermo (опционально)
            if info.get('type_id') == 0x40:
                self.window.tabs.setCurrentIndex(1)
                # Генерируем тестовые температуры для демонстрации
                import random
                temps = [random.uniform(20.0, 45.0) for _ in range(8)]
                self.window.thermo_view.update_temps(temps)
            else:
                self.window.tabs.setCurrentIndex(0)
                
            self.window.statusBar().showMessage(f"Selected Node: 0x{addr:02X}")

async def can_reader_task(transport, tm):
    while True:
        if transport.bus:
            try:
                msg = transport.bus.recv(0.01)
                if msg:
                    await tm.process_incoming(msg)
            except Exception as e:
                logging.error(f"CAN Receive Error: {e}")
        await asyncio.sleep(0.001)

async def main():
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    # Инициализация ядра
    transport = CanTransport(interface='virtual', channel='vcan0')
    transport.connect()
    
    tm = TransactionManager(transport)
    discovery = DiscoveryManager(tm)
    
    # Контроллер
    controller = AppController(transport, tm, discovery)
    
    # UI
    window = MainWindow(controller)
    controller.set_window(window)
    
    # Настройка логгирования в консоль GUI
    handler = LogHandler(window.console)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', '%H:%M:%S'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    
    logging.info("Analyzer Service Studio started.")

    # Фоновые задачи
    asyncio.create_task(can_reader_task(transport, tm))

    window.show()

    with loop:
        await loop.run_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
e:
        if transport.bus:
            try:
                msg = transport.bus.recv(0.01)
                if msg:
                    await tm.process_incoming(msg)
            except Exception as e:
                logging.error(f"CAN Receive Error: {e}")
        await asyncio.sleep(0.001)

async def main():
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    # Инициализация ядра
    transport = CanTransport(interface='virtual', channel='vcan0')
    transport.connect()
    
    tm = TransactionManager(transport)
    discovery = DiscoveryManager(tm)
    
    # Контроллер
    controller = AppController(transport, tm, discovery)
    
    # UI
    window = MainWindow(controller)
    controller.set_window(window)
    
    # Настройка логгирования в консоль GUI
    handler = LogHandler(window.console)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', '%H:%M:%S'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    
    logging.info("Analyzer Service Studio started.")

    # Фоновые задачи
    asyncio.create_task(can_reader_task(transport, tm))

    window.show()

    with loop:
        await loop.run_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
