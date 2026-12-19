"""Telegram photo captions are delivered as raw text."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from copier.engine import Engine
from copier.parser import Signal, parse, parse_update, parse_bare_call

CAPTION = """😀🌹🌹🌹🌹🌹🌹😀

✍️GBPUSD My Opinion! BUY!

👍My dear friends,
My technical analysis for GBPUSD is below:
The market is trading on 1.2770 pivot level.
Bias - Bullish
—————————
⭐️Target - 1.2789
⭐️Recommended Stop Loss - 1.2757
—————————
💐#GBPUSD
↗️Time Frame: 1H (signal)
——————————
WISH YOU ALL LUCK🍀
@anabelsignalscontact"""


class AnabelTests(unittest.TestCase):
    def test_caption(self):
        self.assertEqual(parse(CAPTION), Signal("BUY", "GBPUSD", entry=1.2770,
                                               sl=1.2757, tps=[1.2789]))

    def test_sell_and_extra_numbers(self):
        sell = CAPTION.replace("BUY", "SELL").replace("Bullish", "Bearish")
        sell = sell.replace("1.2789", "1.2750").replace("1.2757", "1.2790")
        sell = sell.replace("My dear", "19 December 2026, My dear").replace(" - ", " — ")
        self.assertEqual(parse(sell), Signal("SELL", "GBPUSD", entry=1.277,
                                             sl=1.279, tps=[1.275]))

    def test_unsafe_posts_do_not_fall_through(self):
        for text in [CAPTION.replace("BUY", "DO NOT BUY"), CAPTION + "\nTarget reached", CAPTION + "\nCLOSE ALL",
                     CAPTION.replace("Bullish", "Bearish"), CAPTION + "\nSELL",
                     CAPTION.replace("#GBPUSD", "#EURUSD"), CAPTION.replace("1.2757", ""),
                     CAPTION.replace("1.2789", "1.2700"), CAPTION.replace("1.2770", ""),
                     CAPTION.replace("(signal)", "(analysis)"), CAPTION + "\nTarget - 1.2810"]:
            with self.subTest(text=text):
                self.assertIsNone(parse(text))
                self.assertIsNone(parse_update(text))
                self.assertIsNone(parse_bare_call(text))

    def test_delivery_to_copier_and_tracker(self):
        e = Engine(Mock(), None)
        e.cfg = {"channels": {}, "default_settings": {}}
        e.tracked = {"-2": "Paper"}
        e.ex = Mock()
        e.ex.open_signal.return_value = []
        e._track_open = Mock()
        for chat in (-1, -2):
            ev = SimpleNamespace(chat_id=chat, id=42, raw_text=CAPTION,
                                 message=SimpleNamespace(reply_to_msg_id=None))
            asyncio.run(e._on_new(ev))
        e.ex.open_signal.assert_called_once()
        e._track_open.assert_called_once()
        self.assertEqual(e.ex.open_signal.call_args.args[0], parse(CAPTION))
        self.assertEqual(e._track_open.call_args.args[2], parse(CAPTION))

    def test_caption_variants(self):
        for ref in ("on 1.2770 pivot level", "key level - 1.2770",
                    "pivot point 1.2770", "psychological level 1.2770"):
            for stop in ("Safe", "My", "Recommended"):
                for target in ("Goal", "Target"):
                    text = CAPTION.replace("My Opinion!", "Trading Opportunity!")
                    text = text.replace("on 1.2770 pivot level", ref).replace("Recommended", stop)
                    text = text.replace("Target", target).replace("@anabelsignalscontact", "")
                    with self.subTest(ref=ref, stop=stop, target=target):
                        self.assertEqual(parse(text), parse(CAPTION))
                        forecast = text.replace("(signal)", "(forecast)")
                        for parser in (parse, parse_bare_call, parse_update):
                            self.assertIsNone(parser(forecast))

    def test_channel_filter_on_messages_and_edits(self):
        e = Engine(Mock(), None)
        e.cfg = {"channels": {}, "default_settings": {}}
        e.tracked = {}
        e.store = Mock()
        e.store.get.return_value = None
        e._open = Mock()
        e._apply = Mock()
        ev = SimpleNamespace(chat_id=-1, id=42, raw_text=CAPTION,
                             chat=SimpleNamespace(username="AnabelSignals"),
                             message=SimpleNamespace(reply_to_msg_id=None))
        asyncio.run(e._on_new(ev))
        e._open.assert_called_once()
        e._open.reset_mock()
        for text in ("CLOSE ALL", "TP1 hit", "Join VIP! BUY GOLD SL 1900 TP 2200",
                     CAPTION.replace("(signal)", "(forecast)"), CAPTION + "\nGoal achieved!",
                     CAPTION + "\nJoin VIP", CAPTION.replace("(signal)", "")):
            ev.raw_text = text
            asyncio.run(e._on_new(ev))
            asyncio.run(e._on_edit(ev))
        e._open.assert_not_called()
        e._apply.assert_not_called()
        self.assertFalse(
            any("Could not handle" in str(c) for c in e.log.call_args_list))
        ev.chat.username = "OtherProvider"
        ev.raw_text = "BUY GOLD SL 1900 TP 2200"
        asyncio.run(e._on_new(ev))
        e._open.assert_called_once()
