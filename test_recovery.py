import classic_settings  # noqa: F401  Must be first.
import unittest

from device import Device, Policy
from packet import AckPacket, DataPacket, unwrap, wire
from simulator import Simulator


class WrapTests(unittest.TestCase):
    def test_wire_round_trip(self):
        for psn in (-1, 0, 0xFFFFFF, 0x1000000, 0x1000005):
            self.assertEqual(unwrap(wire(psn), psn - 3), psn)

    def test_run_across_wrap(self):
        s = Simulator(3000, 0, start=0xFFFF00, data_drop=0.01)
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual(s.b.ack_psn, 0xFFFF00 + 2999)
        self.assertEqual(s.a.protocol_errors, 0)


class RetransmissionTests(unittest.TestCase):
    def test_skips_selectively_acked(self):
        a = Device(0)
        for _ in range(6):
            a.send()
        a.receive_ack(AckPacket(0, 0, True, 0, 0b10100, True))
        self.assertEqual([a.send(), a.send(), a.send()], [DataPacket(1, 1), DataPacket(3, 1), DataPacket(5, 1)])
        self.assertEqual((a.retransmitted, a.sent, a.send()), (3, 6, DataPacket(6, 1)))

    def test_loss_recovers(self):
        for drop in (dict(data_drop=0.05), dict(ack_drop=0.3), dict(data_drop=0.02, ack_drop=0.02)):
            with self.subTest(drop=drop):
                s = Simulator(2000, 0, **drop)
                self.assertEqual(s.run(), "COMPLETED")
                self.assertEqual(s.b.ack_psn, 1999)
                self.assertGreater(s.a.retransmitted, 0)

    def test_lost_tail_needs_timer(self):
        s = Simulator(1, 0, low=0, high=0, data_drop=1, policy=Policy(retry_limit=3))
        self.assertEqual(s.run(), "QP_ERROR")
        self.assertEqual((s.a.timeouts, s.a.retransmitted), (3, 3))
        s = Simulator(1, 0, low=0, high=0, data_drop=1, policy=Policy(retry_timeout_ns=0))
        self.assertEqual(s.run(), "STALLED")

    def test_timer_does_not_stretch_a_clean_run(self):
        s = Simulator(10, 0, reordering=False)
        s.run()
        self.assertEqual((s.status, s.a.timeouts), ("COMPLETED", 0))
        self.assertLess(s.time_ps, 1_000_000)


class WindowTests(unittest.TestCase):
    def test_sender_stops_at_window(self):
        s = Simulator(400, 0, low=0, high=0, delays={0: 50000}, outstanding_limit=16,
                      policy=Policy(psn_window=64, retransmit=False, mask_limit=1))
        s.run()
        self.assertEqual(s.a.max_window, 64)

    def test_receiver_rejects_psn_beyond_window(self):
        d = Device(0, Policy(psn_window=64))
        d.receive(DataPacket(63))
        self.assertIsNone(d.error)
        d.receive(DataPacket(64))
        self.assertIsNotNone(d.error)
