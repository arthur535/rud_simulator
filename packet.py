from dataclasses import dataclass


@dataclass(frozen=True)
class DataPacket:
    psn: int
    retr_id: int = 0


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

    def __post_init__(self):
        if self.retr_req and not self.mask_valid:
            raise ValueError("RETR_REQ requires a valid MASK")
        if not 0 <= self.mask < 1 << 64:
            raise ValueError("MASK must fit in 64 bits")
