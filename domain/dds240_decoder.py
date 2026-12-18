from __future__ import annotations

import struct

from domain.can_frame import CanIdFields, DecodedFrame, RawCanFrame


CAN_FRAME_DLC = 8

CAN_MSG_TYPE_COMMAND = 0
CAN_MSG_TYPE_ACK = 1
CAN_MSG_TYPE_NACK = 2
CAN_MSG_TYPE_DATA_DONE_LOG = 3

CAN_SUB_TYPE_DONE = 0x01
CAN_SUB_TYPE_DATA = 0x02
CAN_SUB_TYPE_LOG = 0x03

# CAN addresses
CAN_ADDR_BROADCAST = 0x00
CAN_ADDR_HOST = 0x01
CAN_ADDR_CONDUCTOR = 0x10

# Command codes (canonical constants)
CMD_SRV_GET_DEVICE_INFO = 0xF001
CMD_SRV_REBOOT = 0xF002
CMD_SRV_FLASH_COMMIT = 0xF003
CMD_SRV_GET_UID = 0xF004
CMD_SRV_SET_NODE_ID = 0xF005
CMD_SRV_FACTORY_RESET = 0xF006
CMD_SRV_GET_STATUS = 0xF007

# Sensor optical/reed board: canonical dds240_global_config.h allocations.
CAN_DEVICE_TYPE_SENSOR = 0x08
CAN_ADDR_SENSOR_BOARD_BASE = 0x90
CAN_ADDR_SENSOR_BOARD_LAST = 0x9F
CAN_CMD_SENSOR_GET_INSTALLED_MASK = 0x9022
CAN_CMD_SENSOR_SET_INSTALLED_MASK = 0x9023
CAN_CMD_SENSOR_SEARCH_POSITION = 0x9024
CAN_CMD_SENSOR_READ_STATE = 0x9025
CAN_SENSOR_RESOURCE_DISPENSER_DISC = 0
CAN_SENSOR_RESOURCE_MIXER_DISC = 1
CAN_SENSOR_RESOURCE_REAGENT_ROTOR = 2
CAN_SENSOR_RESOURCE_REACTION_ROTOR = 3

NA = "N/A"
NO_LOCAL_LABEL = "no local label"
NOT_PRESENT = "not present"
NOT_DECODED = "not decoded"
FORMAT_ISSUE = "format issue"

MSG_TYPE_NAMES = {
    CAN_MSG_TYPE_COMMAND: "COMMAND",
    CAN_MSG_TYPE_ACK: "ACK",
    CAN_MSG_TYPE_NACK: "NACK",
    CAN_MSG_TYPE_DATA_DONE_LOG: "DATA_DONE_LOG",
}

SUBTYPE_NAMES = {
    CAN_SUB_TYPE_DONE: "DONE",
    CAN_SUB_TYPE_DATA: "DATA",
    CAN_SUB_TYPE_LOG: "LOG",
}

