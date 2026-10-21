"""Fluidics service replies; output telemetry is not part of F007."""

from dataclasses import dataclass
import struct

from domain.dds240_decoder import decode_frame, error_name


@dataclass(frozen=True)
class FluidicsServiceReply:
    ok: bool
    message: str
    uid: bytes | None = None
    metrics: tuple = ()


def parse_fluidics_service(frames, node, command, param=0):
    """Validate one service capture, including sequence/EOT and F005 source."""
    ack = done = False
    chunks = []
    metrics = {}
    reply_node = param if command == 0xF005 else node
    sequences = {0xF001: (0, 1, 0x82), 0xF004: (0, 0x81)}.get(command)

    def fail(message):
        return FluidicsServiceReply(False, message)

    for raw in frames:
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None or fields.dst != 0x10 or fields.src not in (node, reply_node):
            continue
        if not raw.is_extended_id or raw.dlc != 8 or fields.reserved:
            return fail("Malformed Fluidics service response")
        kind = decoded.frame_type
        # A finite RUN can finish while a service exchange is in progress.
        if kind in ("ACK", "NACK", "DONE") and decoded.command_code != command:
            continue
        if kind not in ("ACK", "NACK", "DATA", "DONE"):
            continue
        if done:
            return fail("Service response after DONE")
        if kind == "NACK":
            return fail(f"NACK {error_name(decoded.error_code)}")
        if kind == "ACK":
            if ack or fields.src != node:
                return fail("Duplicate or wrong-source ACK")
            ack = True
        elif kind == "DATA":
            if not ack or fields.src != node:
                return fail("DATA without matching ACK")
            if sequences is not None:
                if len(chunks) >= len(sequences) or decoded.sequence != sequences[len(chunks)]:
                    return fail("Invalid UID fragment sequence")
                chunks.append(decoded.payload)
            elif command == 0xF007:
                metric, value = struct.unpack("<HI", decoded.payload)
                if decoded.sequence != 0x80 or metric not in range(1, 19) or metric in metrics:
                    return fail("Invalid or duplicate F007 metric")
                metrics[metric] = value
            else:
                return fail("Unexpected service DATA")
        elif kind == "DONE":
            selector = param if command == 0xF005 else 0
            if not ack or fields.src != reply_node or decoded.payload[0] != selector:
                return fail("Invalid DONE source/selector or missing ACK")
            done = True

    if not done:
        return fail("No complete service response within exchange window")
    uid = None
    if sequences is not None:
        if len(chunks) != len(sequences):
            return fail("Incomplete UID fragments")
        blob = b"".join(chunks)
        if command == 0xF001:
            if blob[0] != 3 or blob[3] != 16 or any(blob[16:]):
                return fail("Invalid Fluidics identity")
            uid = blob[4:16]
        else:
            uid = blob
    if command == 0xF007 and len(metrics) != 18:
        return fail("Incomplete F007: expected all 18 metrics")
    return FluidicsServiceReply(True, "DONE", uid, tuple(metrics.items()))
