import classic_settings  # noqa: F401  Must be first.
import unittest

from simulator import Simulator, PACKET_ARRIVAL
from packet import Packet


def arrivals(sim, name="TX"):
    return [e[3] for e in sim.history if e[1] == name and e[2] == PACKET_ARRIVAL]


class SimulatorTests(unittest.TestCase):
    def test_ordered(self):
        for delay in (0, 5000):
            with self.subTest(delay=delay):
                s = Simulator(100_000, 0, size=4096, low=delay, high=delay)
                s.run()
                self.assertEqual(s.b.out_of_order, 0)
                self.assertEqual(s.b.ack_psn, 99_999)
                self.assertEqual(s.data_time_ps, 99999 * 81920 + delay * 1000)

    def test_random(self):
        s = Simulator(100_000, 0, size=4096, low=2500, high=5000)
        s.run()
        self.assertGreater(s.b.out_of_order, 0)
        self.assertLessEqual(s.b.max_distance, 30)  # floor((5000 - 2500) / 81.92)
        self.assertEqual(s.b.received, s.b.ack_psn + 1)
        self.assertEqual(s.b.ack_psn, 99_999)

    def test_directed(self):
        s = Simulator(63, 0, paths=63, size=4096, low=0, high=0, delays={0: 5000}, record=True)
        s.run()
        self.assertEqual(arrivals(s), [*range(1, 62), 0, 62])
        self.assertEqual(s.b.max_distance, 61)
        self.assertEqual(s.b.ack_psn, 62)

    def test_million(self):
        s = Simulator(1_000_000, 0, record=False, debug=False)
        s.run()
        self.assertEqual(s.b.ack_psn, 999_999)
        self.assertFalse(s.history or s.queue or s.b.buffered)

    def test_repeat_and_range(self):
        a = Simulator(500, 300, record=True, end=None)
        b = Simulator(500, 300, record=True, end=None)
        c = Simulator(500, 300, record=True, begin=101, end=201)
        for s in (a, b, c):
            s.run()
        self.assertEqual(a.history, b.history)
        self.assertEqual(a.history[101:201], c.history)
        self.assertEqual((c.a.ack_psn, c.b.ack_psn), (299, 499))
        self.assertNotEqual(arrivals(a, "RX"), list(range(300)))

    def test_duplicates_and_gap(self):
        b = Simulator(0, start=10).b
        self.assertEqual([b.receive(Packet(i)) for i in [11, 11, 10, 10]], [1, 1, 0, -2])
        self.assertEqual((b.duplicates, b.ack_psn), (2, 11))
