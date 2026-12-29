# RUD simulator

## Run in a browser

From the cloned project folder, run `make web`. It starts a local Python
server and opens http://127.0.0.1:8765 in your default browser. Keep
the terminal open. Press Ctrl+C there to shut down the server.
No additional Python packages are required.

1. Edit the traffic, feedback and network fields. Leave reverse DATA
   at 0 for a single Initiator. A blank reverse count mirrors forward DATA.
2. Leave **Capture packets** checked for an HTML trace. For large performance
   runs you can turn it off to save memory. **Debug log** writes to the terminal.
3. Click **Run simulation**. The Python event loop continues in the
   background while the tab is hidden. **Stop** preserves partial results.
4. Review **Full statistics** or click **Open capture** for the scrollable
   analyzer in a new tab. Captures remain on disk in `captures/`.
5. Change settings and run again. **Reset** clears the displayed results
   and keeps the fields available for editing.

One server runs one experiment at a time. Its tabs share the current
run. The browser uses the fast simulation mode. Use `make replay` for
animated playback on the desktop.

To start with 20 packets and four outstanding slots, use
`make web COUNT=20 LIMIT=4`. To choose another port without opening a
browser automatically, use `make web ARGS="--port 8766 --no-browser"`.

## Make commands

Run these from the directory containing this Makefile. Make uses
`.venv/bin/python` in this folder when available and otherwise uses
`python3` from your shell.

```sh
make help
make web
make gui
make replay COUNT=100
make run COUNT=10000 LIMIT=8
make ordered
make reordered
make capture COUNT=500
make open
make inspect COUNT=500 ARGS=--no-reordering
make test
```

`make inspect` runs headlessly and opens the HTML capture on macOS.
`make open` reopens the latest capture without running the simulator.
`make clean` permanently removes all timestamped run HTML files in
`captures/`, including the latest run and scrollable copies.
Move any captures you want to keep outside that folder first.
COUNT sets original DATA volume, RX_COUNT sets reverse DATA volume,
and LIMIT sets the outstanding limit. Use ARGS for extra CLI flags.
Omitted parameters use config.py defaults.

## Running directly with Python

For the desktop GUI, create a local environment once in the project folder.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --ui
```

Edit the fields, then press **Start**. **Stop** ends the active simulation.
**Reset** clears the results and replay while keeping your inputs. Start
again for a fresh run. The UI takes a snapshot of settings at Start.
Enable **Replay** to open the packet viewer after execution, or use
`--visualize` to preselect it. The viewer has separate playback controls.
Set VISUALIZATION in config.py to open the dashboard from VS Code's Run
Python File button. Matplotlib is the only extra UI dependency.

## Headless runs

```sh
python main.py --headless
python main.py --count 10000 --rx-count 0 --outstanding-limit 8 --headless
python -m unittest
```

By default Device 1 (left, Initiator) sends DATA to Device 2 (right,
Target). Device 2 sends only ACK, MASK and RETR_REQ feedback back to
Device 1. RX_PACKET_COUNT = 0 selects this mode. Set it to None to
mirror TX DATA or a positive count for an independent reverse workload. Defaults live in config.py.
For parameter sweeps from this directory use Python directly.

```python
from simulator import Simulator, Policy
from main import summary

for limit in (8, 32, 128):
    sim = Simulator(count=10000, rx_count=0, outstanding_limit=limit,
                    policy=Policy(mask_limit=16, ack_every=1), seed=42)
    sim.run()
    print(summary(sim))
