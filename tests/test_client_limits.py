import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from copier import executor, results, share
from copier.parser import parse
from copier.store import Store
from test_lot_size import fake, ST
from test_share import deal, INFO


class ClientLimits(unittest.TestCase):
    def test_preserve_minimum_per_target(self):
        m = fake(10000)
        with patch.object(executor, "mt5", m):
            ex = executor.Executor({}, lambda line: None)
            ex.open_signal(parse("GOLD BUY 1950 SL 1940 TP1 1955 TP2 1960 TP3 1970"),
                           dict(ST, lot_mode="risk", risk_percent=1))
        self.assertEqual([r["volume"] for r in m.sent], [.01, .01, .01])

    def test_limit_counts_pending_and_keeps_leg_size(self):
        m = fake(100000)
        m.orders_get = lambda: [SimpleNamespace(magic=ST["magic_number"])]
        with patch.object(executor, "mt5", m):
            ex = executor.Executor({}, lambda line: None)
            ex.open_signal(parse("GOLD BUY 1950 SL 1940 TP1 1955 TP2 1960 TP3 1970"),
                           dict(ST, lot_mode="risk", risk_percent=2.5, max_open_trades=2))
        self.assertEqual([(r["volume"], r["tp"]) for r in m.sent], [(.05, 1955)])

    def test_partial_then_final_close(self):
        history = [deal(11, 0, 100, 1.1, vol=.1), deal(11, 1, 110, 1.11, vol=.02, profit=2)]
        def counts():
            return [len(results.aggregate(history, {11:"-1"})),
                    len(share.channel_stats(history, {11:"-1"}, {}, {}, {}, 1000, INFO)),
                    len(share.copied_signals(history, {11:"-1:2"}))]
        self.assertEqual(counts(), [0, 0, 0])
        history.append(deal(11, 1, 130, 1.09, vol=.08, profit=-8))
        self.assertEqual(counts(), [1, 1, 1])
        self.assertEqual(results.aggregate(history, {11:"-1"})[0]["net"], -6)

    def test_stop_edits_keep_original_r(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(os.path.join(d, "trades.json"))
            s.put(-1, 2, {"sl":1.09, "tickets":[11]})
            s.update(-1, 2, sl=1.1)
            s.update(-1, 2, sl=1.105)
            data = Store(s.path).data
            self.assertEqual(share.sl_map(data), {11:1.09})
            self.assertEqual(share.sl_by_signal(data), {"-1:2":1.09})

    def test_paging_keeps_all_records(self):
        items = [{"signal_id":str(i)} for i in range(1201)]
        with patch.object(share, "read_share_state", return_value={}), patch.object(
                share, "send", return_value=True) as send:
            self.assertTrue(share.send_batches({}, [], items))
            pages = [c.kwargs["signals"] for c in send.call_args_list]
            self.assertEqual([len(p) for p in pages], [500,500,201])
            self.assertEqual(sum(pages, []), items)
