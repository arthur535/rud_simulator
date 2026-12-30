import classic_settings  # noqa: F401  Must be first.
import unittest
from dataclasses import FrozenInstanceError

from device import Device, Policy
from packet import AckPacket, DataPacket
from simulator import ACK_ARRIVAL, PACKET_ARRIVAL, PACKET_SEND, Simulator


def request(generation, boundary=-1, mask=0):
    return AckPacket(boundary, generation, mask_valid=True, mask=mask, retr_req=True)


class TargetGenerationTests(unittest.TestCase):
    def test_exact_edges_and_old(self):
        d = Device(8)
        self.assertEqual((d.min_boundary, d.max_boundary), (18, 53))
        for psn, expected in [(53, 1), (7, 1), (52, 1), (19, 1), (18, 0), (54, 1), (8, 0)]:
            d.receive(DataPacket(psn, 6))
            self.assertEqual(d.far_count, expected, psn)
        self.assertEqual((d.old, d.near, d.intermediate, d.far), (1, 2, 2, 2))
        self.assertEqual(d.last_acked_psn, 8)

    def test_boundaries_move_after_gap(self):
        d = Device(8)
        for psn in range(9, 20):
            d.receive(DataPacket(psn, 0))
        self.assertEqual(d.last_acked_psn, 7)
        d.receive(DataPacket(8, 1))
        self.assertEqual((d.last_acked_psn, d.min_boundary, d.max_boundary), (19, 30, 65))
        for psn, expected in [(65, 1), (64, 1), (31, 1), (30, 0)]:
            d.receive(DataPacket(psn, 2))
            self.assertEqual(d.far_count, expected)
        self.assertEqual(d.mask_chunks[0].bitmap & (0xfff << 8), 0xfff << 8)

    def test_threshold_trigger_id(self):
        for final_id in (6, 7):
            d = Device(8)
            for psn, expected in [(53, 1), (60, 2), (30, 2), (70, 3), (18, 0),
                                  (54, 1), (80, 2), (52, 2), (90, 3)]:
                d.receive(DataPacket(psn, 6))
                self.assertEqual(d.far_count, expected)
            d.receive(DataPacket(95, final_id))
            self.assertEqual(d.request_triggers, [(95, final_id)])
            self.assertEqual(d.pending_acks, [request(final_id, 7, d.mask_chunks[0].bitmap)])
            self.assertEqual((d.far_count, d.max_far_count), (0, 4))
            self.assertEqual(d.current_retr_id, 0)

    def test_both_feedback_packets_inherit_trigger(self):
        d = Device(0, Policy(far_limit=2, mask_limit=2))
        d.receive(DataPacket(64, 8))
        d.receive(DataPacket(65, 4))
        self.assertEqual(d.pending_acks, [AckPacket(-1, 4, True, 1, 3), request(4)])

    def test_flush_uses_id_of_unadvertised_progress(self):
        s = Simulator(0, 0, policy=Policy(ack_every=10))
        s.target.receive(DataPacket(0, 9))
        s.target.receive(DataPacket(4, 10))
        s.drain()
        self.assertEqual(s.queue[0][4], AckPacket(0, 9))


class InitiatorGenerationTests(unittest.TestCase):
    def test_five_identical(self):
        d = Device(0)
        d.current_retr_id = 6
        for _ in range(5):
            d.receive_ack(request(6))
        self.assertEqual((d.requests_received, d.valid_retr_requests, d.duplicate_retr_requests),
                         (5, 1, 4))
        self.assertEqual((d.current_retr_id, d.last_processed_retr_id), (7, 6))
        self.assertEqual(d.accepted_requests, [request(6)])
        self.assertEqual(d.generation_transitions, 1)

    def test_old_and_future_requests(self):
        d = Device(0)
        d.current_retr_id = 6
        results = [d.receive_ack(request(i)) for i in (9, 6, 6, 7, 6, 7, 8)]
        self.assertEqual(results, ["future", "accepted", "duplicate", "accepted",
                                   "stale", "duplicate", "accepted"])
        self.assertEqual((d.current_retr_id, d.generation_transitions), (9, 3))
        self.assertEqual((d.duplicate_retr_requests, d.stale_retr_requests,
                          d.future_retr_requests, d.ignored_retr_requests), (2, 1, 1, 4))

    def test_ignored_request_still_retires_data(self):
        d = Device(0, Policy(retransmit=False))
        for _ in range(8):
            d.send()
        d.receive_ack(request(0, 0, 1 << 4))
        d.receive_ack(request(0, 2, 1 << 6))
        d.receive_ack(request(1, 1, 1 << 5))
        d.receive_ack(request(0, 1, 1 << 7))
        self.assertEqual(list(d.outstanding), [3])
        self.assertEqual((d.last_acked_psn, d.cumulative, d.selective), (2, 3, 4))
        self.assertEqual(d.outstanding[3].retr_id, 0)
        self.assertEqual(d.send(), DataPacket(8, 2))

    def test_ignore_policy(self):
        d = Device(0, Policy(process_ack_on_ignored_request=False))
        d.send()
        d.receive_ack(request(0))
        d.receive_ack(request(0, 0, 1))
        self.assertIn(0, d.outstanding)
        self.assertEqual(d.last_acked_psn, -1)
        d.receive_ack(AckPacket(0, 0))
        self.assertFalse(d.outstanding)

    def test_reordered_ack_events(self):
        s = Simulator(0, 0)
        for due, generation in [(40, 0), (10, 0), (20, 1), (20, 1), (30, 2)]:
            s.schedule(due, ACK_ARRIVAL, "RX", request(generation))
        s.run()
        a = s.initiator
        self.assertEqual([ack.retr_id for ack in a.accepted_requests], [0, 1, 2])
        self.assertEqual((a.stale_retr_requests, a.duplicate_retr_requests), (1, 1))

    def test_real_network_generation_change(self):
        s = Simulator(70, paths=70, low=0, high=0, delays={0: 9000}, ack_low=0, ack_high=0,
                      capture=True, record=True,
                      policy=Policy(retransmit=False))
        s.step()
        original = s.initiator.outstanding[0]
        with self.assertRaises(FrozenInstanceError):
            original.retr_id = 3
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual(s.target.request_triggers[0], (48, 0))
        self.assertEqual(s.initiator.sent, 70)
        self.assertEqual(s.initiator.last_acked_psn, s.target.last_acked_psn)
        self.assertEqual(s.target.last_acked_psn, 69)
        self.assertEqual(original.retr_id, 0)
        self.assertEqual(next(e[8] for e in s.history if e[2:4] == (PACKET_SEND, 49)), 1)
        self.assertEqual(next(e[8] for e in s.history if e[2:4] == (PACKET_ARRIVAL, 0)), 0)
        # Delayed PSN 0 completes chunk 0 and advances the boundary over all 70.
        self.assertEqual(s.initiator.last_ack, AckPacket(69, 0, True, 0, (1 << 64) - 1))
        self.assertGreater(s.initiator.current_retr_id, 1)
        first = next(r for r in s.capture.rows if r[9])
        self.assertEqual(first[10:13], ["0", "48", "accepted"])

    def test_ack_latency_separates_boundaries(self):
        s = Simulator(1, low=0, high=0, ack_low=100, ack_high=100)
        s.run(batch=2)
        self.assertEqual((s.target.last_acked_psn, s.initiator.last_acked_psn), (0, -1))
        s.run()
        self.assertEqual(s.initiator.last_acked_psn, 0)
