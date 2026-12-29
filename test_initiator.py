import classic_settings  # noqa: F401  Must be first.
import unittest

from device import Device, Policy
from packet import AckPacket
from simulator import Simulator, ACK_ARRIVAL, PACKET_SEND


def sender(n=8):
    a = Device(0, limit=n)
    for _ in range(n):
        a.send()
    return a


class InitiatorTests(unittest.TestCase):
    def test_ack_numbers_match_ordered_data(self):
        for start in (0, 63):
            s = Simulator(20, start=start, outstanding_limit=4, reordering=False, capture=True)
            self.assertEqual(s.run(), "COMPLETED")
            data = [int(r[6]) for r in s.capture.rows if r[5] == "DATA"]
            acks = [int(r[6]) for r in s.capture.rows if r[5] == "ACK"]
            self.assertEqual(acks, data)
            self.assertEqual((s.a.window, len(s.a.outstanding)), (0, 0))

    def test_mask_before_first_data_does_not_retire_gap(self):
        a = sender(3)
        b = Device(0, Policy(mask_limit=1))
        for psn, expected in [(1, -1), (0, 1), (2, 2)]:
            b.receive(a.outstanding[psn])
            ack = b.pending_acks.pop()
            self.assertEqual(ack.ack_psn, expected)
            a.receive_ack(ack)
            self.assertEqual(a.last_ack_psn, expected)
            if psn == 1:
                self.assertEqual(list(a.outstanding), [0, 2])
        self.assertEqual((a.cumulative, a.selective, a.protocol_errors), (2, 1, 0))

    def test_inclusive(self):
        a = sender()
        a.receive_ack(AckPacket(5))
        self.assertEqual(list(a.outstanding), [6, 7])
        self.assertEqual(a.cumulative, 6)

    def test_reordered_and_duplicate(self):
        a = sender(30)
        for n, expected in [(20, 20), (10, 20), (20, 20), (29, 29)]:
            a.receive_ack(AckPacket(n))
            self.assertEqual((a.last_ack_psn, a.cumulative), (expected, expected + 1))

    def test_selective(self):
        a = sender(68)
        a.receive_ack(AckPacket(-1, 0, True, 1, 9))
        self.assertEqual((a.window, len(a.outstanding)), (68, 66))
        self.assertFalse({64, 67} & a.outstanding.keys())

    def test_combined(self):
        a = sender()
        ack = AckPacket(2, 0, True, 0, 0b10110111, True)
        a.receive_ack(ack)
        a.receive_ack(ack)
        self.assertEqual(list(a.outstanding), [3, 6])
        self.assertEqual((a.cumulative, a.selective, a.requests_received), (3, 3, 2))
        a.receive_ack(AckPacket(7))
        self.assertEqual((a.cumulative, a.selective), (5, 3))

    def test_old_ack_new_mask(self):
        a = sender(70)
        a.receive_ack(AckPacket(64))
        a.receive_ack(AckPacket(3, 0, True, 0, 15))
        a.receive_ack(AckPacket(2, 0, True, 1, 4))
        self.assertEqual(list(a.outstanding), [65, 67, 68, 69])
        self.assertEqual(a.last_ack_psn, 64)

    def test_invalid(self):
        s = Simulator(1, 0, low=0, high=0)
        s.schedule(0, ACK_ARRIVAL, "RX", AckPacket(1, 0, True, 0, 2))
        self.assertEqual(s.run(), "PROTOCOL_ERROR")
        self.assertEqual((s.a.protocol_errors, s.a.last_ack_psn), (2, -1))
        self.assertIn(0, s.a.outstanding)

    def test_limit_and_resume(self):
        for delay in (0, 1000):
            s = Simulator(4, 0, low=0, high=0, ack_low=delay, ack_high=delay,
                          outstanding_limit=1, record=True)
            self.assertEqual(s.run(), "COMPLETED")
            sends = [e[0] for e in s.history if e[2] == PACKET_SEND]
            self.assertEqual(sends, [i * max(s.packet_ps, delay*1000) for i in range(4)])
            self.assertEqual((s.a.max_outstanding, s.a.stalls), (1, 3))

    def test_small_limit_flush(self):
        s = Simulator(101, 0, outstanding_limit=8, policy=Policy(mask_limit=16, ack_every=50))
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual(s.a.max_outstanding, 8)
        self.assertEqual(s.a.cumulative + s.a.selective, 101)

    def test_pending_ack(self):
        s = Simulator(1, 0, low=0, high=0, ack_low=100, ack_high=100)
        s.run(batch=2)
        self.assertEqual((s.b.ack_psn, s.a.last_ack_psn, s.status), (0, -1, "RUNNING"))
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual(s.time_ps, 100000)

    def test_loss(self):
        for drop in (dict(data_drop=1), dict(ack_drop=1)):
            s = Simulator(100, 0, outstanding_limit=8, policy=Policy(retransmit=False), **drop)
            self.assertEqual(s.run(), "STALLED")
            self.assertEqual(len(s.a.outstanding), 8)
            self.assertFalse(s.queue)

    def test_termination(self):
        s = Simulator(50, 0, event_limit=3)
        self.assertEqual(s.run(), "EVENT_LIMIT_REACHED")
        self.assertEqual(s.events, 3)
        s = Simulator(50, 0)
        s.stop()
        self.assertEqual(s.run(), "STOPPED_BY_USER")

    def test_config(self):
        for args in (dict(high=-1), dict(ack_drop=2), dict(outstanding_limit=0),
                     dict(speed=0), dict(event_limit=0), dict(data_drop=-1)):
            with self.assertRaises(ValueError):
                Simulator(**args)
