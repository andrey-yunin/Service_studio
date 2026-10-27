"""Executor metadata from dds240_global_config.h; never infer identity by address."""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class ExecutorProfile:
    role: str
    channels: int
    address_base: int

    @property
    def address_last(self):
        return self.address_base + 15


EXECUTOR_PROFILES = MappingProxyType({
    1: ExecutorProfile("Step Motors", 8, 0x20),
    2: ExecutorProfile("Thermo", 8, 0x40),
    3: ExecutorProfile("Fluidics", 16, 0x30),
    4: ExecutorProfile("Photometer", 8, 0x50),
    5: ExecutorProfile("Scanner", 1, 0x60),
    6: ExecutorProfile("LLD", 1, 0x70),
    7: ExecutorProfile("Heater/Cooler", 4, 0x80),
    8: ExecutorProfile("Sensors", 20, 0x90),
})
