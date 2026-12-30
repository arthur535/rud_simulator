from dataclasses import dataclass, field

PSN_MODULO = 1 << 24


def wire(psn):
    """PSN as carried on the wire (24 bits). -1 stays the "nothing yet" marker."""
    return psn % PSN_MODULO if psn >= PSN_MODULO else psn


def unwrap(value, reference):
    """Rebuild the unbounded PSN closest to reference from its 24-bit wire value."""
    half = PSN_MODULO // 2
    return reference + (value - reference + half) % PSN_MODULO - half


@dataclass(frozen=True)
class DataPacket:
    psn: int
    retr_id: int = 0
    # Extra fields do not take part in equality.
    ack_req: bool = field(default=False, compare=False)
    path: int = field(default=0, compare=False)
    size_bytes: int = field(default=0, compare=False)
    op: str = field(default="", compare=False)  # "" is a raw PSN without a message layer.
    msg: int = field(default=0, compare=False)
    last: bool = field(default=False, compare=False)
    rsn: object = field(default=None, compare=False)
    atomic_idx: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ResponsePacket:
    """READ data or an atomic result, sent from the Target back to the Initiator."""

    psn: int
    retr_id: int = 0
    value: int = 0
    size_bytes: int = field(default=0, compare=False)
    path: int = field(default=0, compare=False)


Packet = DataPacket  # Existing scripts use Packet(psn).


@dataclass(frozen=True)
class AckPacket:
    """ACK_PSN acknowledges every sent PSN through this value, inclusive."""

    ack_psn: int
    retr_id: int = 0
    mask_valid: bool = False
    mask_chunk_id: int = 0
    mask: int = 0
    retr_req: bool = False
    nak: str = field(default="", compare=False)  # Fatal error reported by the Target.
    path: int = field(default=0, compare=False)

    def __post_init__(self):
        if not 0 <= self.mask < 1 << 64:
            raise ValueError("MASK must fit in 64 bits")
