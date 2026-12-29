from math import isfinite
from time import perf_counter
from heapq import heappop, heappush
from itertools import count as counter

import config
from device import Device, Policy
from network import Network, AckNetwork

ACK_ARRIVAL = "ACK_ARRIVAL"
PACKET_SEND = "SEND"
PACKET_ARRIVAL = "ARRIVAL"


def from_fields(fields, **options):
    """Convert the desktop and browser forms to the same simulation parameters."""
    v = {}
    for key, value in fields.items():
        raw = str(value).strip()
        if key in ("RX_PACKET_COUNT", "EVENT_LIMIT") and raw.lower() in ("none", ""):
            v[key] = None
        else:
            convert = float if key.endswith(("RATE", "GBPS")) else int
            try:
                v[key] = convert(raw)
            except ValueError:
                raise ValueError(f"Invalid value for {key}") from None
    policy = Policy(minimum=v["MIN_DISTANCE"], maximum=v["MAX_DISTANCE"],
                    far_limit=v["FAR_COUNT_LIMIT"], mask_limit=v["MASK_FEEDBACK_LIMIT"],
                    ack_every=v["ACK_EVERY_N_PACKETS"])
    return Simulator(count=v["PACKET_COUNT"], rx_count=v["RX_PACKET_COUNT"],
                     size=v["PACKET_SIZE_BYTES"], start=v["START_PSN"], seed=v["RANDOM_SEED"],
                     outstanding_limit=v["OUTSTANDING_LIMIT"], policy=policy, speed=v["LINK_SPEED_GBPS"],
                     low=v["DATA_MIN_DELAY_NS"], high=v["DATA_MAX_DELAY_NS"],
                     ack_low=v["ACK_MIN_DELAY_NS"], ack_high=v["ACK_MAX_DELAY_NS"],
                     data_drop=v["DATA_DROP_RATE"], ack_drop=v["ACK_DROP_RATE"],
                     event_limit=v["EVENT_LIMIT"], **options)


