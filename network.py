from random import Random


class Network:
    """One direction of a full-duplex link. Times on the queue are in ps."""

    def __init__(self, seed, low, high, delays=None, drop_rate=0, reordering=True):
        self.drop_rate = drop_rate
        self.dropped = 0
        if not 0 <= low <= high:
            raise ValueError("Require 0 <= MIN_DELAY_NS <= MAX_DELAY_NS")
        self.reordering = reordering
        self.random = Random(seed)
        self.low, self.high = low, high
        self.delays = delays or {}
        self.path_delays = None  # Fixed delay per path, when set.

    def arrival(self, packet, now):
        if self.drop_rate and self.random.random() < self.drop_rate:
            self.dropped += 1
            return None
        delay = self.delays.get(packet.psn)
        if delay is None:
            if self.path_delays:
                delay = self.path_delays[packet.path] if self.reordering else 0
            else:
                delay = self.random.randint(self.low, self.high) if self.reordering else self.low
        if type(delay) is not int or delay < 0:
            raise ValueError("Delay must be a nonnegative integer in ns")
        return now + delay * 1000


class AckNetwork:
    """Independent reverse-path jitter and loss, with no DATA RNG coupling."""

    def __init__(self, seed, low, high, drop_rate, reordering=True):
        if type(low) is not int or type(high) is not int or not 0 <= low <= high or not 0 <= drop_rate <= 1:
            raise ValueError("Invalid ACK delay range or drop probability")
        self.reordering = reordering
        self.random = Random(seed)
        self.low, self.high, self.drop_rate = low, high, drop_rate
        self.path_delays = None

    def arrival(self, now, path=0):
        if self.drop_rate and self.random.random() < self.drop_rate:
            return None
        if self.path_delays:
            delay = self.path_delays[path] if self.reordering else 0
        else:
            delay = self.random.randint(self.low, self.high) if self.reordering else self.low
        return now + 1000 * delay