COMMAND_NAMES = {
    # System & Service
    0xF001: "SRV_GET_DEVICE_INFO",
    0xF002: "SRV_REBOOT",
    0xF003: "SRV_COMMIT",
    0xF004: "SRV_GET_UID",
    0xF005: "SRV_SET_NODE_ID",
    0xF006: "SRV_FACTORY_RESET",
    0xF007: "SRV_GET_STATUS",
    0xF020: "SRV_GET_DIAG_CAPS",
    0xF021: "SRV_GET_DIAG_BLOCK",
    0xF101: "SRV_SCAN_1WIRE",
    0xF102: "SRV_GET_PHYS_ID",
    0xF103: "SRV_SET_CHANNEL_MAP",
    0xF104: "SRV_GET_CHANNEL_MAP",
    0xF105: "SRV_SET_CH_MAP_P2",
    # Motors
    0x0101: "MOTOR_ROTATE",
    0x0102: "MOTOR_HOME",
    0x0103: "MOTOR_START_CONTINUOUS",
    0x0104: "MOTOR_STOP",
    # Fluidics
    0x0201: "PUMP_RUN_DURATION",
    0x0202: "PUMP_START",
    0x0203: "PUMP_STOP",
    0x0204: "VALVE_OPEN",
    0x0205: "VALVE_CLOSE",
    # Photometer
    0x0401: "PHOTOMETER_SCAN",
    0x0402: "PHOTOMETER_CALIBRATE",
    0x0403: "PHOTOMETER_GET_WAVELENGTH",
    0x0404: "PHOTOMETER_SCAN_CHANNELS",
    0x0405: "PHOTOMETER_SET_GAIN_LEGACY",
    0xF401: "SRV_PHOTOMETER_SET_GAIN",
    # Scanner
    0x0601: "SCAN_REQUEST",
    0x0602: "SCAN_GET_DATA",
    0x0603: "SCAN_GET_REVISION",
    0x0604: "SCAN_BEEP",
    # LLD (liquid level detection)
    0x0701: "LLD_GET_STATUS",
    0x0702: "LLD_ARM",
    0x0703: "LLD_DISARM",
    0x0704: "LLD_TOUCH_EVENT",
    # Heater/Cooler
    0x0801: "HEATCTRL_SET_POWER",
    0x0802: "HEATCTRL_ENABLE",
    0x0803: "HEATCTRL_DISABLE",
    0x0804: "HEATCTRL_CHANNEL_SELF_TEST",
    0x0810: "HEATCTRL_GET_STATUS",
    0x08FF: "HEATCTRL_SAFE_OFF",
    # Thermo Data
    0x9010: "THERMO_GET_ALL",
    0x9011: "THERMO_GET_TEMP",
    CAN_CMD_SENSOR_GET_INSTALLED_MASK: "SENSOR_GET_INSTALLED_MASK",
    CAN_CMD_SENSOR_SET_INSTALLED_MASK: "SENSOR_SET_INSTALLED_MASK",
    CAN_CMD_SENSOR_SEARCH_POSITION: "SENSOR_SEARCH_POSITION",
    CAN_CMD_SENSOR_READ_STATE: "SENSOR_READ_STATE",
}

COMMAND_GROUPS = {
    CAN_CMD_SENSOR_GET_INSTALLED_MASK: "SENSOR",
    CAN_CMD_SENSOR_SET_INSTALLED_MASK: "SENSOR",
    CAN_CMD_SENSOR_SEARCH_POSITION: "SENSOR",
    CAN_CMD_SENSOR_READ_STATE: "SENSOR",
    0x0801: "HEATER_COOLER",
    0x0802: "HEATER_COOLER",
    0x0803: "HEATER_COOLER",
    0x0804: "HEATER_COOLER",
    0x0810: "HEATER_COOLER",
    0x08FF: "HEATER_COOLER",
    0xF001: "SERVICE",
    0xF002: "PROTECTED_SERVICE",
    0xF003: "PROTECTED_SERVICE",
    0xF004: "SERVICE",
    0xF005: "PROTECTED_SERVICE",
    0xF006: "PROTECTED_SERVICE",
    0xF007: "SERVICE",
    0xF020: "DIAGNOSTIC",
    0xF021: "DIAGNOSTIC",
    0xF101: "THERMO_SERVICE",
    0xF102: "THERMO_SERVICE",
    0xF103: "THERMO_SERVICE",
    0xF104: "THERMO_SERVICE",
    0xF105: "THERMO_SERVICE",
    0x0101: "MOTORS",
    0x0102: "MOTORS",
    0x0103: "MOTORS",
    0x0104: "MOTORS",
    0x0201: "FLUIDICS",
    0x0202: "FLUIDICS",
    0x0203: "FLUIDICS",
    0x0204: "FLUIDICS",
    0x0205: "FLUIDICS",
    0x0401: "PHOTOMETER",
    0x0402: "PHOTOMETER",
    0x0403: "PHOTOMETER",
    0x0404: "PHOTOMETER",
    0x0405: "PHOTOMETER",
    0xF401: "PHOTOMETER",
    0x0601: "SCANNER",
    0x0602: "SCANNER",
    0x0603: "SCANNER",
    0x0604: "SCANNER",
    0x0701: "LLD",
    0x0702: "LLD",
    0x0703: "LLD",
    0x0704: "LLD",
    0x9010: "THERMO_DATA",
    0x9011: "THERMO_DATA",
}