class Simulator:
    def __init__(self, count=config.PACKET_COUNT, rx_count=config.RX_PACKET_COUNT,
                 start=config.START_PSN, speed=config.LINK_SPEED_GBPS,
                 size=config.PACKET_SIZE_BYTES, low=config.DATA_MIN_DELAY_NS,
                 high=config.DATA_MAX_DELAY_NS, seed=config.RANDOM_SEED,
                 delays=None, rx_delays=None, record=config.SAVE_EVENT_HISTORY,
                 begin=config.EVENT_START, end=config.EVENT_STOP, debug=config.DEBUG_LOGGING,
                 policy=Policy(), ack_low=config.ACK_MIN_DELAY_NS,
                 ack_high=config.ACK_MAX_DELAY_NS, ack_drop=config.ACK_DROP_RATE,
                 outstanding_limit=config.OUTSTANDING_LIMIT, data_drop=config.DATA_DROP_RATE,
                 event_limit=config.EVENT_LIMIT, reordering=config.REORDERING,
                 capture=config.CAPTURE_PACKETS):
        self.reordering = reordering
        self.last_due = {"TX": 0, "RX": 0}
        self.capture = None
        if capture:
            from capture import Capture
            self.capture = Capture()
        if type(outstanding_limit) is not int or outstanding_limit < 1:
            raise ValueError("Outstanding limit must be a positive integer")
        if event_limit is not None and (type(event_limit) is not int or event_limit < 1):
            raise ValueError("Event limit must be positive or None")
        if type(seed) is not int or type(size) is not int or not isfinite(speed):
            raise ValueError("Check seed, packet size and speed")
        if not 0 <= data_drop <= 1:
            raise ValueError("DATA loss probability must be between 0 and 1")
        if end is not None and type(end) is not int:
            raise ValueError("Replay end must be an integer or None")
        self.event_limit = event_limit
        self.events = self.elapsed = 0
        self.status = "RUNNING"
        self.size, self.speed = size, speed
        self.latency_sum = self.delivered = self.max_latency = 0
        if rx_count is None:
            rx_count = count
        if any(type(n) is not int or n < 0 for n in (count, rx_count, start, begin, low, high)):
            raise ValueError("Counts, PSNs, event indices and delays must be nonnegative integers")
        if speed <= 0 or size <= 0 or (end is not None and end <= begin):
            raise ValueError("Check link speed, packet size and event range")
        self.packet_ps = round(size * 8000 / speed)
        if self.packet_ps < 1:
            raise ValueError("Serialization time below picosecond resolution")
        self.a = Device(start, policy, debug, outstanding_limit, initiator=True)
        self.b = Device(start, policy, debug, outstanding_limit, initiator=False)
        self.initiator, self.target = self.a, self.b
        self.ack_paths = {name: AckNetwork(seed + i, ack_low, ack_high, ack_drop, reordering)
                          for i, name in enumerate(("TX", "RX"), 2)}
        self.data_time_ps = 0
        self.channels = {
            "TX": (self.a, self.b, Network(seed, low, high, delays, data_drop, reordering), count),
            "RX": (self.b, self.a, Network(seed + 1, low, high, rx_delays, data_drop, reordering), rx_count),
        }
        self.time_ps = 0
        self.queue = []
        self.ids = counter()
        self.debug = debug
        self.history = []
        self.initial_flight = {}
        self.begin, self.end = begin, end
        self.record = record
        self.index = 0
        for name, (_, _, _, limit) in self.channels.items():
            if limit:
                self.schedule(0, PACKET_SEND, name)

    def schedule(self, time, kind, name, packet=None, sent=None):
        heappush(self.queue, (time, next(self.ids), kind, name, packet, sent))

    def transmit(self, name, packet, due, kind, trigger_psn=None):
        if due is not None:
            if not self.reordering:
                # Both packet types share a FIFO per physical direction.
                due = self.last_due[name] = max(due, self.last_due[name])
            self.schedule(due, kind, name, packet, self.time_ps)
        if self.capture:
            self.capture.send(name, packet, self.time_ps, due, trigger_psn)
        return due

    def send_acks(self, data_direction, trigger_psn=None):
        target = self.channels[data_direction][1]
        reverse = "RX" if data_direction == "TX" else "TX"
        for ack in target.pending_acks:
            due = self.ack_paths[reverse].arrival(self.time_ps)
            self.transmit(reverse, ack, due, ACK_ARRIVAL, trigger_psn)
            if due is None:
                target.acks_dropped += 1
                if self.debug:
                    print(self.time_ps, reverse, "ACK_DROP", ack)
        target.pending_acks.clear()

    def step(self):
        if not self.queue:
            return
        if self.record and self.index == self.begin:
            self.initial_stats = {key: (src.sent, dst.received, dst.ack_psn)
                                  for key, (src, dst, _, _) in self.channels.items()}
            # One checkpoint for packets already in flight at the replay boundary.
            self.initial_flight = {(name, p.psn): (sent, due, p.retr_id)
                                   for due, _, kind, name, p, sent in self.queue
                                   if kind == PACKET_ARRIVAL}
        now, _, kind, name, packet, sent = heappop(self.queue)
        self.time_ps = now
        self.events += 1
        if sent is not None:
            self.latency_sum += now - sent
            self.max_latency = max(self.max_latency, now - sent)
            self.delivered += 1
        source, target, network, limit = self.channels[name]
        outcome = None
        if kind == ACK_ARRIVAL:
            outcome = target.receive_ack(packet, now)
            if target.protocol_errors:
                self.status = "PROTOCOL_ERROR"
            forward = "RX" if name == "TX" else "TX"
            if target.stall_start is not None and target.can_send(self.channels[forward][3]):
                target.stalled_ps += now - target.stall_start
                target.stall_start = None
                self.schedule(max(now, target.next_slot), PACKET_SEND, forward)
            due = now
        elif kind == PACKET_SEND:
            packet = source.send(now)
            due = network.arrival(packet, now)
            due = self.transmit(name, packet, due, PACKET_ARRIVAL)
            if due is None and self.debug:
                print(now, name, "DATA_DROP", packet)
            source.next_slot = now + self.packet_ps
            if source.can_send(limit):
                self.schedule(source.next_slot, PACKET_SEND, name)
            elif source.sent < limit:
                source.stall_start = now
                source.stalls += 1
        else:
            due = now
            self.data_time_ps = now
            target.receive(packet)
            if target.pending_acks:
                self.send_acks(name, packet.psn)

        if self.capture and sent is not None:
            self.capture.arrive(packet, self.events, outcome)
        if self.debug:
            print(now, name, kind, packet)
        if self.record:
            if self.index >= self.begin:
                item = packet if kind == ACK_ARRIVAL else packet.psn
                self.history.append((now, name, kind, item, due, source.sent,
                                     target.received, target.ack_psn, packet.retr_id, outcome))
            self.index += 1
            if self.index == self.end:
                self.record = False

    def drain(self):
        # Flush only previously unadvertised progress, never retry a lost ACK.
        for name, (_, target, _, _) in self.channels.items():
            if target.ack_psn > target.advertised:
                target.generate_ack(retr_id=target.progress_retr_id)
                self.send_acks(name)
        if not self.queue:
            complete = all(src.sent == count and not src.outstanding
                           for src, _, _, count in self.channels.values())
            self.status = "COMPLETED" if complete else "STALLED"

    def stop(self):
        if self.status == "RUNNING":
            self.status = "STOPPED_BY_USER"

    def run(self, batch=None):
        """A bounded batch yields to the UI without changing simulated time."""
        started = perf_counter()
        stop_at = self.events + batch if batch else None
        while self.status == "RUNNING":
            if not self.queue:
                self.drain()
                if not self.queue:
                    break
            if self.event_limit and self.events >= self.event_limit:
                self.status = "EVENT_LIMIT_REACHED"
                break
            if stop_at and self.events >= stop_at:
                break
            self.step()
        self.elapsed += perf_counter() - started
        return self.status
