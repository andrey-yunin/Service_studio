from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class FrameDirection(str, Enum):
    RX = "RX"
    TX = "TX"
    UNKNOWN = "not decoded"


@dataclass(frozen=True)
class RawCanFrame:
    arbitration_id: int
    data: bytes
    timestamp: float = 0.0
    channel: str = ""
    is_extended_id: bool = True
    direction: FrameDirection = FrameDirection.UNKNOWN

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def data_hex(self) -> str:
        return " ".join(f"{byte:02X}" for byte in self.data)


@dataclass(frozen=True)
class CanIdFields:
    priority: int
    msg_type: int
    dst: int
    src: int
    reserved: int


@dataclass(frozen=True)
class DecodedFrame:
    raw: RawCanFrame
    id_fields: Optional[CanIdFields]
    frame_type: str
    command_code: Optional[int] = None
    error_code: Optional[int] = None
    subtype: Optional[int] = None
    sequence: Optional[int] = None
    payload: bytes = b""
    valid_dlc: bool = False
    description: str = ""
    priority_text: str = "N/A"
    src_text: str = "N/A"
    dst_text: str = "N/A"
    reserved_text: str = "N/A"
    subtype_text: str = "N/A"
    subtype_label: str = "N/A"
    command_code_text: str = "N/A"
    command_label: str = "N/A"
    command_group: str = "N/A"
    error_code_text: str = "N/A"
    error_label: str = "N/A"
