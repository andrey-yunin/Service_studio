"""Fluidics service replies; output telemetry is not part of F007."""

from dataclasses import dataclass

from domain.common_services import parse_service_exchange


@dataclass(frozen=True)
class FluidicsServiceReply:
    ok: bool
    message: str
    uid: bytes | None = None
    metrics: tuple = ()


def parse_fluidics_service(frames, node, command, param=0):
    """Validate one service capture, including sequence/EOT and F005 source."""
    result = parse_service_exchange(frames, node, command, param, device_type=3, channels=16)
    return FluidicsServiceReply(result.ok, result.message, result.uid, result.metrics)
