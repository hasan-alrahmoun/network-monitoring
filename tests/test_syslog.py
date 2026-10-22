import socket
from threading import Event
from unittest.mock import Mock

import pytest

from network_monitoring.infrastructure.syslog import RECEIVE_BUFFER, UdpSyslogReceiver, parse_datagram

VALID = b"<34>Oct 11 22:14:15 claimed-host app: test"
SENDER = ("192.0.2.9", 45678)


def test_valid_and_independent_source():
    message = parse_datagram(VALID, SENDER)
    assert message.parsed
    assert (message.pri, message.facility, message.severity) == (34, 4, 2)
    assert message.timestamp == "Oct 11 22:14:15"
    assert message.hostname == "claimed-host"
    assert message.sender_ip == SENDER[0]
    assert message.sender_port == SENDER[1]
    assert message.content == "app: test"
    assert message.raw_bytes == VALID


@pytest.mark.parametrize("pri", [0, 7, 8, 191])
def test_pri_boundaries(pri):
    message = parse_datagram(f"<{pri}>Jan  1 00:00:00 host msg".encode(), SENDER)
    assert message.parsed
    assert (message.facility, message.severity) == divmod(pri, 8)


@pytest.mark.parametrize("prefix", ["", "<192>", "<-1>", "<999>", "<abc>", "<01>", "<1", "<١>"])
def test_invalid_pri_is_not_invented(prefix):
    data = (prefix + "Oct 11 22:14:15 host msg").encode()
    message = parse_datagram(data, SENDER)
    assert not message.parsed
    assert message.pri is message.facility is message.severity is None
    assert message.raw_bytes == data


@pytest.mark.parametrize("header", ["Oct 11", "Oct 11 22:14", "Feb 30 00:00:00 host msg",
    "Oct 11 24:00:00 host msg", "Oct 11 23:60:00 host msg", "Xxx 11 00:00:00 host msg"])
def test_invalid_timestamp_has_no_host_guess(header):
    message = parse_datagram(("<34>" + header).encode(), SENDER)
    assert not message.parsed
    assert message.timestamp is None
    assert message.hostname is None


@pytest.mark.parametrize("tail,host", [("", None), (" app: msg", None),
    ("app: msg", None), ("host", "host"), ("host ", "host")])
def test_incomplete_host_or_content(tail, host):
    message = parse_datagram(("<34>Oct 11 22:14:15 " + tail).encode(), SENDER)
    assert not message.parsed
    assert message.timestamp == "Oct 11 22:14:15"
    assert message.hostname == host


def test_february_29_without_assuming_a_year():
    message = parse_datagram(b"<34>Feb 29 00:00:00 host msg", SENDER)
    assert message.parsed
    assert message.timestamp == "Feb 29 00:00:00"


def test_invalid_utf8_keeps_exact_original_bytes():
    data = VALID + b"\xff\x00"
    message = parse_datagram(data, SENDER)
    assert not message.parsed
    assert "invalid_utf8" in message.issues
    assert message.raw_bytes == data
    assert "\ufffd" in message.raw_text


@pytest.mark.parametrize("size", [0, 2049, 65507])
def test_rejected_payload_size(size):
    with pytest.raises(ValueError, match="size"):
        parse_datagram(b"x" * size, SENDER)


def test_exactly_2048_bytes_is_accepted():
    data = VALID + b"x" * (2048 - len(VALID))
    assert parse_datagram(data, SENDER).parsed


class FakeClock:
    now = 0.0
    def __call__(self):
        return self.now


def fake_receiver(events):
    clock = FakeClock()
    channel = Mock()
    channel.getsockname.return_value = ("127.0.0.1", 5514)
    iterator = iter(events)
    def receive(size):
        assert size == 65535
        clock.now += 0.01
        try:
            return next(iterator), SENDER
        except StopIteration:
            clock.now += channel.settimeout.call_args.args[0]
            raise socket.timeout
    channel.recvfrom.side_effect = receive
    receiver = UdpSyslogReceiver(socket_factory=Mock(return_value=channel), clock=clock)
    return receiver, channel


def test_multiple_messages_recovery_size_enforcement_and_shutdown():
    receiver, channel = fake_receiver([VALID, b"bad", b"\xff", b"", b"x" * 2049,
                                       b"x" * 65507, VALID + b"x" * (2048-len(VALID)), VALID])
    messages = []
    with receiver:
        counts = receiver.receive_for(0.5, on_message=messages.append)
    assert (counts.received, counts.accepted, counts.rejected, counts.malformed) == (8, 5, 3, 2)
    assert len(messages) == 5
    assert messages[-1].parsed
    channel.bind.assert_called_once_with(("127.0.0.1", 5514))
    channel.close.assert_called_once()
    assert receiver._socket is None


def test_timeout_and_event_shutdown():
    receiver, channel = fake_receiver([])
    with receiver:
        assert receiver.receive_for(0.2).received == 0
        channel.recvfrom.reset_mock()
        stopped = Event()
        stopped.set()
        assert receiver.receive_for(1, stop=stopped).received == 0
        channel.recvfrom.assert_not_called()
    channel.close.assert_called_once()


def test_callback_stop_and_exception_cleanup():
    receiver, channel = fake_receiver([VALID, VALID])
    stopped = Event()
    with receiver:
        assert receiver.receive_for(1, stop=stopped, on_message=lambda message: stopped.set()).received == 1
    channel.close.assert_called_once()
    receiver, channel = fake_receiver([VALID])
    with pytest.raises(RuntimeError):
        with receiver:
            receiver.receive_for(1, on_message=Mock(side_effect=RuntimeError("trusted callback failure")))
    channel.close.assert_called_once()


def test_bind_failure_closes_socket():
    receiver, channel = fake_receiver([])
    channel.bind.side_effect = OSError("port unavailable")
    with pytest.raises(OSError):
        with receiver:
            pass
    channel.close.assert_called_once()


@pytest.mark.parametrize("duration", [0, -1, float("nan"), float("inf"), 3601])
def test_invalid_duration(duration):
    receiver, channel = fake_receiver([])
    with receiver, pytest.raises(ValueError):
        receiver.receive_for(duration)
    channel.close.assert_called_once()
