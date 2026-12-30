from dataclasses import dataclass, replace

import config
from messages import ATOMICS, CONSUMES_RQ, NEEDS_RESPONSE
from packet import PSN_MODULO, AckPacket, DataPacket, ResponsePacket, unwrap, wire


@dataclass
class MaskChunk:
    bitmap: int = 0
    feedback_count: int = 0
    triggers: int = 0


@dataclass(frozen=True)
class Policy:
    minimum: int = config.MIN_DISTANCE
    maximum: int = config.MAX_DISTANCE
    far_limit: int = config.FAR_COUNT_LIMIT
    mask_limit: int = config.MASK_FEEDBACK_LIMIT
    ack_every: int = config.ACK_EVERY_N_PACKETS
    process_ack_on_ignored_request: bool = config.PROCESS_ACK_ON_IGNORED_REQUEST
    reset_after_request: bool = config.RESET_AFTER_REQUEST
    request_ack_chunk: bool = config.REQUEST_ACK_CHUNK
    count_duplicates: bool = config.COUNT_DUPLICATES
    reset_only_trigger: bool = config.RESET_ONLY_TRIGGERING_CHUNK
    merge_same: bool = config.MERGE_SAME_CHUNK
    keep_both: bool = config.KEEP_BOTH_CHUNKS
    retransmit: bool = config.RETRANSMISSION
    retry_timeout_ns: int = config.RETRY_TIMEOUT_NS
    retry_limit: int = config.RETRY_LIMIT
    psn_window: int = config.PSN_WINDOW
    duplicate_ack_ns: int = config.DUPLICATE_ACK_INTERVAL_NS
    ack_request: bool = config.ACK_REQUEST
    idle_flush: bool = config.IDLE_ACK_FLUSH
    request_mask: bool = config.REQUEST_CARRIES_MASK
    chunk_origin_start: bool = config.CHUNK_ORIGIN_START_PSN
    retr_id_bits: int = config.RETR_ID_BITS
    ignored_keeps_mask: bool = config.IGNORED_REQUEST_KEEPS_MASK
    rq_depth: int = config.RQ_DEPTH
    rq_repost_ns: int = config.RQ_REPOST_NS
    max_rd_atomic: int = config.MAX_RD_ATOMIC

    def __post_init__(self):
        if any(type(n) is not int for n in (self.minimum, self.maximum, self.far_limit,
                                            self.mask_limit, self.ack_every)) or self.ack_every < 1:
            raise ValueError("Use integer thresholds and a positive ACK interval")
        if not 0 <= self.minimum < self.maximum or min(self.far_limit, self.mask_limit) < 1:
            raise ValueError("Invalid distance thresholds or feedback limits")
        if min(self.retry_timeout_ns, self.retry_limit, self.psn_window, self.duplicate_ack_ns) < 0:
            raise ValueError("Retry, window and duplicate ACK settings must be nonnegative")
        if min(self.retr_id_bits, self.rq_depth, self.rq_repost_ns) < 0 or self.max_rd_atomic < 1:
            raise ValueError("Check retrID width, RQ settings and MAX_RD_ATOMIC")


