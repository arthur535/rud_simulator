import argparse

import config
from simulator import Simulator


def summary(sim):
    lines = [f"{sim.status}    {sim.events:,} events    simulated {sim.time_ps/1000:,.3f} ns"
             f"    execution {sim.elapsed:.4f} s    {sim.events/max(sim.elapsed, 1e-12):,.0f} events/s"]
    if sim.channels["RX"][3] == 0:
        lines.append("Device 1 (Initiator)   ---> DATA --->   Device 2 (Target)     |     ACK / MASK returns to Device 1")
    total = data_loss = ack_loss = 0
    for name, (a, b, net, count) in sim.channels.items():
        total += a.sent
        data_loss += net.dropped
        ack_loss += b.acks_dropped
        if not count and not a.protocol_errors:
            continue
        area = a.area + (sim.time_ps - a.changed) * len(a.outstanding)
        avg = area / sim.time_ps if sim.time_ps else len(a.outstanding)
        stall = a.stalled_ps + (sim.time_ps - a.stall_start if a.stall_start is not None else 0)
        unique = b.received - b.duplicates
        duration = max(sim.time_ps, a.next_slot, 1)
        goodput = unique * sim.size * 8000 / duration
        utilization = 100 * a.sent * sim.packet_ps / duration
        lines.extend([
            f"{name}  sent {a.sent:,}/{count:,}   NEXT_PSN {a.next_psn}   LAST_ACKED_PSN {a.last_ack_psn}"
            f"   outstanding now/max/avg {len(a.outstanding)}/{a.max_outstanding}/{avg:.2f}   window {a.window}/{a.max_window}",
            f"    stalls {a.stalls} ({stall/1000:,.2f} ns)   ACKs in {a.acks_received}   cumulative {a.cumulative}"
            f"   selective {a.selective}   requests in {a.requests_received}   errors {a.protocol_errors}",
            f"    retrID {a.current_retr_id}   last processed {a.last_processed_retr_id}"
            f"   valid {a.valid_retr_requests}   duplicate {a.duplicate_retr_requests}"
            f"   stale {a.stale_retr_requests}   future {a.future_retr_requests}   transitions {a.generation_transitions}",
            f"    target RX {b.received}   unique {unique}   LAST_ACKED_PSN {b.ack_psn}   max distance {b.max_distance}"
            f"   FAR inc/reset {b.far}/{b.far_resets}   MASK {b.mask_acks}   requests {b.requests}",
            f"    near through {b.min_boundary}   far from {b.max_boundary}   FAR_COUNT {b.far_count}",
            f"    regular ACKs {b.regular_acks}   total ACKs {b.acks_generated}   goodput {goodput:.3f} Gbps"
            f"   utilization {utilization:.2f}%   out of order {b.out_of_order}   duplicates {b.duplicates}",
        ])
    lines.append(f"Network   drops DATA {data_loss} / ACK {ack_loss}   latency avg/max "
                 f"{sim.latency_sum/max(sim.delivered,1)/1000:.2f}/{sim.max_latency/1000:.2f} ns"
                 f"   {total/max(sim.elapsed,1e-12):,.0f} DATA/s")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="RUD packet simulator")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true")
    mode.add_argument("--visualize", action="store_true")
    mode.add_argument("--ui", action="store_true")
    mode.add_argument("--web", action="store_true", help="Start the local browser dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Print the dashboard URL without opening it")
    parser.add_argument("--count", type=int, default=config.PACKET_COUNT)
    parser.add_argument("--rx-count", type=int, default=config.RX_PACKET_COUNT)
    parser.add_argument("--begin", type=int, default=config.EVENT_START)
    parser.add_argument("--end", type=int, default=config.EVENT_STOP)
    parser.add_argument("--outstanding-limit", type=int, default=config.OUTSTANDING_LIMIT)
    parser.add_argument("--reordering", action=argparse.BooleanOptionalAction, default=config.REORDERING)
    parser.add_argument("--capture", action=argparse.BooleanOptionalAction, default=None)
    args = parser.parse_args()
    if args.web:
        from browser_ui import serve
        try:
            serve(args, summary)
        except (OSError, OverflowError, ValueError) as error:
            parser.error(str(error))
        return
    if args.ui or args.visualize or (config.VISUALIZATION and not args.headless):
        import matplotlib.pyplot as plt
        from visualization import Dashboard
        dashboard = Dashboard(args, summary)
        plt.show()
        return
    if args.capture is None:
        args.capture = config.CAPTURE_PACKETS
    try:
        sim = Simulator(**{k: v for k, v in vars(args).items()
                           if k not in ("ui", "visualize", "headless", "web", "port", "no_browser")})
    except ValueError as error:
        parser.error(str(error))
    sim.run()
    print(summary(sim))
    if sim.capture:
        print("Packet capture", sim.capture.save(sim))


if __name__ == "__main__":
    main()
