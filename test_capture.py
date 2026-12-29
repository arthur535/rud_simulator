import classic_settings  # noqa: F401  Must be first.
import unittest
from device import Policy
from simulator import Simulator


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
