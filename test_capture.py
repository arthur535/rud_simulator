import classic_settings  # noqa: F401  Must be first.
import unittest
from device import Policy
from simulator import Simulator, from_fields


class CaptureTests(unittest.TestCase):
    def test_default_roles(self):
        s = Simulator(100, capture=True)
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual((s.initiator.sent, s.target.sent), (100, 0))
        self.assertEqual({(r[1], r[5]) for r in s.capture.rows}, {("TX", "DATA"), ("RX", "ACK")})
        self.assertEqual(s.initiator.last_ack_psn, 99)

    def test_fifo(self):
        s = Simulator(200, 200, capture=True, reordering=False)
        s.run()
        for direction in ("TX", "RX"):
            order = [r[4] for r in s.capture.rows if r[1] == direction]
            self.assertEqual(order, sorted(order))
        self.assertEqual(s.a.out_of_order + s.b.out_of_order, 0)

    def test_default_network_delays(self):
        for reorder in (False, True):
            s = Simulator(capture=True, reordering=reorder)
            self.assertEqual((s.size, s.packet_ps), (256, 5120))
            self.assertEqual(s.run(), "COMPLETED")
            self.assertEqual(s.initiator.sent, 2048)
            for kind in ("DATA", "ACK"):
                delays = {r[3] - r[2] for r in s.capture.rows if r[5] == kind}
                if reorder:
                    self.assertGreater(len(delays), 1)
                    self.assertGreaterEqual(min(delays), 50_000)
                    self.assertLessEqual(max(delays), 5_050_000)
                else:
                    self.assertEqual(delays, {50_000})

    def test_fixed_custom_delays(self):
        s = Simulator(1, low=100, ack_low=200, reordering=False)
        s.run()
        self.assertEqual((s.data_time_ps, s.time_ps), (100_000, 300_000))

    def test_observer(self):
        a = Simulator(100, 0, record=True, policy=Policy(retransmit=False))
        b = Simulator(100, 0, record=True, capture=True, policy=Policy(retransmit=False))
        a.run()
        b.run()
        self.assertEqual(a.history, b.history)
        self.assertGreater(b.b.out_of_order, 0)
        self.assertEqual(len(b.capture.rows), b.a.sent + b.b.acks_generated)
        self.assertFalse(b.capture.pending)

    def test_pending_and_drops(self):
        s = Simulator(1, 0, capture=True, event_limit=1)
        s.run()
        self.assertIsNone(s.capture.rows[0][4])
        self.assertIsNotNone(s.capture.rows[0][3])
        for options in [dict(ack_drop=1), dict(data_drop=1)]:
            s = Simulator(1, 0, capture=True, policy=Policy(retransmit=False), **options)
            s.run()
            self.assertIsNone(s.capture.rows[-1][3])
            self.assertFalse(s.capture.pending)


class TrafficStatsTests(unittest.TestCase):
    def test_loss_baseline(self):
        fields = dict(classic_settings.KIWI, MESSAGE_COUNT=445, MESSAGE_SIZE_BYTES=4096,
                      RANDOM_SEED=11, DATA_DROP_RATE=.09, MASK_FEEDBACK_LIMIT=3,
                      MIN_DISTANCE=8, MAX_DISTANCE=384, FAR_COUNT_LIMIT=4)
        s = from_fields(fields)
        self.assertEqual(s.run(), "COMPLETED")
        stats = s.traffic_stats()
        self.assertEqual((stats["originals"], stats["data_drops"], stats["ideal"]), (445, 45, 490))
        self.assertEqual((stats["attempts"], stats["retries"], stats["extra"]), (510, 65, 20))

    def test_attempts_match_wire_trace(self):
        for opcode in ("raw", "read"):
            with self.subTest(opcode=opcode):
                s = Simulator(200, 50, data_drop=.08, ack_drop=.15, capture=True,
                              opcode=opcode, paths=2)
                self.assertEqual(s.run(), "COMPLETED")
                stats = s.traffic_stats()
                rows = s.capture.rows
                self.assertEqual(stats["originals"], 250)
                self.assertEqual(stats["attempts"], sum(r[5] == "DATA" for r in rows))
                self.assertEqual(stats["wire_sent"], len(rows))
                self.assertEqual(stats["wire_drops"], sum(r[3] is None for r in rows))
                self.assertGreater(stats["ack_drops"], 0)
                self.assertGreater(stats["data_drops"], 0)
                self.assertEqual(stats["requests_sent"], sum(r[9] for r in rows))
                self.assertEqual(stats["retries"], sum(r[16] for r in rows))
                self.assertEqual(stats["extra"], stats["attempts"] - stats["ideal"])
                for kind, field in (("DATA", "data_drops"), ("ACK", "ack_drops"), ("RESP", "response_drops")):
                    self.assertEqual(stats[field], sum(r[5] == kind and r[3] is None for r in rows))

    def test_unfinished_has_no_loss_baseline(self):
        s = Simulator(10, data_drop=1, policy=Policy(retransmit=False))
        self.assertEqual(s.run(), "STALLED")
        stats = s.traffic_stats()
        self.assertEqual((stats["data_drops"], stats["attempts"]), (10, 10))
        self.assertIsNone(stats["extra"])
        self.assertIsNone(stats["ideal"])

    def test_capture_embeds_parameters_and_requests_without_masks(self):
        import json
        from tempfile import TemporaryDirectory
        s = Simulator(message_count=25, size=256, message_size_bytes=1000,
                      paths=4, seed=123, capture=True, data_drop=.05,
                      policy=Policy(minimum=1, maximum=5, request_mask=False))
        self.assertEqual(s.run(), "COMPLETED")
        self.assertTrue(any(r[9] and r[7] is None for r in s.capture.rows))
        with TemporaryDirectory() as folder:
            html = s.capture.save(s, folder).read_text()
        params = json.loads(html.split("const parameters=")[1].split(";")[0])
        self.assertEqual(params["DATA_DROP_RATE"], .05)
        self.assertEqual(params["MESSAGE_COUNT"], 25)
        self.assertEqual(params["TX_ORIGINAL_DATA"], 100)
        self.assertEqual(params["TX_DATA_PATH_NS"], s.path_delays["TX"])
        self.assertEqual(params["RX_ACK_PATH_NS"], s.ack_paths["RX"].path_delays)
        self.assertEqual(params["MAX_DISTANCE"], 5)
        self.assertNotIn("MAX_RD_ATOMIC", params)
        self.assertEqual(json.loads(html.split("const stats=")[1].split(";")[0]), s.traffic_stats())
