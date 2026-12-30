"""Work requests on top of the PSN stream: which message each PSN belongs to."""
from dataclasses import dataclass
from random import Random

OPCODES = ("send", "send_imm", "write", "write_imm", "read", "atomic_fadd", "atomic_cswap")
CONSUMES_RQ = ("send", "send_imm", "write_imm")
NEEDS_RESPONSE = ("read", "atomic_fadd", "atomic_cswap")
ATOMICS = ("atomic_fadd", "atomic_cswap")


@dataclass(frozen=True)
class Message:
    number: int
    first: int  # PSN offset from the start PSN
    packets: int
    op: str
    rsn: object  # Receive WR sequence number, None when no RQ WR is consumed.

    @property
    def last(self):
        return self.first + self.packets - 1


class Workload:
    """Build by message count, or by packet budget for legacy experiments."""

    def __init__(self, count, packets, opcode, seed=0, *, message_count=None):
        if opcode != "mix" and opcode not in OPCODES:
            raise ValueError(f"OPCODE must be raw, mix or one of {', '.join(OPCODES)}")
        if type(packets) is not int or packets < 1:
            raise ValueError("MESSAGE_PACKETS must be a positive integer")
        random = Random(seed)
        self.messages, self.by_offset = [], []
        offset = rsn = 0
        while (offset < count if message_count is None else len(self.messages) < message_count):
            op = random.choice(OPCODES) if opcode == "mix" else opcode
            size = 1 if op in ATOMICS else packets
            if message_count is None:
                size = min(size, count - offset)
            consumes = op in CONSUMES_RQ
            message = Message(len(self.messages), offset, size, op, rsn if consumes else None)
            rsn += consumes
            self.messages.append(message)
            self.by_offset.extend([message] * size)
            offset += size
