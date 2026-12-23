import asyncio

import pytest

from lmarker import ble
from lmarker.ble import PRINT_OVER, RIBBON_OVER, Printer, PrinterError
from types import SimpleNamespace

from lmarker import cli
from lmarker.cli import _run_job, _send_protected, _show, _wait_over


def test_job_end_messages_are_events_not_status_replies():
    async def run():
        pr = Printer("00:00:00:00:00:00")
        assert await pr.wait_job_end(0.01) is None
        pr._on_notify(None, bytearray(PRINT_OVER))
        assert await pr.wait_job_end(0.01) == "over"
        assert pr.replies.empty()  # status() must not take it as its reply
        pr.clear_print_over()
        assert await pr.wait_job_end(0.01) is None
        pr._on_notify(None, bytearray(RIBBON_OVER))
        assert await pr.wait_job_end(0.01) == "ribbon"
        assert pr.replies.empty()
        pr.clear_print_over()
        pr._on_notify(None, bytearray(b"\x00"))
        assert pr.replies.get_nowait() == b"\x00"

    asyncio.run(run())


def _fake_scan(rows):
    async def scan(timeout=8.0, name=None):
        return [(a, n, -50, True) for a, n in rows]

    return scan


def test_resolve_by_name(monkeypatch):
    monkeypatch.setattr(ble, "scan", _fake_scan([("AA:AA:AA:AA:AA:01", "LK-300B"), ("AA:AA:AA:AA:AA:02", "Phone")]))
    assert asyncio.run(ble.resolve("lk-300b")) == "AA:AA:AA:AA:AA:01"  # case does not matter
    assert asyncio.run(ble.resolve("300b")) == "AA:AA:AA:AA:AA:01"  # part of the name
    assert asyncio.run(ble.resolve("E3:43:58:3F:E5:A7")) == "E3:43:58:3F:E5:A7"  # address: no scan


def test_resolve_errors(monkeypatch):
    monkeypatch.setattr(ble, "scan", _fake_scan([("A1:00:00:00:00:01", "LK-300B"), ("A1:00:00:00:00:02", "LK-300B")]))
    with pytest.raises(PrinterError, match="2 devices match"):
        asyncio.run(ble.resolve("LK-300B"))
    with pytest.raises(PrinterError, match="no device named"):
        asyncio.run(ble.resolve("other"))


def test_full_name_wins_over_part(monkeypatch):
    monkeypatch.setattr(ble, "scan", _fake_scan([("A1:00:00:00:00:01", "LK"), ("A1:00:00:00:00:02", "LK-300B")]))
    assert asyncio.run(ble.resolve("LK")) == "A1:00:00:00:00:01"


def test_ctrl_c_does_not_cut_the_send():
    sent = []

    class Slow:
        async def send(self, data, progress=None):
            for i in range(5):
                await asyncio.sleep(0.01)
                sent.append(i)

    async def run():
        task = asyncio.ensure_future(_send_protected(Slow(), b"x"))
        await asyncio.sleep(0.015)
        task.cancel()  # what the first Ctrl-C does
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sent == [0, 1, 2, 3, 4]  # the send ended anyway

    asyncio.run(run())


class _Ribbon:
    async def wait_job_end(self, timeout):
        return "ribbon"

    async def wait_print_over(self, timeout):
        return False


def test_ribbon_over_is_a_warning_by_default():
    assert asyncio.run(_wait_over(_Ribbon(), 5, "job 1"))[0] == "ribbon"
    with pytest.raises(PrinterError, match="RibbonOver"):
        asyncio.run(_wait_over(_Ribbon(), 5, "job 1", stop_on_ribbon=True))


def test_show_messages():
    assert _show(b"Print Over") == "Print Over"
    assert _show(b"\x00") == "00"
    assert _show(b"") == ""
    assert _show(b"\xff\x01") == "ff 01"


def test_ribbon_grace_sees_print_over(capsys):
    class Both(_Ribbon):
        async def wait_print_over(self, timeout):
            return True

    asyncio.run(_wait_over(Both(), 5, "job 1", grace=2))
    assert "'Print Over' followed" in capsys.readouterr().out
    asyncio.run(_wait_over(_Ribbon(), 5, "job 1", grace=2))
    assert "no 'Print Over'" in capsys.readouterr().out


class _Fake:
    """A printer that answers each job with the next message of a list."""

    def __init__(self, ends):
        self.ends = list(ends)
        self.sent = 0

    def clear_print_over(self):
        pass

    async def send(self, data, progress=None):
        self.sent += 1

    async def wait_job_end(self, timeout):
        return self.ends.pop(0)

    async def wait_print_over(self, timeout):
        return False


def _args(**kw):
    base = dict(retry=3, fail_time=6.5, idle_timeout=5.0, stop_on_ribbon_over=False,
                ribbon_grace=0.0, no_wait=False)
    base.update(kw)
    return SimpleNamespace(**base)


def test_a_rejected_job_is_sent_again(monkeypatch):
    monkeypatch.setattr(cli, "RETRY_DELAY", 0)
    fake = _Fake(["ribbon", "ribbon", "over"])  # the fake answers at once: faster than 6.5 s
    asyncio.run(_run_job(fake, b"x", 1, 1, _args()))
    assert fake.sent == 3


def test_a_slow_ribbon_over_is_a_good_job(monkeypatch):
    monkeypatch.setattr(cli, "RETRY_DELAY", 0)
    fake = _Fake(["ribbon"])
    asyncio.run(_run_job(fake, b"x", 1, 1, _args(fail_time=0)))  # any time counts as slow
    assert fake.sent == 1


def test_retries_end(monkeypatch):
    monkeypatch.setattr(cli, "RETRY_DELAY", 0)
    fake = _Fake(["ribbon"] * 5)
    with pytest.raises(PrinterError, match="rejected 3 times"):
        asyncio.run(_run_job(fake, b"x", 1, 1, _args(retry=2)))
    assert fake.sent == 3
