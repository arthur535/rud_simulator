import classic_settings  # noqa: F401  Must be first.
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from browser_ui import Experiment
from main import summary
from simulator import Simulator


class BrowserTests(unittest.TestCase):
    def setUp(self):
        args = Namespace(count=20, rx_count=0, outstanding_limit=4, reordering=True, capture=False)
        self.app = Experiment(args, summary)

    def test_matches_headless(self):
        self.app.start(self.app.defaults)
        self.app.advance()
        expected = Simulator(count=20, rx_count=0, outstanding_limit=4)
        expected.run()
        self.assertEqual(self.app.state()["status"], "COMPLETED")
        self.assertEqual(self.app.sim.time_ps, expected.time_ps)
        self.assertEqual(self.app.sim.events, expected.events)
        self.assertEqual(self.app.state()["outstanding"], 0)

    def test_message_settings_and_one_path(self):
        self.app.start(dict(self.app.defaults, MESSAGE_COUNT="3", MESSAGE_SIZE_BYTES="5000",
                            PACKET_SIZE_BYTES="4096", PATHS="1", REORDERING=True))
        self.app.advance()
        state = self.app.state()
        self.assertEqual(state["status"], "COMPLETED")
        self.assertEqual((state["sent"], state["total"], state["received"]), (6, 6, 6))
        self.assertEqual(self.app.sim.b.unique_bytes, 15000)
        self.assertEqual(self.app.sim.b.out_of_order, 0)

    def test_stop_reset_and_restart(self):
        self.app.start(dict(self.app.defaults, MESSAGE_COUNT="100000"))
        self.app.advance()
        self.assertTrue(self.app.running)
        with self.assertRaises(ValueError):
            self.app.start(self.app.defaults)
        self.app.advance(stop=True)
        self.assertEqual(self.app.state()["status"], "STOPPED_BY_USER")
        self.app.reset()
        self.assertEqual(self.app.state()["status"], "READY")
        self.app.start(dict(self.app.defaults, EVENT_LIMIT="10"))
        self.app.advance()
        self.assertEqual(self.app.state()["status"], "EVENT_LIMIT_REACHED")

    def test_capture(self):
        with TemporaryDirectory() as folder, patch("capture.CAPTURE_DIR", Path(folder)):
            self.app.start(dict(self.app.defaults, CAPTURE_PACKETS=True, REORDERING=False))
            self.app.advance()
            path = Path(folder) / self.app.state()["capture"]
            self.assertIn("40 packets", path.read_text())
            self.assertEqual(self.app.sim.b.out_of_order, 0)

    def test_repeat_seed_reproduces_packet_trace(self):
        def run(seed, model):
            self.app.start(dict(self.app.defaults, MESSAGE_COUNT="256", PATHS="4",
                                RANDOM_SEED=str(seed), DATA_DROP_RATE="0.1", ACK_DROP_RATE="0.1",
                                DELAY_MODEL=model, CAPTURE_PACKETS=True))
            while self.app.running:
                self.app.advance()
            state = self.app.state()
            self.assertEqual(state["status"], "COMPLETED")
            self.assertGreater(state["data_drops"], 0)
            self.assertGreater(state["ack_drops"], 0)
            self.assertIn(f"Seed {seed}", state["summary"])
            return (Path(folder) / state["capture"]).read_bytes()

        with TemporaryDirectory() as folder, patch("capture.CAPTURE_DIR", Path(folder)):
            for model in ("paths", "tb"):
                with self.subTest(model=model):
                    first = run(42, model)
                    delays = self.app.sim.path_delays
                    run(43, model)
                    self.assertNotEqual(delays, self.app.sim.path_delays)
                    self.assertEqual(first, run(42, model))

    def test_invalid_settings(self):
        for change in [dict(OUTSTANDING_LIMIT="0"), dict(DATA_DROP_RATE="2"),
                       dict(MIN_DISTANCE="50"), dict(REORDERING="False")]:
            with self.assertRaises(ValueError):
                self.app.start(dict(self.app.defaults, **change))
        self.assertEqual(self.app.state()["status"], "READY")
