import classic_settings  # noqa: F401  Must be first.
import unittest

import config
from device import Device, Policy
from messages import NEEDS_RESPONSE, OPCODES, Workload
from multipath import PathSelector
from packet import AckPacket, DataPacket
from simulator import Simulator, from_fields, POLICY_FIELDS, SIM_FIELDS

LOSSY = dict(data_drop=0.02, ack_drop=0.02)


def run(count=600, **options):
    sim = Simulator(count, 0, **options)
    sim.run()
    return sim


class AckTriggerTests(unittest.TestCase):
    def test_ack_request_forces_an_ack(self):
        policy = Policy(ack_every=100)
        d = Device(0, policy)
        d.receive(DataPacket(0))
        self.assertFalse(d.pending_acks)
        d.receive(DataPacket(1, ack_req=True, path=3))
        d.receive(DataPacket(2, path=3))
        self.assertEqual([(a.ack_psn, a.path) for a in d.pending_acks], [(1, 3)])

    def test_coalescing_completes_without_idle_flush(self):
        options = dict(policy=Policy(ack_every=128, idle_flush=False), outstanding_limit=32)
        sim = run(opcode="send", **options)
        self.assertEqual((sim.status, sim.a.timeouts), ("COMPLETED", 0))
        # A raw stream has no message completion: a reordered tail waits for the timer.
        sim = run(**options)
        self.assertEqual(sim.status, "COMPLETED")
        self.assertGreater(sim.a.timeouts, 0)


class MessageTests(unittest.TestCase):
    def test_workload_layout(self):
        w = Workload(10, 4, "send")
        self.assertEqual([(m.first, m.packets, m.rsn) for m in w.messages], [(0, 4, 0), (4, 4, 1), (8, 2, 2)])
        self.assertEqual([m.rsn for m in Workload(8, 4, "write").messages], [None, None])
        self.assertEqual(Workload(3, 4, "atomic_fadd").messages[-1].last, 2)

    def test_every_opcode_completes_under_loss(self):
        for opcode in (*OPCODES, "mix"):
            with self.subTest(opcode=opcode):
                sim = run(opcode=opcode, seed=7, **LOSSY)
                messages = sim.a.workload.messages
                self.assertEqual(sim.status, "COMPLETED")
                self.assertEqual(sim.a.send_cqes, [(m.number, "success") for m in messages])
                self.assertEqual([r for r, _ in sim.b.recv_cqes],
                                 [m.rsn for m in messages if m.rsn is not None])
                self.assertEqual(sim.a.response_count,
                                 sum(m.packets for m in messages if m.op in NEEDS_RESPONSE))
                self.assertFalse(sim.a.awaiting or sim.b.arrived)

    def test_atomics_execute_exactly_once(self):
        sim = run(opcode="atomic_fadd", data_drop=0.05, ack_drop=0.05)
        self.assertEqual(sim.status, "COMPLETED")
        self.assertEqual((sim.b.memory, sim.b.atomics_executed), (600, 600))
        self.assertGreater(sim.a.retransmitted, 0)

    def test_mask_does_not_retire_a_read(self):
        a = Device(0)
        a.workload = Workload(3, 1, "read")
        for _ in range(3):
            a.send()
        a.receive_ack(AckPacket(2, 0, True, 0, 0b111))
        self.assertEqual((list(a.outstanding), a.last_ack_psn, a.send_cqes), ([0, 1, 2], -1, []))

    def test_receiver_not_ready_recovers(self):
        policy = Policy(rq_depth=4, rq_repost_ns=2000, retry_limit=8)
        sim = run(64, opcode="send", policy=policy)
        self.assertEqual((sim.status, len(sim.b.recv_cqes)), ("COMPLETED", 16))
        self.assertGreater(sim.b.rnr_drops, 0)


class ErrorTests(unittest.TestCase):
    def test_bad_rkey_flushes_the_queue(self):
        sim = run(40, opcode="write", bad_rkey_message=3, reordering=False)
        self.assertEqual(sim.status, "QP_ERROR")
        statuses = [status for _, status in sim.a.send_cqes]
        self.assertEqual(statuses[:4], ["success"] * 3 + ["remote access error"])
        self.assertEqual(set(statuses[4:]), {"flushed"})
        self.assertEqual((len(statuses), len(sim.a.outstanding)), (10, 0))

    def test_retry_exceeded(self):
        sim = run(8, opcode="send", data_drop=1, policy=Policy(retry_limit=2))
        self.assertEqual((sim.status, sim.a.timeouts), ("QP_ERROR", 2))
        self.assertEqual(sim.a.send_cqes, [(0, "retry count exceeded"), (1, "flushed")])

    def test_atomic_table_overflow(self):
        d = Device(0, Policy(max_rd_atomic=2))
        d.receive(DataPacket(0, op="atomic_fadd", atomic_idx=2, last=True))
        self.assertIn("atomic table", d.error)
        self.assertEqual(d.pending_acks[0].nak, d.error)


class PathTests(unittest.TestCase):
    def test_rotation(self):
        s = PathSelector(4, 512)
        self.assertEqual([s.pick(256) for _ in range(6)], [0, 0, 1, 1, 2, 2])

    def test_multipath_runs(self):
        sim = run(paths=8, path_skew_ns=200, opcode="write", **LOSSY)
        self.assertEqual(sim.status, "COMPLETED")
        self.assertTrue(all(sim.selectors["TX"].sent))


class KiwiDefaultTests(unittest.TestCase):
    def fields(self, **changes):
        fields = {key: getattr(config, key) for key in {**POLICY_FIELDS, **SIM_FIELDS}}
        fields.update(classic_settings.KIWI, **changes)
        return fields

    def test_values_match_the_c_model_reset_state(self):
        # RUD_MASK_BYTES_MAX = 8: 64 PSN blocks, 16 of them, one kept free.
        block, total = 8 * 8, 16 * 8 * 8
        k = classic_settings.KIWI
        self.assertEqual((k["PSN_WINDOW"], k["OUTSTANDING_LIMIT"]), (total - block,) * 2)
        self.assertEqual((k["MIN_DISTANCE"], k["MAX_DISTANCE"]), (total // 2 - 2, total // 2))
        self.assertEqual((k["MASK_FEEDBACK_LIMIT"], k["ACK_EVERY_N_PACKETS"]), (block // 4, 128))
        self.assertEqual((k["FAR_COUNT_LIMIT"], k["RETR_ID_BITS"], k["PACKET_SIZE_BYTES"]), (1, 4, 4096))

    def test_completes_under_loss(self):
        for opcode in ("raw", "mix"):
            with self.subTest(opcode=opcode):
                sim = from_fields(self.fields(OPCODE=opcode, PACKET_COUNT=4000, DATA_DROP_RATE=0.01,
                                              ACK_DROP_RATE=0.01))
                self.assertEqual(sim.run(), "COMPLETED")
                self.assertGreater(sim.a.current_retr_id, 0)

    def test_request_without_forced_mask(self):
        d = Device(0, Policy(far_limit=1, minimum=1, maximum=2, request_mask=False))
        d.receive(DataPacket(5))
        ack = d.pending_acks[0]
        self.assertEqual((ack.retr_req, ack.mask_valid), (True, False))

    def test_short_retr_id_wraps(self):
        d = Device(0, Policy(retr_id_bits=4))
        d.current_retr_id = 17
        self.assertEqual((d.wire_retr_id(), d.request_status(1), d.request_status(0)),
                         (1, "accepted", "stale"))