```

## Feedback and flow control

The event heap uses integer picoseconds and insertion order for ties.
DATA starts at time zero. The interval is packet size in bytes times
8000 divided by link speed in Gbps, rounded to picoseconds. Each delivery
uses the delay settings described below. DATA
and ACKs have separate loss probabilities and independent random streams.
ACKs do not consume DATA serialization slots.

Each sender stores outstanding packets by PSN. Only their count gates
new sends. The PSN window is NEXT_PSN minus (LAST_ACKED_PSN + 1). An arriving
ACK retires PSNs up to and including ACK_PSN, then set MASK
bits even if the cumulative boundary was stale. Each packet retires once.
The highest accepted cumulative boundary never decreases. A sender blocked
at its limit resumes on feedback at or after its next serialization slot.

For ordered DATA 0, 1, 2 the classic profile's ACK sequence is 0, 1, 2.
Before the first contiguous reception, START_PSN - 1 (normally -1)
means no cumulative acknowledgment. If DATA 2 arrives before DATA 1,
the cumulative ACK stays at 0 until DATA 1 arrives, then advances to 2.
Bit zero of a MASK chunk represents
64 times the chunk ID. Inspect sim.b.mask_chunks[id].triggers for periodic
TX feedback counts. Distance is measured from the first missing PSN
(ACK_PSN + 1) before processing each arrival.
For the primary DATA path, sim.target.last_acked_psn is the highest
contiguous PSN and sim.initiator.last_acked_psn is the highest accepted ACK_PSN.
For duplex tests, each device keeps its sending boundary in last_ack_psn
and its receiving boundary in ack_psn.

## Transmission generations

DataPacket(psn, retr_id) and AckPacket(ack_psn, retr_id, ...) are immutable.
The second positional argument to AckPacket is now retr_id. Use keywords
for MASK fields. Every immediate ACK echoes the triggering packet's ID.
An idle flush echoes the packet that last advanced the cumulative boundary.

The Target classifies distance from its pre-arrival boundary.

| Distance with classic thresholds | FAR_COUNT |
|---|---|
| Negative | Preserve |
| 0 through 10 | Reset |
| 11 through 44 | Preserve |
| 45 or greater | Increment |

At FAR_COUNT_LIMIT increments (4 in classic, 1 by default) the Target requests
retransmission. By default only distance 512 or greater increments. A single count may
span multiple generations. sim.target.request_triggers records each
(trigger PSN, retrID) pair. Set DEBUG_LOGGING for detailed decisions.

The Initiator starts at retrID 0. It accepts the current ID once and
immediately increments it for subsequent sends. The most recently
processed ID counts as a duplicate, earlier IDs as stale and IDs above
current as future. sim.initiator.accepted_requests stores accepted ACKs.
An accepted request rolls the sender back to the first unacknowledged PSN.
In-flight packets, ACK boundaries and bitmaps stay intact.

Replay labels show PSN/retrID. In the HTML capture, select RETR_REQ and
sort by arrival order to see which request advanced the generation.
Select a row for its triggering PSN. The retrID filter applies to DATA
and ACKs.

**Delays.** DELAY_MODEL tb (default) follows the testbench channel model:
each path gets one fixed delay, its DATA and ACKs keep their order, and packets
reorder only between paths. The path count, bytes per path and largest delay
(at most 5000 ns) are picked as `custom_attr::build_path_delays` picks them,
from the random seed. The MIN/MAX delay settings apply only to DELAY_MODEL
random, which draws a delay for every packet. Not modelled: the latency of the
device pipeline, and the testbench's drop behaviour.

The default run sends 2,048 DATA packets of 4096 bytes each. At 400 Gbps
the serialization interval is 81.92 ns. Path delay differences stay far below
the 512 PSN threshold, so RETR_REQ needs loss. With `--profile classic`
reordering alone triggers it. Run `make inspect` to see a trace.

### Temporary policies

ACK_EVERY_N_PACKETS counts cumulative PSN advancement since the last
generated ACK. A MASK ACK also advertises that progress. When IDLE_ACK_FLUSH
is on and the event queue drains, each Target flushes unadvertised cumulative progress even
below the threshold. Flushes never resend lost feedback.

PROCESS_ACK_ON_IGNORED_REQUEST defaults to False, with
IGNORED_REQUEST_KEEPS_MASK True: an ignored request drops its cumulative ACK
and keeps its MASK, as in the C-model.
RESET_AFTER_REQUEST defaults to True. Duplicates count toward periodic feedback. A request
carries a forced MASK (the chunk containing the first missing PSN) only when
REQUEST_CARRIES_MASK is True, as in the classic profile. Periodic feedback resets only its own counter.
Same-chunk triggers merge, different chunks produce two ACKs.

## Recovery, messages, paths

Every setting below is in config.py. On the command line use
`--set NAME=VALUE` (repeatable), for example
`python main.py --headless --set OPCODE=mix --set DATA_DROP_RATE=0.01`.

**Recovery.** RETRANSMISSION resends from the first unacknowledged PSN and
skips PSNs already acknowledged by MASK. It starts on an accepted RETR_REQ,
on the retry timer (RETRY_TIMEOUT_NS), or on the sender's own detection of a
missing READ or atomic response. RETRY_LIMIT timeouts without progress put
the QP in error. PSNs are 24 bits on the wire and may wrap. PSN_WINDOW limits
the sender, and a Target that sees a PSN beyond it reports an error.

**Extra ACKs.** The sender asks for one on the last packet it can send. A
completed message and a duplicate (rate limited) also cause one.

**Messages.** OPCODE picks send, send_imm, write, write_imm, read,
atomic_fadd, atomic_cswap or mix; raw keeps the bare PSN stream. Messages take
MESSAGE_PACKETS PSNs, atomics one. SEND and immediate opcodes consume a
receive WR (RQ_DEPTH, RQ_REPOST_NS). Without one the packet is dropped
silently and resent. READ and atomic PSNs are retired only by their response.
Atomics run once, in PSN order, and duplicates are answered from a table of
MAX_RD_ATOMIC entries. Completions appear in the statistics.

**Errors.** A bad rkey (BAD_RKEY_MESSAGE), atomic table overflow or a PSN
beyond the window returns a NAK. The first unfinished WR completes with the
error and the rest are flushed. The status is QP_ERROR.

**Paths.** PATHS spreads DATA over several paths, rotating every
BYTES_PER_PATH. PATH_SKEW_NS adds delay per path number. The simulator has
no congestion control or ECN marking.

## Defaults and profiles

config.py defaults follow the kiwi board (RUD_MASK_BYTES_MAX = 8): a 1024 PSN
MASK window, 960 outstanding, distances 512/512, far count 1, MASK limit 16,
ACK every 128, 4 bit retrID, no MASK forced onto a request, MASK chunks counted
from the start PSN and 4096 byte packets. A test
or driver that sets its own QP attributes overrides these on the real design.

`--profile classic` restores the original small thresholds (distances 10/45,
far count 4, ACK every packet, 128 outstanding, 256 byte packets). The unit
tests use it through classic_settings.py.

The model is behavioral, not a copy of the C-model. Not modelled: header
formats and frame validation other than the cases above, RTT and telemetry,
CNP, virtualization, several QPs, shared receive queues, memory contents and
data integrity, and hardware pipeline timing. MASK chunks on the wire are 64
bits and each PSN is one full size packet.

## Interpreting results

COMPLETED requires both DATA quotas sent, no outstanding packets and
an empty queue. STALLED means events ran out with unfinished work, for
example after loss with retransmission or the retry timer off. QP_ERROR reports a NAK
or retry limit. EVENT_LIMIT_REACHED caps execution when EVENT_LIMIT
is set. STOPPED_BY_USER preserves partial results. PROTOCOL_ERROR flags
feedback covering unsent PSNs.

Outstanding averages are time-weighted. Stall time starts when a send
fills the window with more DATA pending and ends at resource release or
the simulation horizon. Latency covers delivered DATA and ACKs. Per-direction
goodput uses unique payload delivered, utilization uses occupied DATA slots.
Both use the later of the final event and the direction's last serialization
end. Execution time measures event processing and excludes UI waits.

Replay and SAVE_EVENT_HISTORY retain events in sim.history in memory
over [EVENT_START, EVENT_STOP), across both directions. Use --begin and
--end to select a range. ACK arrivals appear in the footer. EVENT_STOP =
None records to completion. Leave recording and DEBUG_LOGGING off for speed.

## Network capture and ordering

Toggle **Reordering** before Start or use --reordering / --no-reordering.
With reordering enabled (default), DATA and ACK packets independently
sample an integer delay from 50 to 5,050 ns inclusive. With it disabled,
each path uses its fixed minimum (50 ns each way, 100 ns round trip
for immediate feedback). DATA and ACK packets share FIFO delivery within
each physical direction in this mode. The four delay fields remain editable.
Drop rates apply in both modes.

Leave **Capture packets** selected and click **Open capture** after a run.
Timestamped HTML files in captures/ open offline in a browser. Scroll through all packets
in one continuous list. Only nearby rows are rendered, and the selected
packet stays in the details panel as you scroll. Each row represents one
network transmission. Filter by path, type, PSN or time in
flight (ns). Select a row for the ACK bitmap and decoded PSNs. Arrival
order puts drops and pending packets last. Pending packets were still in
flight at stop. The trace contains simulated fields, not raw wire bytes.

Full-run capture is independent of the replay range and uses memory
proportional to packet count. It defaults on in the dashboard and off
headlessly. For example, run
`python main.py --headless --capture --no-reordering --count 500`.
