from math import isfinite
from time import perf_counter
from random import Random
from dataclasses import replace
from heapq import heappop, heappush
from itertools import count as counter

import config
from device import Device, Policy
from messages import Workload
from multipath import PathSelector
import tb_delays
from network import Network, AckNetwork

ACK_ARRIVAL = "ACK_ARRIVAL"
PACKET_SEND = "SEND"
PACKET_ARRIVAL = "ARRIVAL"
TIMEOUT = "TIMEOUT"
RESPONSE_ARRIVAL = "RESPONSE"

# Form field -> Policy attribute and Simulator argument. Missing fields keep config.py values.
POLICY_FIELDS = dict(
    MIN_DISTANCE="minimum", MAX_DISTANCE="maximum", FAR_COUNT_LIMIT="far_limit",
    MASK_FEEDBACK_LIMIT="mask_limit", ACK_EVERY_N_PACKETS="ack_every",
    RETRANSMISSION="retransmit", RETRY_TIMEOUT_NS="retry_timeout_ns", RETRY_LIMIT="retry_limit",
    PSN_WINDOW="psn_window", DUPLICATE_ACK_INTERVAL_NS="duplicate_ack_ns", ACK_REQUEST="ack_request",
    IDLE_ACK_FLUSH="idle_flush", REQUEST_CARRIES_MASK="request_mask",
    CHUNK_ORIGIN_START_PSN="chunk_origin_start", RETR_ID_BITS="retr_id_bits",
    IGNORED_REQUEST_KEEPS_MASK="ignored_keeps_mask",
    PROCESS_ACK_ON_IGNORED_REQUEST="process_ack_on_ignored_request",
    RQ_DEPTH="rq_depth", RQ_REPOST_NS="rq_repost_ns", MAX_RD_ATOMIC="max_rd_atomic")
SIM_FIELDS = dict(
    PACKET_COUNT="count", RX_PACKET_COUNT="rx_count", PACKET_SIZE_BYTES="size", START_PSN="start",
    RANDOM_SEED="seed", OUTSTANDING_LIMIT="outstanding_limit", LINK_SPEED_GBPS="speed",
    DATA_MIN_DELAY_NS="low", DATA_MAX_DELAY_NS="high", ACK_MIN_DELAY_NS="ack_low",
    ACK_MAX_DELAY_NS="ack_high", DATA_DROP_RATE="data_drop", ACK_DROP_RATE="ack_drop",
    EVENT_LIMIT="event_limit", OPCODE="opcode", MESSAGE_PACKETS="message_packets",
    BAD_RKEY_MESSAGE="bad_rkey_message", PATHS="paths", BYTES_PER_PATH="bytes_per_path",
    PATH_SKEW_NS="path_skew_ns", DELAY_MODEL="delay_model", MAX_PATH_DELAY_NS="max_path_delay")
TEXT_FIELDS = ("OPCODE", "DELAY_MODEL")


def convert(key, value):
    raw = str(value).strip()
    if key in TEXT_FIELDS:
        return raw
    if key in ("RX_PACKET_COUNT", "EVENT_LIMIT") and raw.lower() in ("none", ""):
        return None
    if isinstance(value, bool):
        return value
    try:
        return (float if key.endswith(("RATE", "GBPS")) else int)(raw)
    except ValueError:
        raise ValueError(f"Invalid value for {key}") from None


