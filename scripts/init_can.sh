#!/usr/bin/env bash
set -euo pipefail

ACTION="setup"
if [[ "${1:-}" == "setup" || "${1:-}" == "down" ]]; then
    ACTION="${1}"
    shift
fi

IFACE="${1:-can0}"
BITRATE="${2:-1000000}"
RESTART_MS="${3:-100}"
LOOPBACK="${4:-off}"

if [[ ! "${IFACE}" =~ ^can[0-9]+$ ]]; then
    echo "invalid interface: ${IFACE}" >&2
    exit 2
fi

if [[ "${ACTION}" == "down" ]]; then
    ip link set "${IFACE}" down
    ip -details -statistics link show "${IFACE}"
    exit 0
fi

if [[ "${ACTION}" != "setup" ]]; then
    echo "invalid action: ${ACTION}" >&2
    exit 2
fi

if [[ ! "${BITRATE}" =~ ^[0-9]+$ ]] || [[ "${BITRATE}" -le 0 ]]; then
    echo "invalid bitrate: ${BITRATE}" >&2
    exit 2
fi

if [[ ! "${RESTART_MS}" =~ ^[0-9]+$ ]]; then
    echo "invalid restart_ms: ${RESTART_MS}" >&2
    exit 2
fi

if [[ "${LOOPBACK}" != "on" && "${LOOPBACK}" != "off" ]]; then
    echo "invalid loopback: ${LOOPBACK}" >&2
    exit 2
fi

ip link set "${IFACE}" down 2>/dev/null || true
ip link set "${IFACE}" type can bitrate "${BITRATE}" restart-ms "${RESTART_MS}" loopback "${LOOPBACK}"
ip link set "${IFACE}" up
ip -details -statistics link show "${IFACE}"
