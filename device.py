from dataclasses import dataclass

import config
from packet import AckPacket, DataPacket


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

    def __post_init__(self):
        if any(type(n) is not int for n in (self.minimum, self.maximum, self.far_limit,
                                            self.mask_limit, self.ack_every)) or self.ack_every < 1:
            raise ValueError("Use integer thresholds and a positive ACK interval")
        if not 0 <= self.minimum < self.maximum or min(self.far_limit, self.mask_limit) < 1:
            raise ValueError("Invalid distance thresholds or feedback limits")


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

    def can_send(self, count):
        return self.sent < count and len(self.outstanding) < self.limit

    def account(self, now):
        self.area += (now - self.changed) * len(self.outstanding)
        self.changed = now

    def send(self, now=0):
        if len(self.outstanding) >= self.limit:
            raise RuntimeError("Outstanding limit reached")
        self.account(now)
        if self.is_initiator is None:
            self.is_initiator = True
        packet = DataPacket(self.next_psn, self.current_retr_id)
        self.sent += 1
        self.next_psn += 1
        self.outstanding[packet.psn] = packet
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

    def generate_ack(self, chunk_id=None, request=False, *, retr_id=0):
        chunk = self.mask_chunks.get(chunk_id)
        ack = AckPacket(self.ack_psn, retr_id, mask_valid=chunk_id is not None,
                        mask_chunk_id=chunk_id or 0, mask=chunk.bitmap if chunk else 0,
                        retr_req=request)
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
        requested = self.first_missing // config.MASK_WIDTH if p.request_ack_chunk else chunk_id
        if periodic:
            chunk.triggers += 1
            if self.debug:
                print(f"[MASK] CHUNK={chunk_id} COUNT={chunk.feedback_count} BITMAP={chunk.bitmap:#018x}")
            chunk.feedback_count = 0
            if not p.reset_only_trigger:
                for active in self.active_counters:
                    self.mask_chunks[active].feedback_count = 0
                self.active_counters.clear()
            merge = request and requested == chunk_id and p.merge_same
            suppress = request and requested != chunk_id and not p.keep_both
            if not merge and not suppress:
                self.generate_ack(chunk_id, retr_id=packet.retr_id)
        if request:
            self.request_triggers.append((packet.psn, packet.retr_id))
            self.generate_ack(requested, True, retr_id=packet.retr_id)
            if self.debug:
                print(f"[TARGET] SEND RETR_REQ ID={packet.retr_id} ACK_PSN={self.ack_psn}")
            if p.reset_after_request:
                self.reset_far()

    def receive(self, packet):
        if self.is_initiator is None:
            self.is_initiator = False
        psn = packet.psn
        distance = psn - self.first_missing
        self.received += 1
        chunk_id, bit = divmod(psn, config.MASK_WIDTH)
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
        if duplicate:
            self.duplicates += 1
        elif distance > 0:
            self.buffered.add(psn)
            self.out_of_order += 1
            self.distance_sum += distance
            self.max_distance = max(self.max_distance, distance)
        else:
            self.progress_retr_id = packet.retr_id
            self.first_missing += 1
            while self.first_missing in self.buffered:
                self.buffered.remove(self.first_missing)
                self.first_missing += 1
        periodic = chunk.feedback_count >= self.policy.mask_limit
        if periodic or request:
            self.feedback(packet, chunk_id, chunk, periodic, request)
        if self.ack_psn - self.advertised >= self.policy.ack_every:
            self.generate_ack(retr_id=packet.retr_id)
        return distance

    def receive_ack(self, ack, now=0):
        self.last_ack = ack
        self.acks_received += 1
        self.account(now)
        if self.is_initiator is None:
            self.is_initiator = True
        if (ack.retr_req and not self.policy.process_ack_on_ignored_request
                and self.request_status(ack.retr_id) != "accepted"):
            return self.process_retr_request(ack)
        self.process_cumulative_ack(ack)
        if ack.mask_valid:
            self.process_mask(ack)
        if ack.retr_req:
            return self.process_retr_request(ack)

    def process_cumulative_ack(self, ack):
        if not self.start_psn - 1 <= ack.ack_psn < self.next_psn:
            self.protocol_errors += 1
        elif ack.ack_psn > self.last_ack_psn:
            for psn in range(self.last_ack_psn + 1, ack.ack_psn + 1):
                if self.outstanding.pop(psn, None) is not None:
                    self.cumulative += 1
            self.last_ack_psn = ack.ack_psn

    def process_mask(self, ack):
        base = ack.mask_chunk_id * 64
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
            if self.outstanding.pop(psn, None) is not None:
                self.selective += 1
            bits ^= bit

    def request_status(self, retr_id):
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
        """Record acceptance only. No packet selection, retry or timer."""
        self.valid_retr_requests += 1
        if self.debug:
            self.outstanding_snapshots.append(tuple(self.outstanding))
