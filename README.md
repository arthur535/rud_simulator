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
run. The simulator and browser dashboard use only the Python standard library.

To start with 20 messages, four outstanding slots and a single ordered path,
use `make web MESSAGES=20 LIMIT=4 PATHS=1`. To choose another port without opening a
browser automatically, use `make web ARGS="--port 8766 --no-browser"`.

## Make commands

Run these from the directory containing this Makefile. Make uses
`.venv/bin/python` in this folder when available and otherwise uses
`python3` from your shell.

```sh
make help
make web
make run MESSAGES=20 MESSAGE_SIZE=5000 PACKET_SIZE=4096 PATHS=4 LIMIT=8
make ordered
make reordered
make capture MESSAGES=125
make open
make inspect MESSAGES=125 ARGS=--no-reordering
make test
```

`make inspect` runs headlessly and opens the HTML capture on macOS.
`make open` reopens the latest capture without running the simulator.
`make clean` permanently removes all timestamped run HTML files in
`captures/`, including the latest run and scrollable copies.
Move any captures you want to keep outside that folder first.

## Message and packet sizes

Set `MESSAGES`, `MESSAGE_SIZE` (bytes per message) and `PACKET_SIZE` (maximum
bytes per DATA packet). The dashboard previews the original DATA count.
For each direction the simulator computes
`message count × ceil(message size / packet size)`. Each message starts
on a new packet and PSNs continue across messages. A short last packet
uses its actual byte count for serialization, path selection and goodput.
ACKs, responses and retransmissions are extra transmissions.

For example, 20 messages of 5,000 bytes with 4,096-byte packets produce
40 original DATA packets alternating between 4,096 and 904 bytes.
The defaults are 512 messages of 16,384 bytes and a 4,096-byte packet
limit, which produce 2,048 DATA packets. Atomic operations always use one
PSN per message. The total for a mixed workload depends on its opcode mix.

`PATHS` sets the number of routes and `LIMIT` sets the outstanding limit.
Use `ARGS` for extra CLI flags. Omitted parameters use config.py defaults.
Existing scripts can still specify a packet budget via `COUNT` / `RX_COUNT`
or `--count` / `--rx-count`. The dashboard converts legacy packet budgets
to single-packet messages.

## Running directly with Python

Run `python3 main.py --web` to open the dashboard. No virtual environment
or dependency installation is required. For a custom port, use
`python3 main.py --web --port 8766`.

## Headless runs

```sh
python main.py --headless
python main.py --messages 20 --message-size 5000 --packet-size 4096 --paths 1 --headless
python -m unittest
```

By default Device 1 (left, Initiator) sends DATA to Device 2 (right,
Target). Device 2 sends only ACK, MASK and RETR_REQ feedback back to
Device 1. RX_MESSAGE_COUNT = 0 selects this mode. Set it to None to
mirror TX DATA or a positive count for an independent reverse workload. Defaults live in config.py.
For parameter sweeps from this directory use Python directly.

