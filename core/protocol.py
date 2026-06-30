from enum import IntEnum

class CanPriority(IntEnum):
    HIGH = 0
    NORMAL = 1

class CanMsgType(IntEnum):
    COMMAND = 0
    ACK = 1
    NACK = 2
    DATA_DONE_LOG = 3

class CanSubType(IntEnum):
    DONE = 0x01
    DATA = 0x02
    LOG = 0x03

class CanAddr(IntEnum):
    BROADCAST = 0x00
    HOST = 0x01
    CONDUCTOR = 0x10
    THERMO_BOARD_DEFAULT = 0x40

class CanCmd(IntEnum):
    # Universal Service (0xF0xx)
    SRV_GET_DEVICE_INFO = 0xF001
    SRV_REBOOT = 0xF002
    SRV_FLASH_COMMIT = 0xF003
    SRV_SET_NODE_ID = 0xF005
    SRV_FACTORY_RESET = 0xF006

    # Thermo Specific (0xF1xx)
    SRV_SCAN_1WIRE = 0xF101
    SRV_GET_PHYS_ID = 0xF102
    SRV_SET_CHANNEL_MAP = 0xF103
    SRV_GET_CHANNEL_MAP = 0xF104

    # Operational
    SENSOR_GET_TEMP = 0x9011
    SENSOR_GET_ALL_TEMPS = 0x9010

class CanError(IntEnum):
    NONE = 0x0000
    UNKNOWN_CMD = 0x0001
    INVALID_SENSOR_ID = 0x0002
    SENSOR_FAILURE = 0x0003
    INVALID_KEY = 0x0004
    FLASH_WRITE = 0x0005
    INVALID_PARAM = 0x0006
    BUSY = 0x0007

def build_can_id(priority: int, msg_type: int, dst: int, src: int) -> int:
    return ((priority & 0x07) << 26) | \
           ((msg_type & 0x03) << 24) | \
           ((dst & 0xFF) << 16) | \
           ((src & 0xFF) << 8)

def parse_can_id(can_id: int):
    return {
        "priority": (can_id >> 26) & 0x07,
        "msg_type": (can_id >> 24) & 0x03,
        "dst": (can_id >> 16) & 0xFF,
        "src": (can_id >> 8) & 0xFF
    }