ERROR_NAMES = {
    0xE900: "CAN_ERR_SENSOR_HISTORY_OVERFLOW",
    0xE800: "CAN_ERR_HC_INVALID_CHANNEL",
    0xE801: "CAN_ERR_HC_FEEDBACK_OUT_OF_RANGE",
    0x0000: "CAN_ERR_NONE",
    0x0001: "CAN_ERR_UNKNOWN_CMD",
    0x0002: "CAN_ERR_INVALID_DEVICE_ID",
    0x0003: "CAN_ERR_DEVICE_BUSY",
    0x0004: "CAN_ERR_INVALID_KEY",
    0x0005: "CAN_ERR_FLASH_WRITE",
    0x0006: "CAN_ERR_INVALID_PARAM",
    0xE400: "CAN_ERR_THERMO_SENSOR_FAILURE",
    0xE401: "CAN_ERR_THERMO_SENSOR_NOT_FOUND",
    0xE402: "CAN_ERR_THERMO_COMM",
    0xE403: "CAN_ERR_THERMO_CONVERSION_TIMEOUT",
    0xE404: "CAN_ERR_THERMO_CALIBRATION",
    0xE500: "CAN_ERR_PHOT_CALIBRATION_REQUIRED",
    0xE501: "CAN_ERR_PHOT_ADC_OVER_RANGE",
    0xE502: "CAN_ERR_PHOT_ADC_UNDER_RANGE",
    0xE503: "CAN_ERR_PHOT_GAIN_LIMIT (reserved, not emitted)",
    0xE504: "CAN_ERR_PHOT_BAD_REFERENCE (reserved, not emitted)",
    0xE505: "CAN_ERR_PHOT_LAMP_NOT_STABLE (reserved, not emitted)",
    0xE506: "CAN_ERR_PHOT_ADC_ERROR",
    0xE507: "CAN_ERR_PHOT_MCP_ERROR",
    0xE508: "CAN_ERR_PHOT_SPI_ERROR",
    0xE509: "CAN_ERR_PHOT_CALIBRATION_FAILED",
    0xE50A: "CAN_ERR_PHOT_UNSUPPORTED_WAVELENGTH",
    0xE50B: "CAN_ERR_PHOT_NOT_READY",
    0xE600: "CAN_ERR_SCAN_NO_DATA",
    0xE601: "CAN_ERR_SCAN_HARDWARE",
    0xE602: "CAN_ERR_SCAN_COMM",
    0xE603: "CAN_ERR_SCAN_TIMEOUT",
    0xE700: "CAN_ERR_LLD_NO_DATA (reserved, not emitted)",
    0xE701: "CAN_ERR_LLD_HW_ERROR",
    0xE702: "CAN_ERR_LLD_BUSY",
    0xE703: "CAN_ERR_LLD_NOT_ARMED",
}


def build_can_id(priority: int, msg_type: int, dst: int, src: int) -> int:
    return (
        ((priority & 0x07) << 26)
        | ((msg_type & 0x03) << 24)
        | ((dst & 0xFF) << 16)
        | ((src & 0xFF) << 8)
    )


def parse_can_id(can_id: int) -> CanIdFields:
    return CanIdFields(
        priority=(can_id >> 26) & 0x07,
        msg_type=(can_id >> 24) & 0x03,
        dst=(can_id >> 16) & 0xFF,
        src=(can_id >> 8) & 0xFF,
        reserved=can_id & 0xFF,
    )