```python
from simulator import Simulator, Policy
from main import summary

for limit in (8, 32, 128):
    sim = Simulator(message_count=2500, message_size_bytes=16384, size=4096,
                    paths=4, outstanding_limit=limit,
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

In the HTML capture, select RETR_REQ and
sort by arrival order to see which request advanced the generation.
Select a row for its triggering PSN. The retrID filter applies to DATA
and ACKs.

**Delays.** The default `DELAY_MODEL=paths` assigns a fixed delay to each
path at initialization. DATA and ACK have separate delay ranges per direction.
The same random seed reproduces the tables. The run summary shows the first
eight TX DATA and return ACK delays. The old `random` setting is an alias
for `paths`.

Use `--set DELAY_MODEL=tb` for the testbench model. It shares a delay table
between DATA and ACK in each direction. Set PATHS, BYTES_PER_PATH and
MAX_PATH_DELAY_NS to zero to let the testbench algorithm choose them.
Disabling reordering in this model sets all delays to zero.

**Reproducing a run.** Every run starts fresh random streams from RANDOM_SEED
(default 42). Use the same settings and seed to reproduce path delays, drops,
retries and simulated timestamps. Wall-clock execution time can vary.
Loss decisions follow transmission order within each direction and packet
class. A retry consumes the next draw just like an original transmission.
Changing a feedback threshold can therefore change which PSNs drop and how
many attempts are made, even with the same seed. Compare **Run parameters**
in both captures when investigating differences.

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

**Messages.** The browser uses raw DATA by default. For scripted tests, OPCODE picks send, send_imm, write, write_imm, read,
atomic_fadd, atomic_cswap or mix. The default raw mode records message
boundaries without generating completions. SEND and immediate opcodes consume a
receive WR (RQ_DEPTH, RQ_REPOST_NS). Without one the packet is dropped
silently and resent. READ and atomic PSNs are retired only by their response.
Atomics run once, in PSN order, and duplicates are answered from a table of
MAX_RD_ATOMIC entries. Completions appear in the statistics.

**Errors.** A bad rkey (BAD_RKEY_MESSAGE), atomic table overflow or a PSN
beyond the window returns a NAK. The first unfinished WR completes with the
error and the rest are flushed. The status is QP_ERROR.

**Paths.** The default is four paths. The sender rotates through path IDs
0 to PATHS − 1 on each DATA transmission, including retries. A positive
BYTES_PER_PATH keeps packets on the current path until its byte budget
is reached or exceeded. ACKs use the triggering packet's path ID in the
reverse direction. Optional PATH_SKEW_NS adds path ID × skew to the DATA
delay when reordering is enabled. PATHS=0 selects one path in the default
model. The simulator has no congestion control or ECN marking.

## Defaults and profiles

config.py defaults follow the kiwi board (RUD_MASK_BYTES_MAX = 8): a 1024 PSN
MASK window, 960 outstanding, distances 510/512, far count 1, MASK limit 16,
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
bits and each DATA PSN represents one packet.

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

Set SAVE_EVENT_HISTORY to retain events in sim.history in memory
over [EVENT_START, EVENT_STOP), across both directions. Use --begin and
--end to select a range. EVENT_STOP =
None records to completion. Leave recording and DEBUG_LOGGING off for speed.

## Packet loss and transmission counts

In **Packet loss**, check **Enable drops**. The first time you enable drops
with both probabilities at zero, the form suggests 0.01 (1%) for DATA.
Set DATA and ACK probabilities independently from 0 to 1. Each transmission,
including each retry, gets a separate loss decision. Unchecking the box
runs with zero loss. Headless runs use DATA_DROP_RATE and ACK_DROP_RATE directly.

The dashboard and saved capture count both directions over the full run.
Unique DATA sent counts each original once, even if its first attempt drops.
Total DATA sent includes retransmissions. All packets sent also includes ACKs
and any responses. ACK drops are counted separately from DATA drops.

For completed runs, the loss baseline assumes one retry per dropped DATA
attempt, including lost retries. For example, 445 unique DATA packets and
45 drops give 490 ideal sends. If 510 were sent, 65 were retries and 20
were extra sends. This measures overhead relative to observed DATA loss.
It cannot identify which retries could have been avoided. ACK loss, timeouts
and reordering can all contribute. Incomplete runs omit the comparison.

To reproduce this example with the default profile, run

```sh
make capture MESSAGES=445 MESSAGE_SIZE=4096 ARGS="--set RANDOM_SEED=11 --set DATA_DROP_RATE=0.09 --set MASK_FEEDBACK_LIMIT=3 --set MIN_DISTANCE=8 --set MAX_DISTANCE=384 --set FAR_COUNT_LIMIT=4"
```

## Network capture and ordering

Toggle **Reordering** before Start or use --reordering / --no-reordering.
With reordering enabled (default), each path draws its delays once from
the configured inclusive ranges (50–5,050 ns by default). Each path keeps
FIFO order per direction. With PATHS=1, packets cannot overtake each other.
With multiple paths, a later packet on a faster route can arrive first.
In the default model, disabling reordering uses the minimum delays on
every path and enforces FIFO across each entire direction.
Drop rates apply in both modes.

Leave **Capture packets** selected and click **Open capture** after a run.
Timestamped HTML files in captures/ open offline in a browser.
**Run parameters** shows the saved settings and actual per-path delays.
**ACK · RETR_REQ** marks a request, including ACKs without a MASK. Use the
**RETR_REQ** button to isolate requests, or select **Retransmitted DATA**
or **Dropped** in the packet filter. Filters leave the run totals unchanged. Scroll through all packets
in one continuous list. Only nearby rows are rendered, and the selected
packet stays in the details panel as you scroll. Each row represents one
network transmission. DATA rows include path ID, message ID and actual size
in bytes. Filter by path, message, type, PSN or time in
flight (ns). Select a row for the ACK bitmap and decoded PSNs. Arrival
order puts drops and pending packets last. Pending packets were still in
flight at stop. The trace contains simulated fields, not raw wire bytes.

Full-run capture is independent of the event history range and uses memory
proportional to packet count. It defaults on in the dashboard and off
headlessly. For example, run
`python main.py --headless --capture --no-reordering --messages 125`.
