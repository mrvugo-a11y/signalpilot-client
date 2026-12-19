"""One simulated MT5 connection, no broker or Telegram traffic."""
import asyncio
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from copier import executor
from copier.engine import Engine
from copier.priority import PaperWorker, TerminalGate
from copier.store import Store
from copier.tracker import Tracker


def event(chat, mid, sl=1990):
    return SimpleNamespace(chat_id=chat, id=mid,
                           raw_text=f"XAUUSD BUY SL {sl} TP 2010",
                           message=SimpleNamespace(reply_to_msg_id=None))


class PriorityTests(unittest.TestCase):
    def test_waiting_trade_beats_background(self):
        gate = TerminalGate()
        order = []

        def trade():
            with gate:
                order.append("trade")

        with gate.background():
            background = threading.Thread(target=lambda: gate.read(order.append, "scan"))
            background.start()
            live = threading.Thread(target=trade)
            live.start()
            end = time.monotonic() + 2
            while not gate.waiting and time.monotonic() < end:
                time.sleep(.001)
            self.assertEqual(gate.waiting, 1)
        live.join(2)
        background.join(2)
        self.assertEqual(order, ["trade", "scan"])

    def test_single_terminal_burst(self):
        with tempfile.TemporaryDirectory() as d:
            logs = []
            e = Engine(logs.append, None)
            e.cfg = {"channels": {}, "default_settings": {}}
            e.tracker = Tracker(os.path.join(d, "tracked.json"))
            e.store = Store(os.path.join(d, "trades.json"))
            e.stop_event = threading.Event()
            e.tracked = {str(-i): "Tracked" for i in range(1, 501)}
            e.copy_ids = {"-901"}
            e.ex = Mock()
            e.ex.resolve_symbol.return_value = "XAUUSD"
            e.ex.open_signal.return_value = [123]
            e.ex.apply.return_value = []
            terminal = Mock()
            terminal.symbol_info_tick.return_value = SimpleNamespace(
                bid=2000, ask=2000.2, time=int(time.time()))
            terminal.copy_rates_from_pos.return_value = []
            terminal.symbol_info.return_value = SimpleNamespace(point=.01)
            e.paper = PaperWorker(e, 60)
            blocked, release = threading.Event(), threading.Event()
            add = e.tracker.add

            def delayed(*a, **kw):
                blocked.set()
                if not release.wait(5):
                    raise RuntimeError("Timed out waiting for live signal")
                return add(*a, **kw)

            e.tracker.add = delayed

            async def burst():
                e.loop = asyncio.get_running_loop()
                for i in range(1, 501):
                    await e._dispatch(event(-i, i))
                await e._dispatch_edit(event(-1, 1, 1991))
                self.assertTrue(blocked.wait(2))
                await e._dispatch(event(-901, 800))
                await e._dispatch_edit(event(-901, 800, 1992))
                await e._dispatch(event(-902, 900))
                self.assertEqual(e.ex.open_signal.call_count, 1)
                self.assertEqual(e.ex.apply.call_count, 1)
                self.assertGreaterEqual(e.paper.queue.qsize(), 499)

            with patch.object(executor, "mt5", terminal):
                e.paper.thread.start()
                try:
                    asyncio.run(burst())
                finally:
                    release.set()
                    e.paper.close()
                self.assertEqual(e.paper.dropped, 0)
                self.assertEqual(len(e.tracker.active()), 500, logs[-5:])
                self.assertEqual(Tracker(e.tracker.path).get(-1, 1)["sl"], 1991)
                self.assertEqual(e.ex.open_signal.call_count, 1)
                self.assertEqual(e.ex.apply.call_count, 1)
                terminal.order_send.assert_not_called()
                terminal.copy_rates_from_pos.reset_mock()
                e._track_update()
                self.assertEqual(terminal.copy_rates_from_pos.call_count, 1)

    def test_overflow_never_routes_to_live(self):
        e = Engine(Mock(), None)
        e.paper = PaperWorker(e, 60, capacity=1)
        e.paper.submit(event(-1, 1), False)
        e.paper.submit(event(-1, 2), False)
        self.assertEqual(e.paper.dropped, 1)
        self.assertEqual(e.paper.queue.qsize(), 1)
        e.log.assert_called_once()

    def test_unsent_results_survive_500_row_limit(self):
        with tempfile.TemporaryDirectory() as d:
            tracker = Tracker(os.path.join(d, "tracked.json"))
            now = time.time()
            for i in range(600):
                key = f"-1:{i}"
                tracker.data["signals"][key] = dict(
                    key=key, chat="-1", msg_id=i, created=now-i, exit_srv=now,
                    side="BUY", fill=2000, exit=2005, sl=1990, outcome="tp",
                    broker="XAUUSD", rev=1, uploaded_rev=0)
            batch = tracker.upload_rows()
            self.assertEqual(len(batch), 500)
            sent = {r["signal_id"] for r in batch}
            tracker.mark_uploaded(sent)
            second = tracker.upload_rows()
            self.assertEqual(len(sent | {r["signal_id"] for r in second}), 600)