def command_name(command_code: int) -> str:
    return COMMAND_NAMES.get(command_code, NO_LOCAL_LABEL)


def command_group(command_code: int) -> str:
    return COMMAND_GROUPS.get(command_code, NO_LOCAL_LABEL)


def error_name(error_code: int) -> str:
    return ERROR_NAMES.get(error_code, NO_LOCAL_LABEL)


def _read_u16_le(data: bytes, offset: int) -> int | None:
    if len(data) < offset + 2:
        return None
    return struct.unpack_from("<H", data, offset)[0]


def _hex_u16(value: int) -> str:
    return f"0x{value:04X}"


def _hex_u8(value: int) -> str:
    return f"0x{value:02X}"


def _dlc_note(raw: RawCanFrame) -> str:
    if raw.dlc == CAN_FRAME_DLC:
        return ""
    return f" format issue: dlc={raw.dlc}, expected={CAN_FRAME_DLC}"


def _decoded_frame(
    raw: RawCanFrame,
    fields: CanIdFields | None,
    frame_type: str,
    description: str,
    **kwargs,
) -> DecodedFrame:
    display = {
        "valid_dlc": raw.dlc == CAN_FRAME_DLC,
        "description": description,
    }
    if fields is not None:
        display.update(
            {
                "priority_text": str(fields.priority),
                "src_text": _hex_u8(fields.src),
                "dst_text": _hex_u8(fields.dst),
                "reserved_text": _hex_u8(fields.reserved),
            }
        )
    display.update(kwargs)
    return DecodedFrame(raw=raw, id_fields=fields, frame_type=frame_type, **display)


def _command_display(command_code: int | None, missing_text: str) -> dict:
    if command_code is None:
        return {
            "command_code_text": missing_text,
            "command_label": missing_text,
            "command_group": missing_text,
        }
    return {
        "command_code": command_code,
        "command_code_text": _hex_u16(command_code),
        "command_label": command_name(command_code),
        "command_group": command_group(command_code),
    }


def _error_display(error_code: int | None, missing_text: str) -> dict:
    if error_code is None:
        return {
            "error_code_text": missing_text,
            "error_label": missing_text,
        }
    return {
        "error_code": error_code,
        "error_code_text": _hex_u16(error_code),
        "error_label": error_name(error_code),
    }


def _subtype_display(subtype: int | None, missing_text: str) -> dict:
    if subtype is None:
        return {
            "subtype_text": missing_text,
            "subtype_label": missing_text,
        }
    return {
        "subtype": subtype,
        "subtype_text": _hex_u8(subtype),
        "subtype_label": SUBTYPE_NAMES.get(subtype, NO_LOCAL_LABEL),
    }


def _command_description(prefix: str, command_code: int | None) -> str:
    if command_code is None:
        return f"{prefix} command={NOT_DECODED}"

    label = command_name(command_code)
    if label == NO_LOCAL_LABEL:
        return f"{prefix} command={_hex_u16(command_code)} label={NO_LOCAL_LABEL}"
    return f"{prefix} command={_hex_u16(command_code)} {label}"


