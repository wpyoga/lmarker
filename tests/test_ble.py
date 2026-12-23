import asyncio

from lmarker.ble import PRINT_OVER, Printer


def test_print_over_is_an_event_not_a_status_reply():
    async def run():
        pr = Printer("00:00:00:00:00:00")
        assert await pr.wait_print_over(0.01) is False
        pr._on_notify(None, bytearray(PRINT_OVER))
        assert await pr.wait_print_over(0.01) is True
        assert pr.replies.empty()  # status() must not take it as its reply
        pr.clear_print_over()
        assert await pr.wait_print_over(0.01) is False
        pr._on_notify(None, bytearray(b"\x00"))
        assert pr.replies.get_nowait() == b"\x00"
        assert [d for _, d in pr.reply_log] == [PRINT_OVER, b"\x00"]

    asyncio.run(run())