def from_fields(fields, **options):
    """Build a Simulator from config-style names: the forms and the profiles use this."""
    values = {key: convert(key, value) for key, value in fields.items()}
    policy = Policy(**{POLICY_FIELDS[k]: v for k, v in values.items() if k in POLICY_FIELDS})
    arguments = {SIM_FIELDS[k]: v for k, v in values.items() if k in SIM_FIELDS}
    arguments.update(options)
    return Simulator(policy=policy, **arguments)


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
                 capture=config.CAPTURE_PACKETS, opcode=config.OPCODE,
                 message_packets=config.MESSAGE_PACKETS, bad_rkey_message=config.BAD_RKEY_MESSAGE,
                 paths=config.PATHS, bytes_per_path=config.BYTES_PER_PATH,
                 path_skew_ns=config.PATH_SKEW_NS, delay_model=config.DELAY_MODEL,
                 max_path_delay=config.MAX_PATH_DELAY_NS):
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
        if delay_model not in ("tb", "random"):
            raise ValueError("DELAY_MODEL must be tb or random")
        if any(type(n) is not int or n < 0 for n in (paths, bytes_per_path, max_path_delay)):
            raise ValueError("Path count, bytes per path and delay must be nonnegative integers")
        # As in the testbench, everything travelling one way shares that side's table,
        # so ACKs use a different table from the DATA they acknowledge.
        self.path_delays = {}
        if delay_model == "tb":
            packets = max(count, rx_count)
            retry = self.a.policy.retry_timeout_ns
            delay_random = Random(seed + 5)
            table, per_path = tb_delays.build(delay_random, packets, size, retry,
                                              paths, bytes_per_path, max_path_delay)
            paths, bytes_per_path = len(table), per_path
            for name in ("TX", "RX"):
                self.path_delays[name] = table
                self.channels[name][2].path_delays = table
                self.ack_paths[name].path_delays = table
                # The peer draws its own delays over the same spray layout.
                table = tb_delays.build(delay_random, packets, size, retry,
                                        paths, bytes_per_path, max_path_delay)[0]
        paths, bytes_per_path = paths or 1, bytes_per_path or 4096
        if type(path_skew_ns) is not int or path_skew_ns < 0:
            raise ValueError("Check path skew")
        self.path_skew = path_skew_ns * 1000
        self.selectors = {name: PathSelector(paths, bytes_per_path) for name in ("TX", "RX")}
        self.opcode = opcode
        for source, target, total in ((self.a, self.b, count), (self.b, self.a, rx_count)):
            if opcode != "raw" and total:
                source.workload = Workload(total, message_packets, opcode, seed)
                target.bad_rkey_message = bad_rkey_message
        self.response_slot = {"TX": 0, "RX": 0}
        self.responses = 0
        self.time_ps = 0
        self.queue = []
        self.ids = counter()
        self.debug = debug
        self.history = []
        self.initial_flight = {}
        self.begin, self.end = begin, end
        self.record = record
        self.index = 0
        for name, (source, _, _, limit) in self.channels.items():
            if limit:
                source.send_queued = True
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
            due = self.ack_paths[reverse].arrival(self.time_ps, ack.path)
            self.transmit(reverse, ack, due, ACK_ARRIVAL, trigger_psn)
            if due is None:
                target.acks_dropped += 1
                if self.debug:
                    print(self.time_ps, reverse, "ACK_DROP", ack)
        target.pending_acks.clear()

    def send_responses(self, data_direction):
        """READ data and atomic results use the reverse DATA path and can be lost like DATA."""
        target = self.channels[data_direction][1]
        reverse = "RX" if data_direction == "TX" else "TX"
        network = self.channels[reverse][2]
        for response in target.pending_responses:
            start = max(self.time_ps, self.response_slot[reverse])
            self.response_slot[reverse] = start + self.packet_ps
            due = network.arrival(response, start)
            if due is not None:
                due += response.path * self.path_skew
            self.transmit(reverse, response, due, RESPONSE_ARRIVAL)
            self.responses += 1
        target.pending_responses.clear()

    def check_errors(self):
        """Flush every sender that reached the QP error state."""
        for source, _, _, _ in self.channels.values():
            if source.error and (source.outstanding or source.sent):
                source.flush()
                self.status = "QP_ERROR"

    def kick(self, name):
        """Queue the next DATA slot of a direction that was idle or stalled."""
        source, _, _, limit = self.channels[name]
        if source.send_queued or not source.can_send(limit):
            return
        if source.stall_start is not None:
            source.stalled_ps += self.time_ps - source.stall_start
            source.stall_start = None
        source.send_queued = True
        self.schedule(max(self.time_ps, source.next_slot), PACKET_SEND, name)

    def arm_timer(self, name, restart=False):
        source = self.channels[name][0]
        timeout = source.policy.retry_timeout_ns * 1000
        if not (source.policy.retransmit and timeout):
            return
        if not source.outstanding or source.error:
            source.timer_deadline = None
            return
        if restart or source.timer_deadline is None:
            source.timer_deadline = self.time_ps + timeout
        if not source.timer_queued:
            source.timer_queued = True
            self.schedule(source.timer_deadline, TIMEOUT, name)

    def timer_event(self):
        """Pop the retry timer at the queue head. Only a real expiry counts as an event."""
        now, _, _, name, _, _ = heappop(self.queue)
        source = self.channels[name][0]
        source.timer_queued = False
        if source.timer_deadline is None:
            return
        if now < source.timer_deadline:
            source.timer_queued = True
            self.schedule(source.timer_deadline, TIMEOUT, name)
            return
        self.time_ps = now
        self.events += 1
        limit = source.policy.retry_limit
        if limit != 8 and source.retry_count >= limit:
            source.error = "retry count exceeded"
            self.check_errors()
            return
        source.retry_count += 1
        source.timeouts += 1
        source.current_retr_id += 1
        if self.debug:
            print(now, name, "TIMEOUT", source.retry_count)
        source.rollback()
        source.timer_deadline = None
        self.arm_timer(name)
        self.kick(name)

    def only_timers(self):
        return len(self.queue) <= 2 and all(item[2] == TIMEOUT for item in self.queue)

    def step(self):
        if self.queue and self.queue[0][2] == TIMEOUT:
            self.timer_event()
            return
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
        if kind in (ACK_ARRIVAL, RESPONSE_ARRIVAL):
            before = (target.last_ack_psn, target.cumulative + target.selective + target.response_count)
            forward = "RX" if name == "TX" else "TX"
            if kind == RESPONSE_ARRIVAL:
                target.receive_response(packet, now)
            else:
                outcome = target.receive_ack(packet, now)
            if target.protocol_errors:
                self.status = "PROTOCOL_ERROR"
            progress = before != (target.last_ack_psn,
                                  target.cumulative + target.selective + target.response_count)
            self.check_errors()
            if progress:
                target.retry_count = 0
            self.arm_timer(forward, restart=progress)
            self.kick(forward)
            due = now
        elif kind == PACKET_SEND:
            source.send_queued = False
            if not source.can_send(limit):
                return
            path = self.selectors[name].pick(self.size)
            packet = source.send(now)
            ack_req = source.policy.ack_request and not source.can_send(limit)
            if path or ack_req:
                packet = replace(packet, path=path, ack_req=ack_req)
            due = network.arrival(packet, now)
            if due is not None:
                due += path * self.path_skew
            due = self.transmit(name, packet, due, PACKET_ARRIVAL)
            if due is None and self.debug:
                print(now, name, "DATA_DROP", packet)
            source.next_slot = now + self.packet_ps
            self.arm_timer(name)
            if source.can_send(limit):
                source.send_queued = True
                self.schedule(source.next_slot, PACKET_SEND, name)
            elif source.sent < limit:
                source.stall_start = now
                source.stalls += 1
        else:
            due = now
            self.data_time_ps = now
            target.receive(packet, now)
            if target.pending_acks:
                self.send_acks(name, packet.psn)
            if target.pending_responses:
                self.send_responses(name)

        if self.capture and sent is not None:
            self.capture.arrive(packet, self.events, outcome)
        if self.debug:
            print(now, name, kind, packet)
        if self.record and kind != RESPONSE_ARRIVAL:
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
            if target.policy.idle_flush and not target.error and target.ack_psn > target.advertised:
                target.generate_ack(retr_id=target.progress_retr_id)
                self.send_acks(name)
        if self.only_timers() and all(src.timer_deadline is None for src, _, _, _ in self.channels.values()):
            self.queue.clear()
        if not self.queue:
            complete = all(src.sent == count and not src.outstanding
                           and (not src.workload or src.completed_sends == len(src.workload.messages))
                           for src, _, _, count in self.channels.values())
            failed = any(src.error for src, _, _, _ in self.channels.values())
            self.status = "QP_ERROR" if failed else "COMPLETED" if complete else "STALLED"

    def stop(self):
        if self.status == "RUNNING":
            self.status = "STOPPED_BY_USER"

    def run(self, batch=None):
        """A bounded batch yields to the UI without changing simulated time."""
        started = perf_counter()
        stop_at = self.events + batch if batch else None
        while self.status == "RUNNING":
            if self.only_timers():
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
