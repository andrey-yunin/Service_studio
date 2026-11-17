"""Wire requests for the current STM32F103_step_motors_refactored dispatcher."""

import struct

ROTATE, HOME, CONTINUOUS, STOP = 0x0101, 0x0102, 0x0103, 0x0104
MOTION_COMMANDS = frozenset((ROTATE, HOME, CONTINUOUS, STOP))


def motion_request(node, command, motor_id, param=0, rotate_speed=None):
    """Validate without rounding or truncation; build exactly eight CAN bytes.

    ROTATE: signed steps32 at3..6, speed/4 at7 (4..1020 STEP/s).
    HOME: protocol-test encoding only (unsigned speed16 at3..4); the current
    firmware returns NACK INVALID_PARAM and does not perform software zeroing.
    CONTINUOUS: unsigned speed/100 at3; uses the axis's existing direction.
    STOP: no parameters. Common service requests belong to their own layer.
    """
    if not isinstance(node, int) or not 0x20 <= node <= 0x2F:
        raise ValueError('Motion NodeID must be 0x20..0x2F')
    if command not in MOTION_COMMANDS:
        raise ValueError('Unsupported Motion command')
    if not isinstance(motor_id, int) or not 0 <= motor_id < 8:
        raise ValueError('Motion motor_id must be 0..7')
    if not isinstance(param, int):
        raise ValueError('Motion parameter must be an integer')
    payload = bytearray(struct.pack('<HB', command, motor_id) + bytes(5))
    if command == ROTATE:
        # INT32_MIN triggers signed negation overflow in the current dispatcher.
        if not -0x7FFFFFFF <= param <= 0x7FFFFFFF:
            raise ValueError('Steps must be -2147483647..2147483647')
        if (not isinstance(rotate_speed, int) or not 4 <= rotate_speed <= 1020
                or rotate_speed % 4):
            raise ValueError('ROTATE speed must be 4..1020 STEP/s, a multiple of4')
        payload[3:7] = struct.pack('<i', param)
        payload[7] = rotate_speed // 4
    elif command == HOME:
        if rotate_speed is not None or not 1 <= param <= 20000:
            raise ValueError('Software-zero speed must be 1..20000 STEP/s')
        payload[3:5] = struct.pack('<H', param)
    elif command == CONTINUOUS:
        if rotate_speed is not None or not 100 <= param <= 20000 or param % 100:
            raise ValueError('Continuous speed must be 100..20000 STEP/s, a multiple of100')
        payload[3] = param // 100
    elif param != 0 or rotate_speed is not None:
        raise ValueError('STOP has no step or speed parameter')
    return bytes(payload)


MOTION_TMC_BLOCK = 0xD103
MOTION_TMC_SCHEMA = 1
TMC_STAGES = {
    0: "Настройка ещё не начата", 1: "Инициализация UART-дескриптора",
    2: "Чтение IOIN / проверка TMC2209 и EN", 3: "Запись NODECONF / IFCNT",
    4: "Чтение GCONF", 5: "Запись GCONF", 6: "Проверка GCONF",
    7: "Настройка тока IHOLD_IRUN", 8: "Запись TPOWERDOWN",
    9: "Отключение внутреннего генератора VACTUAL", 10: "Чтение CHOPCONF",
    11: "Запись CHOPCONF", 12: "Настройка микрошага", 13: "Проверка CHOPCONF",
    14: "Чтение IFCNT", 15: "Проверка GSTAT", 16: "Проверка DRV_STATUS", 17: "Завершено",
}