class Device:
    def __init__(self, start_psn, policy=Policy(), debug=False, limit=config.OUTSTANDING_LIMIT,
                 initiator=None):
        self.is_initiator = initiator
        self.current_retr_id = 0
        self.last_processed_retr_id = None
        self.valid_retr_requests = self.generation_transitions = 0
        self.duplicate_retr_requests = self.stale_retr_requests = self.future_retr_requests = 0
        self.accepted_requests = []
        self.outstanding_snapshots = []
        self.request_triggers = []
        self.progress_retr_id = None
        self.start_psn = start_psn
        # Inclusive ACKs start just before the first possible DATA PSN.
        self.last_ack_psn = self.advertised = start_psn - 1
        self.limit = limit
        self.outstanding = {}
        self.cumulative = self.selective = self.protocol_errors = 0
        self.max_outstanding = self.max_window = self.stalls = 0
        self.area = self.changed = self.stalled_ps = self.next_slot = 0
        self.stall_start = None
        self.policy = policy
        self.debug = debug
        self.next_psn = self.first_missing = start_psn
        self.sent = self.received = self.duplicates = 0
        self.out_of_order = self.max_distance = self.distance_sum = 0
        self.buffered = set()
        self.mask_chunks = {}
        self.active_counters = set()
        self.near = self.intermediate = self.far = self.old = 0
        self.far_count = self.max_far_count = self.far_resets = 0
        self.acks_generated = self.mask_acks = self.regular_acks = self.requests = 0
        self.acks_received = self.requests_received = self.acks_dropped = 0
        self.last_ack = None
        self.pending_acks = []
        self.resend_cursor = None
        self.retransmitted = self.timeouts = self.retry_count = 0
        self.timer_deadline = None
        self.timer_queued = self.send_queued = False
        self.last_duplicate_ack = None
        self.error = None
        self.nak_pending = ""
        # Message layer. workload stays None for a raw PSN stream.
        self.workload = None
        self.packet_size = self.tail_size = 0
        self.packets_per_message = 1
        self.unique_bytes = self.busy_ps = 0
        self.progress_path = 0
        self.awaiting = {}  # READ / atomic PSNs without a response, in PSN order.
        self.atomic_slots = {}  # PSN -> atomic table index.
        self.peer_ack = start_psn - 1
        self.send_cqes = []  # (message number, status)
        self.completed_sends = 0
        self.response_count = 0
        self.local_far_count = self.local_requests = 0
        # Receive side.
        self.arrived = {}  # Out of order message packets by PSN.
        self.msn = 0
        self.recv_cqes = []  # (RSN, time)
        self.reposted = 0
        self.rnr_drops = 0
        self.atomic_table = {}  # index -> (PSN, result)
        self.memory = self.atomics_executed = 0
        self.pending_responses = []
        self.bad_rkey_message = -1

    @property
    def ack_psn(self):
        """Highest contiguous DATA PSN received by this Target."""
        return self.first_missing - 1

    @property
    def last_acked_psn(self):
        """Primary direction. Duplex devices keep distinct TX and RX boundaries."""
        return self.last_ack_psn if self.is_initiator else self.ack_psn

    @property
    def min_boundary(self):
        return self.first_missing + self.policy.minimum

    @property
    def max_boundary(self):
        return self.first_missing + self.policy.maximum

    @property
    def ignored_retr_requests(self):
        return self.duplicate_retr_requests + self.stale_retr_requests + self.future_retr_requests

    @property
    def window(self):
        return self.next_psn - (self.last_ack_psn + 1)

    def has_resend(self):
        """Advance the rollback cursor to the next PSN that is still unacknowledged."""
        if self.resend_cursor is None:
            return False
        self.resend_cursor = max(self.resend_cursor, self.last_ack_psn + 1)
        while self.resend_cursor < self.next_psn:
            if self.resend_cursor in self.outstanding:
                return True
            self.resend_cursor += 1
        self.resend_cursor = None
        return False

    def window_open(self):
        return not self.policy.psn_window or self.window < self.policy.psn_window

    def can_send(self, count):
        if self.error:
            return False
        if self.has_resend():
            return True
        if not (self.sent < count and len(self.outstanding) < self.limit and self.window_open()):
            return False
        if self.workload and self.workload.by_offset[self.sent].op in ATOMICS:
            return len(self.atomic_slots) < self.policy.max_rd_atomic
        return True

    def wire_retr_id(self):
        bits = self.policy.retr_id_bits
        return self.current_retr_id % (1 << bits) if bits else self.current_retr_id

    def make_packet(self, psn):
        offset = psn - self.start_psn
        if not self.workload:
            number, index = divmod(offset, self.packets_per_message)
            last = index == self.packets_per_message - 1
            return DataPacket(wire(psn), self.wire_retr_id(), msg=number, last=last,
                              size_bytes=self.tail_size if last else self.packet_size)
        message = self.workload.by_offset[offset]
        last = offset == message.last
        size = self.tail_size if last else self.packet_size
        if message.op in ATOMICS:
            size = min(self.packet_size, 8)
        return DataPacket(wire(psn), self.wire_retr_id(), op=message.op, msg=message.number,
                          size_bytes=size, last=last, rsn=message.rsn,
                          atomic_idx=self.atomic_slots.get(psn, 0))

    def rollback(self):
        """Go back to the first unacknowledged PSN. Selectively ACKed PSNs are skipped."""
        if self.policy.retransmit and self.outstanding:
            self.resend_cursor = self.last_ack_psn + 1

    def account(self, now):
        self.area += (now - self.changed) * len(self.outstanding)
        self.changed = now

    def send(self, now=0):
        if self.has_resend():
            psn = self.resend_cursor
            self.resend_cursor += 1
            self.account(now)
            self.retransmitted += 1
            packet = self.outstanding[psn] = self.make_packet(psn)
            return packet
        if len(self.outstanding) >= self.limit:
            raise RuntimeError("Outstanding limit reached")
        self.account(now)
        if self.is_initiator is None:
            self.is_initiator = True
        psn = self.next_psn
        if self.workload:
            op = self.workload.by_offset[psn - self.start_psn].op
            if op in NEEDS_RESPONSE:
                self.awaiting[psn] = True
            if op in ATOMICS:
                used = set(self.atomic_slots.values())
                self.atomic_slots[psn] = next(i for i in range(len(used) + 1) if i not in used)
        packet = self.make_packet(psn)
        self.sent += 1
        self.next_psn += 1
        self.outstanding[psn] = packet
        self.max_outstanding = max(self.max_outstanding, len(self.outstanding))
        self.max_window = max(self.max_window, self.window)
        return packet

    def reset_far(self):
        if self.far_count:
            self.far_resets += 1
            self.far_count = 0

    def update_far_count(self, distance):
        p = self.policy
        if distance < 0:
            self.old += 1
            return False
        if distance <= p.minimum:
            self.near += 1
            self.reset_far()
        elif distance < p.maximum:
            self.intermediate += 1
        else:
            self.far += 1
            self.far_count += 1
            self.max_far_count = max(self.max_far_count, self.far_count)
        return self.far_count >= p.far_limit

    def chunk_origin(self):
        return self.start_psn if self.policy.chunk_origin_start else 0

    def generate_ack(self, chunk_id=None, request=False, *, retr_id=0, nak="", path=0):
        chunk = self.mask_chunks.get(chunk_id)
        ack = AckPacket(wire(self.ack_psn), retr_id, mask_valid=chunk_id is not None,
                        mask_chunk_id=(chunk_id or 0) % (PSN_MODULO // 64), mask=chunk.bitmap if chunk else 0,
                        retr_req=request, nak=nak, path=path)
        self.advertised = self.ack_psn
        self.pending_acks.append(ack)
        self.acks_generated += 1
        self.mask_acks += ack.mask_valid
        self.regular_acks += not ack.mask_valid
        self.requests += request
        if self.debug:
            print("[ACK]", ack)
        return ack

    def feedback(self, packet, chunk_id, chunk, periodic, request):
        p = self.policy
        requested = ((self.first_missing - self.chunk_origin()) // config.MASK_WIDTH
                     if p.request_ack_chunk else chunk_id)
        if request and not p.request_mask:
            # Ours: the request flag rides on whatever feedback this packet produces.
            requested = chunk_id if periodic else None
        if periodic:
            chunk.triggers += 1
            if self.debug:
                print(f"[MASK] CHUNK={chunk_id} COUNT={chunk.feedback_count} BITMAP={chunk.bitmap:#018x}")
            chunk.feedback_count = 0
            if not p.reset_only_trigger:
                for active in self.active_counters:
                    self.mask_chunks[active].feedback_count = 0
                self.active_counters.clear()
            merge = request and requested == chunk_id and (p.merge_same or not p.request_mask)
            suppress = request and requested != chunk_id and not p.keep_both
            if not merge and not suppress:
                self.generate_ack(chunk_id, retr_id=packet.retr_id, path=packet.path)
        if request:
            self.request_triggers.append((packet.psn, packet.retr_id))
            self.generate_ack(requested, True, retr_id=packet.retr_id, path=packet.path)
            if self.debug:
                print(f"[TARGET] SEND RETR_REQ ID={packet.retr_id} ACK_PSN={self.ack_psn}")
            if p.reset_after_request:
                self.reset_far()

    def receive(self, packet, now=0):
        if self.is_initiator is None:
            self.is_initiator = False
        psn = unwrap(packet.psn, self.first_missing)
        distance = psn - self.first_missing
        self.received += 1
        if self.error:
            return distance
        if self.policy.psn_window and distance >= self.policy.psn_window:
            return self.reject(packet, distance, "invalid request: PSN beyond the receive window")
        if packet.op:
            if packet.op in ATOMICS and packet.atomic_idx >= self.policy.max_rd_atomic:
                return self.reject(packet, distance, "invalid request: atomic table overflow")
            if packet.msg == self.bad_rkey_message:
                return self.reject(packet, distance, "remote access error")
            if distance >= 0 and packet.rsn is not None and self.receiver_not_ready(packet.rsn, now):
                self.rnr_drops += 1  # RUD drops silently, the sender retries.
                return distance
            seen = self.arrived.get(psn)
            if seen and seen.op != packet.op:
                return self.reject(packet, distance, "invalid request: opcode changed on a duplicate")
        chunk_id, bit = divmod(psn - self.chunk_origin(), config.MASK_WIDTH)
        messages_done = self.msn
        chunk = self.mask_chunks.get(chunk_id)
        if chunk is None:
            chunk = self.mask_chunks[chunk_id] = MaskChunk()
        flag = 1 << bit
        duplicate = distance < 0 or bool(chunk.bitmap & flag)
        chunk.bitmap |= flag
        if not duplicate or self.policy.count_duplicates:
            chunk.feedback_count += 1
            if not self.policy.reset_only_trigger:
                self.active_counters.add(chunk_id)
        request = self.update_far_count(distance)
        if self.debug:
            print(f"[TARGET] PSN={psn} ID={packet.retr_id} LAST_ACKED={self.ack_psn} DIST={distance} FAR_COUNT={self.far_count}")
        if not duplicate:
            self.unique_bytes += packet.size_bytes
        if packet.op and not duplicate:
            self.arrived[psn] = packet
        if packet.op == "read":
            self.pending_responses.append(ResponsePacket(packet.psn, packet.retr_id, size_bytes=packet.size_bytes, path=packet.path))
        elif packet.op in ATOMICS and duplicate:
            # Never execute twice: answer from the table, or stay silent until it runs.
            entry = self.atomic_table.get(packet.atomic_idx)
            if entry and entry[0] == psn:
                self.pending_responses.append(
                    ResponsePacket(packet.psn, packet.retr_id, entry[1], path=packet.path))
        if duplicate:
            self.duplicates += 1
        elif distance > 0:
            self.buffered.add(psn)
            self.out_of_order += 1
            self.distance_sum += distance
            self.max_distance = max(self.max_distance, distance)
        else:
            self.progress_path = packet.path
            self.progress_retr_id = packet.retr_id
            self.deliver(self.first_missing, now)
            self.first_missing += 1
            while self.first_missing in self.buffered:
                self.buffered.remove(self.first_missing)
                self.deliver(self.first_missing, now)
                self.first_missing += 1
        periodic = chunk.feedback_count >= self.policy.mask_limit
        if periodic or request:
            self.feedback(packet, chunk_id, chunk, periodic, request)
        if self.ack_psn - self.advertised >= self.policy.ack_every:
            self.generate_ack(retr_id=packet.retr_id, path=packet.path)
        elif duplicate and self.policy.retransmit and not self.pending_acks:
            # The sender resends because it missed an ACK: advertise progress again.
            interval = self.policy.duplicate_ack_ns * 1000
            if self.last_duplicate_ack is None or now - self.last_duplicate_ack >= interval:
                self.last_duplicate_ack = now
                self.generate_ack(retr_id=packet.retr_id, path=packet.path)
        # AckReq and a completed message each force an ACK.
        if not self.pending_acks and (self.msn != messages_done
                                      or (packet.ack_req and self.policy.ack_request)):
            self.generate_ack(retr_id=packet.retr_id, path=packet.path)
        return distance

    def reject(self, packet, distance, reason):
        self.error = reason
        self.generate_ack(retr_id=packet.retr_id, nak=reason, path=packet.path)
        return distance

    def receiver_not_ready(self, rsn, now):
        if not self.policy.rq_depth:
            return False
        delay = self.policy.rq_repost_ns * 1000
        while self.reposted < len(self.recv_cqes) and self.recv_cqes[self.reposted][1] + delay <= now:
            self.reposted += 1
        return rsn >= self.policy.rq_depth + self.reposted

    def deliver(self, psn, now):
        """In order processing: atomics execute here and messages complete here."""
        packet = self.arrived.pop(psn, None)
        if packet is None:
            return
        if packet.op in ATOMICS:
            old = self.memory
            self.memory = old + 1 if packet.op == "atomic_fadd" else packet.msg
            self.atomics_executed += 1
            self.atomic_table[packet.atomic_idx] = (psn, old)
            self.pending_responses.append(ResponsePacket(packet.psn, packet.retr_id, old, path=packet.path))
        if packet.last:
            self.msn += 1
            if packet.op in CONSUMES_RQ:
                self.recv_cqes.append((packet.rsn, now))

    def receive_ack(self, ack, now=0):
        self.last_ack = ack
        self.acks_received += 1
        self.account(now)
        if self.is_initiator is None:
            self.is_initiator = True
        if self.error:
            return
        if ack.nak:
            self.error = ack.nak
            return
        ignored = (ack.retr_req and not self.policy.process_ack_on_ignored_request
                   and self.request_status(ack.retr_id) != "accepted")
        if not ignored:
            self.process_cumulative_ack(ack)
        if ack.mask_valid and (not ignored or self.policy.ignored_keeps_mask):
            self.process_mask(ack)
        self.complete_sends()
        if ack.retr_req:
            return self.process_retr_request(ack)

    def receive_response(self, response, now=0):
        """A response is the only thing that retires a READ or atomic PSN."""
        if self.error:
            return
        self.account(now)
        psn = unwrap(response.psn, self.last_ack_psn + 1)
        if psn not in self.awaiting:
            return
        del self.awaiting[psn]
        self.atomic_slots.pop(psn, None)
        self.outstanding.pop(psn, None)
        self.response_count += 1
        self.advance_cumulative()
        self.complete_sends()
        # Local hole detection: a response far ahead of the oldest unanswered request.
        if response.retr_id != self.wire_retr_id() or not self.awaiting:
            return
        distance = psn - next(iter(self.awaiting))
        if distance >= self.policy.maximum:
            self.local_far_count += 1
        elif distance <= self.policy.minimum:
            self.local_far_count = 0
        if self.local_far_count >= self.policy.far_limit and self.policy.retransmit:
            self.local_far_count = 0
            self.local_requests += 1
            self.current_retr_id += 1
            self.rollback()

    def advance_cumulative(self):
        """Move the boundary to what the Target acknowledged, stopping before a missing response."""
        limit = self.peer_ack
        if self.awaiting:
            limit = min(limit, next(iter(self.awaiting)) - 1)
        for psn in range(self.last_ack_psn + 1, limit + 1):
            if self.outstanding.pop(psn, None) is not None:
                self.cumulative += 1
        self.last_ack_psn = max(self.last_ack_psn, limit)
        if self.workload:
            # Selective ACKs can close the gap in front of the boundary.
            while self.last_ack_psn + 1 < self.next_psn and self.last_ack_psn + 1 not in self.outstanding:
                self.last_ack_psn += 1

    def complete_sends(self):
        if not self.workload:
            return
        messages = self.workload.messages
        while (self.completed_sends < len(messages)
               and self.start_psn + messages[self.completed_sends].last <= self.last_ack_psn):
            self.send_cqes.append((messages[self.completed_sends].number, "success"))
            self.completed_sends += 1

    def flush(self):
        """QP error: the oldest unfinished WR reports the error, the rest are flushed."""
        if self.workload:
            status = self.error
            for message in self.workload.messages[self.completed_sends:]:
                self.send_cqes.append((message.number, status))
                status = "flushed"
        self.outstanding.clear()
        self.awaiting.clear()
        self.atomic_slots.clear()
        self.resend_cursor = self.timer_deadline = None

    def process_cumulative_ack(self, ack):
        ack_psn = unwrap(ack.ack_psn, self.last_ack_psn)
        if not self.start_psn - 1 <= ack_psn < self.next_psn:
            self.protocol_errors += 1
        elif ack_psn > self.last_ack_psn:
            if self.awaiting:
                # Retire SEND / WRITE past an unanswered READ, the boundary stays behind it.
                for psn in range(self.last_ack_psn + 1, ack_psn + 1):
                    if psn not in self.awaiting and self.outstanding.pop(psn, None) is not None:
                        self.cumulative += 1
            self.peer_ack = max(self.peer_ack, ack_psn)
            self.advance_cumulative()

    def process_mask(self, ack):
        origin = self.chunk_origin()
        base = unwrap(origin + ack.mask_chunk_id * 64, self.last_ack_psn + 1)
        base = origin + (base - origin) // 64 * 64
        bits = ack.mask
        if bits and (base + bits.bit_length() > self.next_psn or
                     base + (bits & -bits).bit_length() - 1 < self.start_psn):
            self.protocol_errors += 1
        first_unacked = self.last_ack_psn + 1
        if base + 64 <= first_unacked:
            return
        bits &= ~((1 << max(0, first_unacked - base)) - 1)
        while bits:
            bit = bits & -bits
            psn = base + bit.bit_length() - 1
            if psn not in self.awaiting and self.outstanding.pop(psn, None) is not None:
                self.selective += 1
            bits ^= bit
        if self.workload:
            self.advance_cumulative()

    def request_status(self, retr_id):
        if self.policy.retr_id_bits:
            # A short wrapping ID only tells "current" from "not current".
            if retr_id == self.wire_retr_id():
                return "accepted"
            return "duplicate" if retr_id == self.last_processed_retr_id else "stale"
        if retr_id == self.last_processed_retr_id:
            return "duplicate"
        if retr_id < self.current_retr_id:
            return "stale"
        if retr_id > self.current_retr_id:
            return "future"
        return "accepted"

    def process_retr_request(self, ack):
        if not ack.retr_req:
            return
        self.requests_received += 1
        status = self.request_status(ack.retr_id)
        if status == "accepted":
            self.last_processed_retr_id = ack.retr_id
            self.current_retr_id += 1
            self.generation_transitions += 1
            if self.debug:
                print(f"[INITIATOR] ACCEPT RETR_REQ ID={ack.retr_id}")
                print(f"[INITIATOR] GENERATION CHANGE {ack.retr_id} -> {self.current_retr_id}")
            self.accepted_requests.append(ack)
            self.start_retransmission_processing()
        else:
            if status == "duplicate":
                self.duplicate_retr_requests += 1
            elif status == "stale":
                self.stale_retr_requests += 1
            else:
                self.future_retr_requests += 1
            if self.debug:
                print(f"[INITIATOR] IGNORE RETR_REQ ID={ack.retr_id} ({status})")
        return status

    def start_retransmission_processing(self):
        self.valid_retr_requests += 1
        self.rollback()
        if self.debug:
            self.outstanding_snapshots.append(tuple(self.outstanding))
