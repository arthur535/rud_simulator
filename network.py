from random import Random


class Network:
    """Assign propagation delay once per route. Loss is sampled per transmission."""

    def __init__(self, seed, low, high, delays=None, drop_rate=0, reordering=True, paths=1):
        if type(low) is not int or type(high) is not int or not 0 <= low <= high:
            raise ValueError("Require 0 <= minimum delay <= maximum delay (integer ns)")
        if not 0 <= drop_rate <= 1:
            raise ValueError("Drop probability must be between 0 and 1")
        self.drop_rate = drop_rate
        self.dropped = 0
        self.random = Random(seed)
        self.delays = delays or {}  # Directed test overrides by PSN.
        rng = Random(seed + 5)
        self.path_delays = [rng.randint(low, high) if reordering else low for _ in range(paths)]

    def arrival(self, packet, now):
        delay = self.delays.get(packet.psn, self.path_delays[packet.path])
        if type(delay) is not int or delay < 0:
            raise ValueError("Delay must be a nonnegative integer in ns")
        return self.delivery(now, delay)

    def delivery(self, now, delay):
        if self.drop_rate and self.random.random() < self.drop_rate:
            self.dropped += 1
            return None
        return now + delay * 1000


class AckNetwork(Network):
    def __init__(self, seed, low, high, drop_rate, reordering=True, paths=1):
        super().__init__(seed, low, high, drop_rate=drop_rate, reordering=reordering, paths=paths)

    def arrival(self, now, path=0):
        return self.delivery(now, self.path_delays[path])
