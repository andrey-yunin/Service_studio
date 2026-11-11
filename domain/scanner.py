"""Scanner D501 v1: raw HAL RX event snapshot, independent of SSI parsing."""
from dataclasses import dataclass

SCANNER_UART_RX_BLOCK = 0xD501
SCANNER_UART_RX_SCHEMA = 1


@dataclass(frozen=True)
class ScannerUartRx:
    sequence: int
    tick_ms: int
    baud: int
    arm_status: int
    rx_state: int
    event_type: int
    error_mask: int
    error_count: int
    raw: bytes


def parse_scanner_uart_rx(records, index=0):
    if index != 0:
        raise ValueError("Scanner поддерживает только UART index 0 / USART3")
    if len(records) != 40 or any(len(r) != 6 for r in records):
        raise ValueError("Неполный SCANNER_UART_RX: требуется 40 записей")
    if [int.from_bytes(r[:2], 'little') for r in records] != list(range(1, 41)):
        raise ValueError("Нарушен порядок элементов SCANNER_UART_RX")
    v = [int.from_bytes(r[2:], 'little') for r in records]
    sequence, tick, baud, state, errors, error_count, length, reserved = v[:8]
    arm, rx_state, event = (state >> shift & 255 for shift in (0, 8, 16))
    if (state >> 24 or reserved or length > 128 or arm not in (0,1,2,3,255)
            or event not in (0,1,2,255)):
        raise ValueError("Некорректные поля SCANNER_UART_RX")
    if (sequence == 0 and (tick or length or event != 255)) or (sequence != 0 and (not length or event == 255)):
        raise ValueError("RX-событие и его данные не согласованы")
    raw = b''.join(n.to_bytes(4, 'little') for n in v[8:])
    if any(raw[length:]):
        raise ValueError("Ненулевое заполнение после RX-байтов")
    return ScannerUartRx(sequence, tick, baud, arm, rx_state, event, errors, error_count, raw[:length])


def format_scanner_uart_rx(records, index):
    rx = parse_scanner_uart_rx(records, index)
    statuses = {0:'HAL_OK', 1:'HAL_ERROR', 2:'HAL_BUSY', 3:'HAL_TIMEOUT', 255:'не выполнялся'}
    events = {0:'TC — буфер заполнен', 1:'HT — половина буфера', 2:'IDLE', 255:'событий ещё не было'}
    lines = [
        f"Scanner USART3 (UART index 0), {rx.baud} бод",
        f"RX событие №{rx.sequence}, MCU tick {rx.tick_ms} мс: {events[rx.event_type]}",
        f"Последний запуск RX: {statuses[rx.arm_status]}; HAL RxState: 0x{rx.rx_state:02X}",
        f"RX до SSI-разбора ({len(rx.raw)} байт): " + (rx.raw.hex(' ').upper() if rx.raw else 'RX-событий пока нет'),
        f"Ошибки UART с запуска: 0x{rx.error_mask:08X}; error callbacks: {rx.error_count}",
        "Последнее HAL RX-событие; не полный журнал и не подтверждение корректности SSI.",
        "Сопоставьте номер события до и после SCAN_REQUEST: снимок может относиться к предыдущей команде.",
    ]
    if rx.event_type == 1:
        lines.append("HT содержит только префикс; последующее IDLE/TC может включать те же байты.")
    return '\n'.join(lines)


SCANNER_UART_TX_BLOCK = 0xD502
SCANNER_UART_TX_SCHEMA = 1


def format_scanner_uart_tx(records, index):
    """D502 preserves the last START submission, not the subsequent STOP."""
    if index != 0 or len(records) != 12 or any(len(r) != 6 for r in records):
        raise ValueError("Неполный SCANNER_UART_TX_START или неверный index")
    if [int.from_bytes(r[:2], 'little') for r in records] != list(range(1, 13)):
        raise ValueError("Нарушен порядок элементов SCANNER_UART_TX_START")
    v = [int.from_bytes(r[2:], 'little') for r in records]
    sequence, started, ended, state, errors, requested, captured, baud = v[:8]
    status, complete, hal_state = (state >> shift & 255 for shift in (0, 8, 16))
    if (state >> 24 or status not in (0, 1, 2, 3, 255) or complete not in (0, 1)
            or requested > 65535 or captured != min(requested, 16)
            or (complete and status != 0) or (not complete and ended)):
        raise ValueError("Некорректные поля SCANNER_UART_TX_START")
    raw = b''.join(n.to_bytes(4, 'little') for n in v[8:])
    if any(raw[captured:]):
        raise ValueError("Ненулевое заполнение после TX-байтов")
    if not sequence:
        if any((started, ended, errors, requested, baud)) or state != 255:
            raise ValueError("TX-данные без номера попытки")
        return "START_DECODE: попыток передачи с запуска ещё не было."
    if status == 255 or not requested:
        raise ValueError("TX-попытка без вызова HAL или данных")
    statuses = {0:'HAL_OK', 1:'HAL_ERROR', 2:'HAL_BUSY', 3:'HAL_TIMEOUT'}
    lines = [f"START_DECODE TX попытка №{sequence}, {baud} бод; MCU tick {started} мс",
             f"TX передано в HAL ({captured} из {requested} байт): {raw[:captured].hex(' ').upper()}",
             f"HAL_UART_Transmit_DMA: {statuses[status]}; gState после вызова: 0x{hal_state:02X}",
             (f"TX completion callback: получен, MCU tick {ended} мс; интервал {(ended-started) & 0xFFFFFFFF} мс"
              if complete else "TX completion callback: не зарегистрирован для этой попытки"),
             f"Наблюдавшиеся ошибки UART при этой передаче: 0x{errors:08X}",
             "STOP_DECODE не перезаписывает этот снимок. HAL_OK означает принятие передачи DMA; "
             "completion — завершение со стороны MCU, не подтверждение приёма сканером."]
    if captured < requested:
        lines.append(f"Снимок TX усечён: не сохранено {requested-captured} байт.")
    return '\n'.join(lines)


