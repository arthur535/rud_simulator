"""Optional full-run packet trace, independent of the event history range."""
import json
import re
from datetime import datetime
from pathlib import Path

from packet import AckPacket, ResponsePacket

CAPTURE_DIR = Path(__file__).parent / "captures"


class Capture:
    def __init__(self, parameters=None):
        self.parameters = parameters or {}
        self.rows = []
        self.pending = {}

    def send(self, direction, packet, now, due, trigger_psn=None, retry=False):
        if isinstance(packet, AckPacket):
            fields = ["ACK", str(packet.ack_psn), packet.mask_chunk_id if packet.mask_valid else None,
                      f"{packet.mask:016x}" if packet.mask_valid else None, packet.retr_req]
        else:
            kind = "RESP" if isinstance(packet, ResponsePacket) else "DATA"
            fields = [kind, str(packet.psn), None, None, False]
        # Send index, direction, send/due ps, actual arrival event, packet fields.
        row = [len(self.rows) + 1, direction, now, due, None, *fields, str(packet.retr_id)]
        row.extend([str(trigger_psn) if trigger_psn is not None else None, None,
                    packet.path, getattr(packet, "msg", None), getattr(packet, "size_bytes", None), retry])
        self.rows.append(row)
        if due is not None:
            self.pending[id(packet)] = row

    def arrive(self, packet, event, outcome=None):
        row = self.pending.pop(id(packet))
        row[4] = event
        if outcome:
            row[12] = outcome

    def save(self, sim, folder=None):
        folder = Path(folder) if folder else CAPTURE_DIR
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / datetime.now().strftime("rud-%Y%m%d-%H%M%S-%f.html")
        template = Path(__file__).with_name("trace.html").read_text()
        title = f"{sim.status} · Seed {sim.seed} · {len(self.rows):,} packets · reordering {'on' if sim.reordering else 'off'}"
        if not sim.channels["RX"][3]:
            title += " · Device 1 (Initiator) → Device 2 (Target)"
        parameters = dict(self.parameters)
        for name, (_, _, net, count) in sim.channels.items():
            parameters[name + "_ORIGINAL_DATA"] = count
            parameters[name + "_DATA_PATH_NS"] = net.path_delays
            parameters[name + "_ACK_PATH_NS"] = sim.ack_paths[name].path_delays
        before, after = template.split("TRACE_ROWS")
        before = (before.replace("TRACE_TITLE", title)
                  .replace("TRACE_STATS", json.dumps(sim.traffic_stats()))
                  .replace("TRACE_PARAMETERS", json.dumps(parameters).replace("<", r"\u003c")))
        after = after.replace("TRACE_END", str(sim.time_ps)).replace("TRACE_ORIGIN", str(sim.a.chunk_origin()))
        with path.open("w", encoding="utf8") as out:
            out.write(before)
            out.write(json.dumps(self.rows, separators=(",", ":")))
            out.write(after)
        return path.resolve()


def clean_captures():
    pattern = re.compile(r"rud-[0-9]{8}-[0-9]{6}-[0-9]{6}(_scroll)?\.html")
    removed = 0
    for path in CAPTURE_DIR.glob("rud-*.html"):
        if pattern.fullmatch(path.name) and path.is_file():
            path.unlink()
            removed += 1
    print(f"Removed {removed} run captures.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--clean", action="store_true", help="Remove timestamped run captures")
    if parser.parse_args().clean:
        clean_captures()
