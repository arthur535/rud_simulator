import classic_settings  # noqa: F401  Must be first.
import unittest
from dataclasses import FrozenInstanceError

from device import Device, Policy
from packet import AckPacket, Packet
from simulator import ACK_ARRIVAL, Simulator


def feed(device, *psns):
    for psn in psns:
        device.receive(Packet(psn))


class FeedbackTests(unittest.TestCase):
    def test_chunk_example(self):
        d = Device(0, Policy(mask_limit=4, ack_every=4))
        feed(d, 15, 7, 76, 22, 88, 34)
        a, b = d.mask_chunks.values()
        self.assertEqual((a.feedback_count, b.feedback_count), (0, 2))
        self.assertEqual((a.triggers, b.triggers), (1, 0))
        self.assertEqual(b.bitmap, (1 << 12) | (1 << 24))
        mask = sum(1 << i for i in (7, 15, 22, 34))
        self.assertEqual(d.pending_acks, [AckPacket(-1, 0, True, 0, mask)])
        feed(d, 1)
        self.assertEqual(a.bitmap, mask | 2)
        self.assertEqual(d.pending_acks[0].mask, mask)
        with self.assertRaises(FrozenInstanceError):
            d.pending_acks[0].mask = 0

    def test_boundary_gap_and_duplicates(self):
        d = Device(63, Policy(mask_limit=2, ack_every=2))
        feed(d, 64, 64, 63, 63)
        self.assertEqual(d.pending_acks, [AckPacket(62, 0, True, 1, 1), AckPacket(64),
                                         AckPacket(64, 0, True, 0, 1 << 63)])
        self.assertEqual((d.duplicates, d.ack_psn), (2, 64))

    def test_far_example(self):
        d = Device(100, Policy(minimum=8, maximum=33, mask_limit=4))
        for psn, expected in zip([140,145,120,150,105,160,170,115,180,190],
                                 [1,2,2,3,0,1,2,2,3,0]):
            feed(d, psn)
            self.assertEqual(d.far_count, expected)
        self.assertEqual((d.near, d.intermediate, d.far, d.far_resets), (1,2,7,2))
        self.assertEqual(d.max_far_count, 4)
        self.assertEqual(d.pending_acks[-1], AckPacket(99, 0, True, 1, d.mask_chunks[1].bitmap, True))

    def test_distance_edges(self):
        d = Device(1, Policy(minimum=8, maximum=33))
        feed(d, 34, 33, 10, 0)
        self.assertEqual((d.far_count, d.intermediate, d.old), (1, 2, 1))
        feed(d, 9)
        self.assertEqual(d.far_count, 0)
        feed(d, 35, 1)
        self.assertEqual((d.ack_psn, d.far_count), (1, 0))

    def test_merged(self):
        d = Device(0, Policy(mask_limit=4, ack_every=4))
        feed(d, 45, 46, 47, 48)
        self.assertEqual(d.pending_acks, [AckPacket(-1, 0, True, 0, 15 << 45, True)])
        self.assertEqual((d.mask_chunks[0].triggers, d.requests, d.mask_acks), (1, 1, 1))

    def test_two_chunks(self):
        d = Device(0, Policy(mask_limit=4, ack_every=4))
        feed(d, 2, 64, 65, 66, 67)
        self.assertEqual(d.pending_acks, [AckPacket(-1, 0, True, 1, 15), AckPacket(-1, 0, True, 0, 4, True)])
        self.assertEqual(d.mask_chunks[0].feedback_count, 1)

    def test_unseen_ack_chunk(self):
        d = Device(0, Policy(far_limit=1))
        feed(d, 200)
        self.assertEqual(d.pending_acks, [AckPacket(-1, 0, True, 0, 0, True)])
        self.assertEqual(d.mask_chunks[3].feedback_count, 1)

    def test_regular(self):
        s = Simulator(0, 0)
        s.b.generate_ack()
        s.send_acks("TX")
        self.assertEqual(s.a.acks_received, 0)
        s.run()
        self.assertEqual(s.a.last_ack, AckPacket(-1))
        self.assertEqual(s.b.regular_acks, 1)

    def test_reverse_delivery(self):
        s = Simulator(4, 8, low=0, high=0, policy=Policy(mask_limit=4, ack_every=4), ack_low=5000, ack_high=5000)
        while s.queue[0][0] < 5_000_000:
            s.step()
        self.assertEqual((s.a.acks_received, s.b.acks_received), (0, 0))
        s.run()
        self.assertEqual((s.a.acks_received, s.b.acks_received), (1, 2))
        self.assertEqual(s.a.last_ack, AckPacket(3, 0, True, 0, 15))
        self.assertEqual(s.b.last_ack, AckPacket(7, 0, True, 0, 255))
        self.assertEqual(s.time_ps, s.data_time_ps + 5_000_000)

    def test_loss(self):
        s = Simulator(8, 0, low=0, high=0, policy=Policy(mask_limit=4, ack_every=4, retransmit=False), ack_drop=1)
        s.run()
        self.assertEqual((s.b.acks_dropped, s.a.acks_received, s.b.received), (2, 0, 8))

    def test_reordered_acks(self):
        s = Simulator(100, 0, low=0, high=0, policy=Policy(mask_limit=4, ack_every=4), record=True, end=None)
        s.run()
        psns = [e[3].ack_psn for e in s.history if e[2] == ACK_ARRIVAL]
        self.assertNotEqual(psns, sorted(psns))
        self.assertEqual(sorted(psns), list(range(3, 100, 4)))

    def test_request_without_retransmission(self):
        s = Simulator(40, 0, low=0, high=0, policy=Policy(maximum=33, retransmit=False),
                      delays={0: 5000})
        s.run()
        self.assertEqual((s.b.requests, s.a.requests_received), (1, 1))
        self.assertEqual((s.a.sent, s.b.ack_psn), (40, 39))