# --- Read-only 0603 probe: CAN completion and SSI validity are separate ---
def parse_scanner_revision_capture(payload):
    if len(payload) < 12 or len(payload) % 6:
        raise ValueError("Неполный захват версии сканера")
    schema, flags = payload[:2]
    length = int.from_bytes(payload[2:4], "little")
    if schema != 1 or flags & ~1 or length > 192:
        raise ValueError("Некорректный заголовок захвата версии")
    expected = ((8 + length + 5) // 6) * 6
    if len(payload) != expected or any(payload[8 + length:]):
        raise ValueError("Неверная длина или заполнение захвата версии")
    return payload[8:8 + length], bool(flags & 1), int.from_bytes(payload[4:8], "little")


def format_scanner_revision_capture(payload):
    raw, overflow, errors = parse_scanner_revision_capture(payload)
    lines = ["REQUEST_REVISION: 04 A3 04 00 FF 55; захват RX 3 с завершён",
             f"RX ({len(raw)} байт): " + (raw.hex(" ").upper() if raw else "ответ не зарегистрирован"),
             f"Ошибки UART за захват: 0x{errors:08X}"]
    if overflow:
        lines.append("Захват усечён: сохранены первые 192 байта.")
    offset, revision, found, continuation = 0, bytearray(), False, False
    while offset < len(raw):
        length = raw[offset]
        if length < 4 or offset + length + 2 > len(raw):
            lines.append("Неполный или некорректный SSI-пакет; версия не подтверждена.")
            return "\n".join(lines)
        frame = raw[offset:offset + length + 2]
        if int.from_bytes(frame[-2:], "big") != (-sum(frame[:-2]) & 0xFFFF) or frame[2] != 0:
            lines.append("Неверный SSI checksum/source; версия не подтверждена.")
            return "\n".join(lines)
        if frame[1] == 0xA4:
            if frame[3] & ~0x03:
                lines.append(f"Версия не подтверждена: неизвестные биты status 0x{frame[3]:02X}; версия не подтверждена.")
                return "\n".join(lines)
            found = True
            revision.extend(frame[4:-2])
            continuation = bool(frame[3] & 2)
        elif frame[1] == 0xD1:
            if length != 5:
                lines.append(f"CMD_NAK неверной длины {length}; пакет некорректен, версия не подтверждена.")
                return "\n".join(lines)
            lines.append("Сканер ответил CMD_NAK: " + frame[4:-2].hex(" ").upper())
        elif frame[1] == 0xD0:
            lines.append("Получен CMD_ACK; сам по себе он не содержит версии.")
        else:
            lines.append(f"Получен SSI opcode 0x{frame[1]:02X}.")
        offset += length + 2
    if found and not continuation and not overflow and not errors:
        lines.append("REPLY_REVISION: " + repr(bytes(revision).decode("ascii", errors="backslashreplace")))
    else:
        lines.append("Полный ответ REPLY_REVISION не подтверждён.")
    return "\n".join(lines)


def format_scanner_beep_capture(payload):
    raw, overflow, errors = parse_scanner_revision_capture(payload)
    lines = ["BEEP: 05 E6 04 00 00 FF 11; один короткий высокий сигнал; захват RX 3 с завершён",
             f"RX ({len(raw)} байт): " + (raw.hex(" ").upper() if raw else "ответ не зарегистрирован"),
             f"Ошибки UART за захват: 0x{errors:08X}"]
    offset, ack, nak, invalid = 0, False, False, False
    while offset < len(raw):
        length = raw[offset]
        if length < 4 or offset + length + 2 > len(raw):
            invalid = True
            break
        frame = raw[offset:offset + length + 2]
        if int.from_bytes(frame[-2:], "big") != (-sum(frame[:-2]) & 65535) or frame[2] != 0:
            invalid = True
            break
        if frame[1] == 0xD0 and length == 4 and frame[3] & ~1 == 0:
            ack = True
        elif frame[1] == 0xD1:
            if length != 5:
                invalid = True
                break
            nak = True
            lines.append("CMD_NAK: " + frame[4:-2].hex(" ").upper())
        else:
            lines.append(f"SSI opcode 0x{frame[1]:02X}; status 0x{frame[3]:02X}")
        offset += length + 2
    if overflow:
        lines.append("Захват усечён.")
    if invalid:
        lines.append("Неполный или некорректный SSI-пакет/checksum/source.")
    if ack and not (nak or invalid or overflow or errors):
        lines.append("Получен SSI CMD_ACK в окне BEEP; наличие звука проверяется отдельно.")
    else:
        lines.append("Подтверждение SSI CMD_ACK не получено или захват содержит ошибки.")
    return "\n".join(lines)
