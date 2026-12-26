import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import check_price as m


class Monitor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.last = root / "last"
        self.state = root / "queue"
        self.last.write_text("old")
        self.state.write_text("[]")
        self.post = Mock()
        self.fetch = Mock(return_value=("old",[]))
        self.enterContext(patch.multiple(m, STATE=self.state, STATE_FILE=self.last,
                          CHECKS_PER_RUN=1, post_event=self.post, fetch_latest_block=self.fetch))
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def test_unchanged(self):
        m.monitor_loop()
        self.post.assert_not_called()

    def test_no_publication(self):
        os.environ["LIFEOS_MARKET_CHECKS"] = "true"
        self.fetch.return_value = (None,[])
        m.monitor_loop()
        self.post.assert_called_once_with({"event_type":"market_check","closed_dates":[],"source_available":True})

    def test_outage(self):
        os.environ["LIFEOS_MARKET_CHECKS"] = "true"
        self.fetch.side_effect = m.requests.RequestException()
        with self.assertRaises(RuntimeError):
            m.monitor_loop()
        self.post.assert_called_once_with({"event_type":"market_check","closed_dates":[],"source_available":False})

    def test_retry(self):
        self.fetch.return_value = ("new",[])
        self.post.side_effect = ValueError()
        with self.assertRaises(ValueError):
            m.monitor_loop()
        self.assertEqual(json.loads(self.state.read_text())[0]["pending"], ["lifeos"])
        self.post.reset_mock(side_effect=True)
        m.monitor_loop()
        m.monitor_loop()
        self.post.assert_called_once_with({"raw_block":"new"})

    def test_legacy_queue(self):
        self.state.write_text(json.dumps([{"pending":["email","telegram"]},
            {"block":"old","baseline":True,"pending":["email","lifeos"]}]))
        m.monitor_loop()
        self.post.assert_called_once_with({"raw_block":"old","event_type":"baseline_import"})
        self.assertEqual(json.loads(self.state.read_text()), [])

    def test_notices(self):
        today = m.datetime(2026,12,26).date()
        rates = "Date:26.12.2026\n1X-286.00\n4 -276.00\n5 -271.00\nLot-257.00\nS-I -172.00\nS-II -162.00"
        for notice in ("Market closed", "ಮಾರುಕಟ್ಟೆ ರಜೆ"):
            self.assertEqual(m.read_article("Date:27.12.2026\n"+notice+"\n"+rates,today),(rates,["2026-12-27"]))
        with self.assertRaises(m.requests.RequestException):
            m.read_article("Date:26.12.2026\nGovernment Holiday",today)

    def test_preview(self):
        os.environ["LIFEOS_PREVIEW"]="true"
        m.monitor_loop()
        self.post.assert_called_once_with({"event_type":"market_preview","source_available":True,"closed_dates":[]})
        self.assertEqual(self.state.read_text(),"[]")