def decode_frame(raw: RawCanFrame) -> DecodedFrame:
    if not raw.is_extended_id:
        return _decoded_frame(
            raw=raw,
            fields=None,
            frame_type=FORMAT_ISSUE,
            description="standard CAN frame; DDS-240 executor protocol uses 29-bit extended ID",
        )

    fields = parse_can_id(raw.arbitration_id)
    frame_type = MSG_TYPE_NAMES.get(fields.msg_type, NO_LOCAL_LABEL)
    dlc_note = _dlc_note(raw)

    if fields.msg_type == CAN_MSG_TYPE_COMMAND:
        command_code = _read_u16_le(raw.data, 0)
        description = (
            f"{_command_description('COMMAND', command_code)} "
            f"dst={_hex_u8(fields.dst)} src={_hex_u8(fields.src)}{dlc_note}"
        )
        return _decoded_frame(
            raw,
            fields,
            frame_type,
            description,
            **_command_display(command_code, NOT_DECODED),
        )

    if fields.msg_type == CAN_MSG_TYPE_ACK:
        command_code = _read_u16_le(raw.data, 0)
        description = f"{_command_description('ACK', command_code)} src={_hex_u8(fields.src)}{dlc_note}"
        return _decoded_frame(
            raw,
            fields,
            frame_type,
            description,
            **_command_display(command_code, NOT_DECODED),
        )

    if fields.msg_type == CAN_MSG_TYPE_NACK:
        command_code = _read_u16_le(raw.data, 0)
        error_code = _read_u16_le(raw.data, 2)
        error_text = (
            f"error={_hex_u16(error_code)} {error_name(error_code)}"
            if error_code is not None
            else f"error={NOT_DECODED}"
        )
        description = f"{_command_description('NACK', command_code)} {error_text} src={_hex_u8(fields.src)}{dlc_note}"
        return _decoded_frame(
            raw,
            fields,
            frame_type,
            description,
            **_command_display(command_code, NOT_DECODED),
            **_error_display(error_code, NOT_DECODED),
        )

    if fields.msg_type == CAN_MSG_TYPE_DATA_DONE_LOG:
        subtype = raw.data[0] if raw.data else None
        subtype_label = SUBTYPE_NAMES.get(subtype, NO_LOCAL_LABEL) if subtype is not None else NOT_DECODED

        if subtype == CAN_SUB_TYPE_DONE:
            command_code = _read_u16_le(raw.data, 1)
            description = f"{_command_description('DONE', command_code)} src={_hex_u8(fields.src)}{dlc_note}"
            return _decoded_frame(
                raw,
                fields,
                subtype_label,
                description,
                payload=raw.data[3:],
                **_subtype_display(subtype, NOT_DECODED),
                **_command_display(command_code, NOT_DECODED),
            )

        if subtype == CAN_SUB_TYPE_DATA:
            sequence = raw.data[1] if len(raw.data) > 1 else None
            description = (
                f"DATA seq={_hex_u8(sequence)} src={_hex_u8(fields.src)}{dlc_note}"
                if sequence is not None
                else f"DATA seq={NOT_DECODED} src={_hex_u8(fields.src)}{dlc_note}"
            )
            return _decoded_frame(
                raw,
                fields,
                subtype_label,
                description,
                sequence=sequence,
                payload=raw.data[2:],
                command_code_text=NOT_PRESENT,
                command_label=NOT_PRESENT,
                command_group=NOT_PRESENT,
                **_subtype_display(subtype, NOT_DECODED),
            )

        if subtype == CAN_SUB_TYPE_LOG:
            level = raw.data[1] if len(raw.data) > 1 else None
            level_text = str(level) if level is not None else NOT_DECODED
            description = f"LOG level={level_text} src={_hex_u8(fields.src)}{dlc_note}"
            return _decoded_frame(
                raw,
                fields,
                subtype_label,
                description,
                payload=raw.data[2:],
                command_code_text=NOT_PRESENT,
                command_label=NOT_PRESENT,
                command_group=NOT_PRESENT,
                **_subtype_display(subtype, NOT_DECODED),
            )

        subtype_text = _hex_u8(subtype) if subtype is not None else NOT_DECODED
        description = f"DATA_DONE_LOG subtype={subtype_text} label={subtype_label} src={_hex_u8(fields.src)}{dlc_note}"
        return _decoded_frame(
            raw,
            fields,
            frame_type,
            description,
            payload=raw.data[1:],
            command_code_text=NOT_PRESENT,
            command_label=NOT_PRESENT,
            command_group=NOT_PRESENT,
            **_subtype_display(subtype, NOT_DECODED),
        )

    return _decoded_frame(raw, fields, frame_type, f"{frame_type}{dlc_note}")
