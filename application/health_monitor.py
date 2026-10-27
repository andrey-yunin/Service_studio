"""Studio F007 background clients; proposed ecosystem period, no recovery policy.

Scheduling is independent of response completion. Local transport ownership
serializes captures; delayed clients retain their deadline without catch-up.
"""
from dataclasses import dataclass
from enum import Enum

from domain.common_services import ServiceResult

HEALTH_PERIOD_MS = 10_000


class HealthState(Enum):
    WAITING = "Ожидает опроса"
    ACTIVE = "Ожидание ACK / DATA / DONE"
    OK = "Полный ответ"
    FAILED = "Ошибка проверки"


@dataclass
class HealthClient:
    node: int
    identity: tuple
    role: str
    next_due_ms: float = 0
    state: HealthState = HealthState.WAITING
    last_success_ms: int | None = None
    last_started_ms: int | None = None
    failures: int = 0
    result: ServiceResult | None = None
    last_good_metrics: tuple = ()
    deferred: str = ""


class HealthMonitor:
    def __init__(self):
        self.clients = {}
        self.enabled = False
        self.active: HealthClient | None = None
        self.next_slot_ms = 0

    @property
    def spacing_ms(self):
        return HEALTH_PERIOD_MS / max(1, len(self.clients))

    def sync(self, inventory, now_ms):
        clients = {}
        for node, info in sorted(inventory.items()):
            if info.get("status", "DONE") != "DONE":
                continue  # ACK/partial/invalid discovery rows are not confirmed clients.
            identity = (info.get("uid"), info.get("type_id"))
            previous = self.clients.get(node)
            clients[node] = (previous if previous and previous.identity == identity else
                             HealthClient(node, identity, info.get("role", "")))
        changed = (set(clients) != set(self.clients) or
                   any(self.clients.get(n) is not c for n, c in clients.items()))
        self.clients = clients
        if changed:
            self._schedule(now_ms)

    def _schedule(self, now_ms):
        # Re-space after an inventory change; never create missed-query debt.
        for index, client in enumerate(self.clients.values()):
            earliest = (client.last_started_ms + HEALTH_PERIOD_MS
                        if client.last_started_ms is not None else now_ms)
            client.next_due_ms = max(earliest, now_ms + index * self.spacing_ms)
        self.next_slot_ms = now_ms

    def start(self, now_ms):
        self.enabled = True
        self._schedule(now_ms)

    def stop(self):
        # An already sent query completes normally; no new queries are selected.
        self.enabled = False

    def take_due(self, now_ms, blocked="", blocked_nodes=None):
        if not self.enabled or self.active is not None:
            return None
        due = sorted((c for c in self.clients.values() if c.next_due_ms <= now_ms),
                     key=lambda c: (c.next_due_ms, c.node))
        blocked_nodes = blocked_nodes or {}
        for client in due:
            client.deferred = blocked or blocked_nodes.get(client.node, "")
        ready = [c for c in due if not c.deferred]
        if blocked or not ready or now_ms < self.next_slot_ms:
            return None
        client = self.active = ready[0]
        client.state = HealthState.ACTIVE
        client.deferred = ""
        client.last_started_ms = now_ms
        client.next_due_ms = now_ms + HEALTH_PERIOD_MS
        self.next_slot_ms = (now_ms + self.spacing_ms
                             if now_ms - self.next_slot_ms >= self.spacing_ms else
                             self.next_slot_ms + self.spacing_ms)
        return client

    def finish(self, client, result, now_ms):
        if self.active is client:
            self.active = None
        # A replacement at the same NodeID must not inherit an old reply.
        if self.clients.get(client.node) is not client:
            return
        client.result = result
        client.state = HealthState.OK if result.ok else HealthState.FAILED
        if result.ok:
            client.last_success_ms = now_ms
            client.failures = 0
            client.last_good_metrics = result.metrics
        else:
            client.failures += 1
