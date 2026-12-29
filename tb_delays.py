"""Path delays as the RDMA testbench builds them.

Port of custom_attr::build_path_delays (tests_universal/src/utility/custom_attr.cpp)
with its default arguments. The testbench channel model then gives every packet of a
path, DATA and ACK alike, that path's one fixed delay. A nonzero paths,
bytes_per_path or max_delay replaces the testbench's own choice.
"""

TB_BYTES_PER_NS = 64
TB_MIN_NS_PER_PACKET = 16
TB_CHUNK_BYTES = 256
TB_PATHS_LIMIT = 1023
TB_MAX_DELAY_NS = 5000


def build(rng, packets, size, timeout_ns, paths=0, bytes_per_path=0, max_delay=0):
    """Return (delay per path in ns, bytes per path)."""
    packets = max(2, packets)
    chunks = max(1, (size + TB_CHUNK_BYTES - 1) // TB_CHUNK_BYTES)
    if bytes_per_path:
        per_visit = max(1, -(-bytes_per_path // size))
    else:
        visits = rng.randint(2, max(2, min(packets, TB_PATHS_LIMIT)))
        chosen = max(1, -(-packets // visits))
        chunk_bytes = max(1, (chosen - 1) * chunks * TB_CHUNK_BYTES)
        per_visit = -(-chunk_bytes // TB_CHUNK_BYTES) // chunks + 1
        bytes_per_path = per_visit * size  # The selector here counts whole packets.
    if not paths:
        fewest = min(max(-(-packets // per_visit), 2), TB_PATHS_LIMIT)
        paths = rng.randint(fewest, min(TB_PATHS_LIMIT, fewest * 2))
    if not max_delay:
        timeout = min(timeout_ns or 40000, 4096 << 8)
        packet_ns = max(TB_MIN_NS_PER_PACKET, -(-size // TB_BYTES_PER_NS))
        depth = rng.randint(4, max(4, packets // 2))
        max_delay = max(1, min(TB_MAX_DELAY_NS, timeout // 8, depth * packet_ns))
        max_delay = max(max_delay, min(4 * packet_ns, timeout // 8))
    delays = [rng.randint(0, max_delay) for _ in range(paths)]
    if paths >= 2:
        delays[0], delays[1] = max_delay, 0
    return delays, bytes_per_path