def format_tmc_diagnostics(records, motor_id):
    """Schema v1 only; never interpret missing register values as zero."""
    values = {int.from_bytes(r[:2], "little"): int.from_bytes(r[2:], "little") for r in records}
    if len(records) != 12 or set(values) != set(range(1, 13)) or any(len(r) != 6 for r in records):
        raise ValueError("Неполный или неизвестный состав MOTION_TMC v1")
    if (values[1] != motor_id or values[2] not in range(4) or values[3] not in (0, 1)
            or values[4] not in TMC_STAGES or values[5] not in range(4) or values[6] & ~0x3F):
        raise ValueError("Некорректные значения MOTION_TMC v1")
    states = ("Ещё не начата", "Выполняется", "Успешна", "ОШИБКА")
    statuses = ("HAL_OK", "HAL_ERROR", "HAL_BUSY", "HAL_TIMEOUT")
    lines = [f"motor_id {motor_id} — сохранённый результат настройки после reset",
             "Это снимок запуска, не текущие измерения UART или вращения.",
             f"Настройка: {states[values[2]]}; ready={values[3]}",
             f"Этап {values[4]}: {TMC_STAGES[values[4]]}",
             f"Результат операции: {statuses[values[5]]}"]
    if values[2] == 1:
        lines.append("Настройка ещё выполняется; результат операции может относиться к предыдущему этапу.")
    if values[2] == 3 and values[5] == 3:
        lines.append("Не получен корректный ответ в срок: проверьте питание, UART RX/TX и адрес MS1/MS2.")
    if values[2] == 3 and values[4] == 2 and values[6] & 1:
        if values[7] >> 24 != 0x21:
            lines.append("IOIN: версия не соответствует TMC2209 (ожидается 0x21).")
        if not values[7] & 1:
            lines.append("IOIN: ENN был LOW во время настройки (ожидается HIGH).")
    for bit, (key, name) in enumerate(zip(range(7, 13), ("IOIN", "GCONF", "CHOPCONF", "IFCNT", "GSTAT", "DRV_STATUS"))):
        text = f"0x{values[key]:08X}" if values[6] & (1 << bit) else "нет данных"
        lines.append(f"{name}: {text}")
    return "\n".join(lines)


MOTION_UART_TRACE_BLOCK = 0xD106


def format_uart_trace(records, motor_id):
    """D106 v1: last completed software exchange; TX bytes are requested bytes."""
    if len(records) != 12 or any(len(r) != 6 for r in records):
        raise ValueError("Неполная UART-трасса")
    v = {int.from_bytes(r[:2], "little"): int.from_bytes(r[2:], "little") for r in records}
    if set(v) != set(range(1, 13)) or v[12] != 0:
        raise ValueError("Неизвестный состав UART-трассы")
    if not v[1]:
        return "UART: завершённых обменов пока нет."
    addr, reg, write = v[2] & 255, (v[2] >> 8) & 255, v[2] >> 16
    arm, sent, result, offset = ((v[3] >> shift) & 255 for shift in (0, 8, 16, 24))
    tx_len, rx_len = v[4] & 255, v[4] >> 8
    if (addr > 3 or reg > 127 or write not in (0, 1) or tx_len != (8 if write else 4)
            or rx_len > 12 or arm not in (0, 1, 2, 3, 255) or sent not in (0, 1, 2, 3, 255)
            or result not in range(4) or offset not in (0, 1, 2, 3, 4, 255)
            or (offset != 255 and offset + 8 > rx_len)):
        raise ValueError("Некорректные значения UART-трассы")
    tx = b"".join(v[i].to_bytes(4, "little") for i in (7, 8))[:tx_len]
    rx = b"".join(v[i].to_bytes(4, "little") for i in (9, 10, 11))[:rx_len]
    statuses = {0: "HAL_OK", 1: "HAL_ERROR", 2: "HAL_BUSY", 3: "HAL_TIMEOUT", 255: "не выполнялось"}
    lines = [f"UART motor_id {motor_id}: последний завершённый обмен №{v[1]}",
             f"USART{1 if motor_id < 4 else 2}; адрес {addr}; регистр 0x{reg:02X}; {'запись' if write else 'чтение'}; {v[5]} мс",
             f"TX запрос ({tx_len} байт): {tx.hex(' ').upper()}",
             f"Запуск приёма: {statuses[arm]}; передача HAL: {statuses[sent]}",
             f"RX ({rx_len} байт): {rx.hex(' ').upper() if rx else 'нет принятых байтов'}",
             f"Результат обмена: {statuses[result]}; ошибки HAL UART: 0x{v[6]:08X}"]
    if write:
        lines.append("При записи RX не захватывался; принятие записи проверяется отдельным чтением IFCNT.")
    elif offset != 255:
        lines.append(f"Корректный ответ с CRC: смещение {offset} в RX.")
    elif rx == tx:
        lines.append("Получено только эхо запроса; корректного ответа драйвера нет.")
    elif rx:
        lines.append("Приняты байты, но корректный ответ с ожидаемым адресом 0xFF, регистром и CRC не найден.")
    else:
        lines.append("Корректного ответа драйвера нет.")
    lines.append("TX — байты, переданные в HAL; это не измерение сигнала на выводе МК.")
    return "\n".join(lines)
