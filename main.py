import argparse

import config
from simulator import LEGACY_FIELDS, POLICY_FIELDS, SIM_FIELDS, from_fields


def summary(sim):
    lines = [f"{sim.status}    Seed {sim.seed}    {sim.events:,} events    simulated {sim.time_ps/1000:,.3f} ns"
             f"    execution {sim.elapsed:.4f} s    {sim.events/max(sim.elapsed, 1e-12):,.0f} events/s"]
    if sim.channels["RX"][3] == 0:
        lines.append("Device 1 (Initiator)   ---> DATA --->   Device 2 (Target)     |     ACK / MASK returns to Device 1")
    stats = sim.traffic_stats()
    lines.append(f"DATA   unique sent {stats['originals']:,}   dropped {stats['data_drops']:,}"
                 f"   total sent {stats['attempts']:,}   retransmissions {stats['retries']:,}")
    if stats["ideal"] is not None:
        lines.append(f"Loss baseline   ideal sends {stats['ideal']:,}   retries for drops {stats['data_drops']:,}"
                     f"   extra sends {stats['extra']:,}")
    for name, (a, b, _, count) in sim.channels.items():
        if not count and not a.protocol_errors:
            continue
        area = a.area + (sim.time_ps - a.changed) * len(a.outstanding)
        avg = area / sim.time_ps if sim.time_ps else len(a.outstanding)
        stall = a.stalled_ps + (sim.time_ps - a.stall_start if a.stall_start is not None else 0)
        unique = b.received - b.duplicates
        duration = max(sim.time_ps, a.next_slot, 1)
        goodput = b.unique_bytes * 8000 / duration
        utilization = 100 * a.busy_ps / duration
        lines.extend([
            f"{name}  messages {sim.message_counts[name]}   sent {a.sent:,}/{count:,}   NEXT_PSN {a.next_psn}   LAST_ACKED_PSN {a.last_ack_psn}"
            f"   outstanding now/max/avg {len(a.outstanding)}/{a.max_outstanding}/{avg:.2f}   window {a.window}/{a.max_window}",
            f"    stalls {a.stalls} ({stall/1000:,.2f} ns)   ACKs in {a.acks_received}   cumulative {a.cumulative}"
            f"   selective {a.selective}   requests in {a.requests_received}   errors {a.protocol_errors}",
            f"    retrID {a.current_retr_id}   last processed {a.last_processed_retr_id}"
            f"   valid {a.valid_retr_requests}   duplicate {a.duplicate_retr_requests}"
            f"   stale {a.stale_retr_requests}   future {a.future_retr_requests}   transitions {a.generation_transitions}",
            f"    target RX {b.received}   unique {unique}   LAST_ACKED_PSN {b.ack_psn}   max distance {b.max_distance}"
            f"   FAR inc/reset {b.far}/{b.far_resets}   MASK {b.mask_acks}   requests {b.requests}",
            f"    retransmitted {a.retransmitted}   timeouts {a.timeouts}   error {a.error or b.error or 'none'}",
            f"    near through {b.min_boundary}   far from {b.max_boundary}   FAR_COUNT {b.far_count}",
            f"    regular ACKs {b.regular_acks}   total ACKs {b.acks_generated}   goodput {goodput:.3f} Gbps"
            f"   utilization {utilization:.2f}%   out of order {b.out_of_order}   duplicates {b.duplicates}",
        ])
    paths = sim.selectors["TX"]
    if sim.opcode != "raw":
        for name, (a, b, _, count) in sim.channels.items():
            if not count:
                continue
            good = sum(status == "success" for _, status in a.send_cqes)
            lines.append(f"{name} messages {sim.opcode}   send CQEs {good}/{len(a.workload.messages)} ok, "
                         f"{len(a.send_cqes) - good} failed   receive CQEs {len(b.recv_cqes)}   RNR drops {b.rnr_drops}"
                         f"   responses {a.response_count}   atomics executed {b.atomics_executed}"
                         f"   local retransmits {a.local_requests}")
    suffix = " …" if paths.paths > 8 else ""
    lines.append(f"Paths {paths.paths}   TX packets {paths.sent[:8]}{suffix}")
    lines.append(f"TX DATA delays (ns) {sim.path_delays['TX'][:8]}{suffix}   "
                 f"return ACK delays (ns) {sim.ack_paths['RX'].path_delays[:8]}{suffix}")
    lines.append(f"Network   total sent {stats['wire_sent']:,}   dropped {stats['wire_drops']:,}"
                 f"   ACKs sent {stats['acks']:,}   ACKs dropped {stats['ack_drops']:,}"
                 f"   RETR_REQ sent {stats['requests_sent']:,}   latency avg/max "
                 f"{sim.latency_sum/max(sim.delivered,1)/1000:.2f}/{sim.max_latency/1000:.2f} ns"
                 f"   {stats['attempts']/max(sim.elapsed,1e-12):,.0f} DATA/s")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="RUD packet simulator")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true")
    mode.add_argument("--web", action="store_true", help="Start the local browser dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Print the dashboard URL without opening it")
    parser.add_argument("--count", type=int, help="Legacy packet budget")
    parser.add_argument("--rx-count", type=int, help="Legacy reverse packet budget")
    parser.add_argument("--message-count", "--messages", type=int)
    parser.add_argument("--rx-message-count", type=int)
    parser.add_argument("--message-size", type=int, help="Message bytes")
    parser.add_argument("--packet-size", type=int, help="Maximum packet bytes")
    parser.add_argument("--paths", type=int)
    parser.add_argument("--begin", type=int, default=config.EVENT_START)
    parser.add_argument("--end", type=int, default=config.EVENT_STOP)
    parser.add_argument("--outstanding-limit", type=int, default=None)
    parser.add_argument("--reordering", action=argparse.BooleanOptionalAction, default=config.REORDERING)
    parser.add_argument("--capture", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--profile", choices=sorted(config.PROFILES), help="Load a settings bundle")
    parser.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                        help="Override any config.py setting, repeatable")
    args = parser.parse_args()
    # Profile and --set values replace config defaults; explicit flags win.
    overrides = dict(config.PROFILES.get(args.profile, {}))
    for item in args.set:
        name, separator, value = item.partition("=")
        if not separator or name not in {**POLICY_FIELDS, **SIM_FIELDS, **LEGACY_FIELDS}:
            parser.error(f"Unknown setting {item}")
        overrides[name] = value
    for arg, key in (("message_count", "MESSAGE_COUNT"), ("rx_message_count", "RX_MESSAGE_COUNT"),
                     ("message_size", "MESSAGE_SIZE_BYTES"), ("packet_size", "PACKET_SIZE_BYTES"),
                     ("paths", "PATHS"), ("outstanding_limit", "OUTSTANDING_LIMIT")):
        if getattr(args, arg) is not None:
            overrides[key] = getattr(args, arg)
    if args.count is not None:
        overrides["PACKET_COUNT"] = args.count
    if args.rx_count is not None:
        overrides["RX_PACKET_COUNT"] = args.rx_count
    if "PACKET_COUNT" in overrides and (args.message_count is not None or args.message_size is not None
                                        or "MESSAGE_COUNT" in overrides):
        parser.error("Choose message settings or a legacy packet budget")
    if args.outstanding_limit is None:
        args.outstanding_limit = overrides.get("OUTSTANDING_LIMIT", config.OUTSTANDING_LIMIT)
    args.overrides = overrides
    if args.web:
        from browser_ui import serve
        try:
            serve(args, summary)
        except (OSError, OverflowError, ValueError) as error:
            parser.error(str(error))
        return
    if args.capture is None:
        args.capture = config.CAPTURE_PACKETS
    fields = {key: getattr(config, key) for key in {**POLICY_FIELDS, **SIM_FIELDS}}
    fields.update(args.overrides)
    try:
        sim = from_fields(fields, begin=args.begin, end=args.end, reordering=args.reordering,
                          capture=args.capture)
    except ValueError as error:
        parser.error(str(error))
    sim.run()
    print(summary(sim))
    if sim.capture:
        print("Packet capture", sim.capture.save(sim))


if __name__ == "__main__":
    main()
