# Defaults follow the kiwi board: RUD_MASK_BYTES_MAX = 8, so a 1024 PSN MASK window,
# 960 outstanding, and the C-model reset values derived from them. MTU 4096.

# General
PACKET_COUNT = 2048
RX_PACKET_COUNT = 0  # Device 2 returns ACKs only. None enables mirrored DATA.
PACKET_SIZE_BYTES = 4096
START_PSN = 0
RANDOM_SEED = 42

# Initiator
OUTSTANDING_LIMIT = 960

# Target
MIN_DISTANCE = 510
MAX_DISTANCE = 512
FAR_COUNT_LIMIT = 1
MASK_FEEDBACK_LIMIT = 16
MASK_WIDTH = 64
ACK_EVERY_N_PACKETS = 128

# Network
# "tb": like the testbench, each path has one fixed delay for DATA and ACKs.
# "random": every packet draws its own delay from the MIN..MAX values below.
DELAY_MODEL = "tb"
MAX_PATH_DELAY_NS = 0  # tb only. 0 picks it as the tests do, at most 5000.
REORDERING = True  # Off: tb has no delay, random uses a fixed MIN.
LINK_SPEED_GBPS = 400
DATA_MIN_DELAY_NS = 50
DATA_MAX_DELAY_NS = 5050
ACK_MIN_DELAY_NS = 50
ACK_MAX_DELAY_NS = 5050
DATA_DROP_RATE = 0.0
ACK_DROP_RATE = 0.0

# Simulation
CAPTURE_PACKETS = False  # headless default
VISUALIZATION = False
DEBUG_LOGGING = False
SAVE_EVENT_HISTORY = False
EVENT_LIMIT = None
EVENT_START = 0
EVENT_STOP = 2000
ANIMATION_SPEED = 1.0

# Retransmission
RETRANSMISSION = True  # Resend unacknowledged PSNs on RETR_REQ or retry timeout.
RETRY_TIMEOUT_NS = 131000  # 0 disables the retry timer.
RETRY_LIMIT = 7  # Timeouts without progress before QP error. 8 means infinite.
PSN_WINDOW = 960  # Maximum NEXT_PSN - first unacknowledged PSN. 0 disables.
DUPLICATE_ACK_INTERVAL_NS = 8000  # Rate limit for re-ACKing old duplicates.

ACK_REQUEST = True  # Sender asks for an ACK on the last packet it can send now.
IDLE_ACK_FLUSH = False  # Simulator aid: Target advertises progress when traffic stops.

# Differences from our C-model (see the "ours" profile)
REQUEST_CARRIES_MASK = False
CHUNK_ORIGIN_START_PSN = True
RETR_ID_BITS = 4  # 0 is unbounded, ours is 4.
IGNORED_REQUEST_KEEPS_MASK = True

# Messages. "raw" is a bare PSN stream without completions.
OPCODE = "raw"  # raw, send, send_imm, write, write_imm, read, atomic_fadd, atomic_cswap, mix
MESSAGE_PACKETS = 4
RQ_DEPTH = 0  # Posted receive WRs. 0 is unlimited.
RQ_REPOST_NS = 0  # Delay before the application reposts a consumed receive WR.
MAX_RD_ATOMIC = 16  # Atomic response table size.
BAD_RKEY_MESSAGE = -1  # Message number that carries a wrong rkey. -1 is none.

# Multipath
PATHS = 0  # 0 is picked as the tests do (tb), or 1 (random).
BYTES_PER_PATH = 0  # 0 is picked as the tests do (tb), or 4096 (random).
PATH_SKEW_NS = 0  # Path N adds N times this delay.

# Named settings bundles. The defaults above match our kiwi board.
# "classic" is the simulator's original small-threshold setup.
PROFILES = {
    "classic": dict(
        DELAY_MODEL="random",
        PATHS=1,
        BYTES_PER_PATH=4096,
        PACKET_SIZE_BYTES=256,
        OUTSTANDING_LIMIT=128,
        MIN_DISTANCE=10,
        MAX_DISTANCE=45,
        FAR_COUNT_LIMIT=4,
        MASK_FEEDBACK_LIMIT=16,
        ACK_EVERY_N_PACKETS=1,
        PSN_WINDOW=1920,
        RETRY_TIMEOUT_NS=100000,
        REQUEST_CARRIES_MASK=True,
        CHUNK_ORIGIN_START_PSN=False,
        RETR_ID_BITS=0,
        IGNORED_REQUEST_KEEPS_MASK=False,
        PROCESS_ACK_ON_IGNORED_REQUEST=True,
        IDLE_ACK_FLUSH=True,
    ),
}

# Temporary protocol choices
PROCESS_ACK_ON_IGNORED_REQUEST = False
RESET_AFTER_REQUEST = True
REQUEST_ACK_CHUNK = True
COUNT_DUPLICATES = True
RESET_ONLY_TRIGGERING_CHUNK = True
MERGE_SAME_CHUNK = True
KEEP_BOTH_CHUNKS = True
