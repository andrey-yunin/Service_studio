"""Application-level tests with no Qt, sockets or hardware."""
import struct
import pytest
from application.uart_diagnostics_service import UartDiagnosticsService
from domain.common_services import ServiceResult
from domain.uart_diagnostics import UART_PROFILES, select_uart_blocks

CAPS = (bytes.fromhex('03d101830000'), bytes.fromhex('06d101830000'))
SUMMARY = tuple(struct.pack('<HI', i, v) for i, v in enumerate((0,3,0,2,3,0,0,0,0,0,0,0), 1))
TRACE = tuple(struct.pack('<HI', i, 0) for i in range(1,13))


def make():
    sent, states = [], []
    return UartDiagnosticsService(lambda *a:sent.append(a), states.append), sent, states


def deliver(service, node, cmd, param, records):
    return service.accept(node, cmd, param, ServiceResult(True, 'DONE', diagnostic_records=records))


def test_success_structured_records_and_duplicate_rejection():
    service, sent, states = make()
    assert service.start(0x23, 1)
    assert not service.start(0x24, 1)
    assert not deliver(service, 0x24, 0xF020, 0, CAPS)
    deliver(service, 0x23, 0xF020, 0, CAPS)
    assert not deliver(service, 0x23, 0xF021, 0x1D103, SUMMARY)
    deliver(service, 0x23, 0xF021, 0xD103, SUMMARY)
    assert not deliver(service, 0x23, 0xF021, 0xD103, SUMMARY)
    deliver(service, 0x23, 0xF021, 0xD106, TRACE)
    assert sent == [(0x23,0xF020,0,0), (0x23,0xF021,0,0xD103), (0x23,0xF021,0,0xD106)]
    assert not service.busy and service.state.status == 'complete'
    assert service.state.blocks[0].records == SUMMARY
    assert service.state.blocks[1].records == TRACE


def test_sessions_and_invalidation_are_independent():
    a, sa, _ = make()
    b, sb, _ = make()
    a.start(0x20, 1)
    b.start(0x21, 1)
    a.invalidate()
    assert not deliver(a, 0x20, 0xF020, 0, CAPS)
    assert a.state is None
    deliver(b, 0x21, 0xF020, 0, CAPS[:1])
    deliver(b, 0x21, 0xF021, 0xD103, SUMMARY)
    assert b.state.status == 'partial' and 'не предоставляет байты UART' in b.state.message
    assert len(sa) == 1 and len(sb) == 2


@pytest.mark.parametrize('kind,index,mock,status',[(99,0,False,'unsupported'),
    (1,1,False,'unsupported'), (1,0,True,'mock')])
def test_unavailable_never_sends(kind,index,mock,status):
    service, sent, _ = make()
    assert not service.start(0x60,kind,index,mock=mock)
    assert not sent and service.state.status == status and not service.busy
    if kind == 99:
        assert 'RX неизвестно' in service.state.message


@pytest.mark.parametrize('caps',[(CAPS[0],CAPS[0]), (b'bad',), (bytes.fromhex('03d101830100'),)])
def test_malformed_caps(caps):
    with pytest.raises(ValueError):
        select_uart_blocks(UART_PROFILES[1], caps)


def test_failures_do_not_publish_partial_block_and_can_retry():
    service, sent, _ = make()
    service.start(0x20,1)
    deliver(service,0x20,0xF020,0,CAPS)
    deliver(service,0x20,0xF021,0xD103,SUMMARY[:-1])
    assert service.state.status == 'error' and not service.state.blocks
    service.start(0x20,1)
    deliver(service,0x20,0xF020,0,CAPS)
    deliver(service,0x20,0xF021,0xD103,SUMMARY)
    service.accept(0x20,0xF021,0xD106,ServiceResult(False,'timeout'))
    assert service.state.status == 'error' and len(service.state.blocks) == 1
    assert 'timeout' in service.state.message and 'Этап 2' in service.state.message
    assert not service.busy


def test_send_exception_finishes_session():
    def fail(*_):
        raise RuntimeError('adapter unavailable')
    states = []
    service = UartDiagnosticsService(fail, states.append)
    service.start(0x20,1)
    assert not service.busy and service.state.status == 'error'
    assert 'adapter unavailable' in service.state.message


@pytest.mark.parametrize("index", [2, 6])
def test_each_uart_uses_selected_motor_for_both_blocks(index):
    service, sent, states = make()
    assert service.start(0x20, 1, index)
    deliver(service, 0x20, 0xF020, 0, CAPS)
    summary = (struct.pack('<HI', 1, index),) + SUMMARY[1:]
    assert sent[-1] == (0x20, 0xF021, 0, (index << 16) | 0xD103)
    assert not deliver(service, 0x20, 0xF021, 0xD103, SUMMARY)
    deliver(service, 0x20, 0xF021, (index << 16) | 0xD103, summary)
    assert sent[-1] == (0x20, 0xF021, 0, (index << 16) | 0xD106)
    deliver(service, 0x20, 0xF021, (index << 16) | 0xD106, TRACE)
    assert service.state.status == 'complete'
    assert f'motor_id {index}' in service.state.blocks[0].text


@pytest.mark.parametrize('node,kind',[(0x21, 5), (0x6F, 1), (0x40, 5)])
def test_node_outside_device_family_never_sends(node, kind):
    service, sent, _ = make()
    assert not service.start(node, kind, 0)
    assert not sent and service.state.status == 'error' and not service.busy
    assert 'вне семейства' in service.state.message
