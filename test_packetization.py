import classic_settings  # noqa: F401  Must be first.
import unittest

from simulator import Simulator, from_fields


class PathDelayTests(unittest.TestCase):
    def test_single_path_even_with_reordering_enabled(self):
        for model in ("paths", "random", "tb"):
            with self.subTest(model=model):
                s = Simulator(256, paths=1, delay_model=model, capture=True, reordering=True)
                self.assertEqual(s.run(), "COMPLETED")
                self.assertEqual(s.b.out_of_order, 0)
                for name in ("TX", "RX"):
                    rows = [r for r in s.capture.rows if r[1] == name]
                    self.assertEqual(len({r[3] - r[2] for r in rows}), 1)
                    self.assertEqual([r[4] for r in rows], sorted(r[4] for r in rows))

    def test_paths_have_stable_delays_and_inherit_ack_route(self):
        opts = dict(paths=4, low=100, high=5000, ack_low=10, ack_high=90,
                    bytes_per_path=256, size=256)
        s = Simulator(60, capture=True, **opts)
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual(s.path_delays, Simulator(60, **opts).path_delays)
        self.assertGreater(s.b.out_of_order, 0)
        data_paths = {}
        for row in s.capture.rows:
            path = row[13]
            delay = (row[3] - row[2]) / 1000
            if row[5] == "DATA":
                data_paths[row[6], row[3]] = path  # Retries can use a different path.
                self.assertEqual(delay, s.path_delays["TX"][path])
                self.assertTrue(100 <= delay <= 5000)
            else:
                self.assertEqual(delay, s.ack_paths["RX"].path_delays[path])
                self.assertTrue(10 <= delay <= 90)
                if row[11] is not None:
                    self.assertEqual(path, data_paths[row[11], row[2]])
        for direction in ("TX", "RX"):
            for path in range(4):
                order = [r[4] for r in s.capture.rows if r[1] == direction and r[13] == path]
                self.assertEqual(order, sorted(order))

    def test_round_robin_includes_short_packets(self):
        s = Simulator(message_count=3, message_size_bytes=257, size=256, paths=3,
                      capture=True, low=100, high=100)
        self.assertEqual(s.run(), "COMPLETED")
        self.assertEqual([r[13] for r in s.capture.rows if r[5] == "DATA"], [0, 1, 2]*2)

    def test_no_reordering_uses_minimum(self):
        s = Simulator(100, paths=3, low=200, ack_low=150, reordering=False)
        s.run()
        self.assertEqual(s.path_delays["TX"], [200]*3)
        self.assertEqual(s.ack_paths["RX"].path_delays, [150]*3)
        self.assertEqual(s.b.out_of_order, 0)


class PacketizationTests(unittest.TestCase):
    def test_short_final_packet_and_timing(self):
        for opcode in ("raw", "write", "send", "read"):
            with self.subTest(opcode=opcode):
                s = Simulator(message_count=3, message_size_bytes=5000, size=4096,
                              opcode=opcode, start=123, capture=True, paths=1)
                self.assertEqual(s.run(), "COMPLETED")
                data = [r for r in s.capture.rows if r[5] == "DATA"]
                self.assertEqual([r[14] for r in data], [0, 0, 1, 1, 2, 2])
                self.assertEqual([r[15] for r in data], [4096, 904]*3)
                self.assertEqual([r[2] for r in data], [0, 81920, 100000, 181920, 200000, 281920])
                self.assertEqual(s.b.unique_bytes, 15000)
                self.assertEqual(s.a.busy_ps, 300000)
                self.assertEqual(s.a.sent, 6)
                if opcode != "raw":
                    self.assertEqual(s.a.completed_sends, 3)

    def test_message_boundaries(self):
        for length, packets in [(1, 1), (256, 1), (257, 2), (512, 2), (513, 3)]:
            s = from_fields(dict(MESSAGE_COUNT=5, RX_MESSAGE_COUNT=2, MESSAGE_SIZE_BYTES=length,
                                 PACKET_SIZE_BYTES=256, PATHS=1))
            self.assertEqual(s.run(), "COMPLETED")
            self.assertEqual((s.a.sent, s.b.sent), (5 * packets, 2 * packets))
            self.assertEqual((s.b.unique_bytes, s.a.unique_bytes), (5 * length, 2 * length))

    def test_message_count_for_mixed_and_atomic(self):
        for opcode in ("mix", "atomic_fadd"):
            s = Simulator(message_count=24, message_size_bytes=600, size=256, opcode=opcode, paths=1)
            self.assertEqual(s.run(), "COMPLETED")
            self.assertEqual(s.a.completed_sends, 24)
            self.assertEqual(s.a.sent, sum(1 if m.op.startswith("atomic") else 3
                                           for m in s.a.workload.messages))

    def test_validation(self):
        for opts in (dict(message_size_bytes=0), dict(size=0), dict(message_count=-2),
                     dict(paths=1024), dict(low=300, high=299)):
            with self.assertRaises(ValueError):
                Simulator(**opts)
