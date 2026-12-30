"""Local browser dashboard. One simulation per server, no background workers."""
import json
import shutil
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import config
from simulator import from_fields


FIELDS = """
MESSAGE_COUNT RX_MESSAGE_COUNT MESSAGE_SIZE_BYTES PACKET_SIZE_BYTES START_PSN RANDOM_SEED
OUTSTANDING_LIMIT MIN_DISTANCE MAX_DISTANCE FAR_COUNT_LIMIT MASK_FEEDBACK_LIMIT
ACK_EVERY_N_PACKETS LINK_SPEED_GBPS DATA_MIN_DELAY_NS DATA_MAX_DELAY_NS
DELAY_MODEL MAX_PATH_DELAY_NS ACK_MIN_DELAY_NS ACK_MAX_DELAY_NS DATA_DROP_RATE ACK_DROP_RATE EVENT_LIMIT
RETRANSMISSION RETRY_TIMEOUT_NS RETRY_LIMIT PSN_WINDOW
PATHS BYTES_PER_PATH PATH_SKEW_NS
""".split()


def form_defaults(args):
    """Open a legacy packet budget in the browser as that many single-packet messages."""
    values = dict(getattr(args, "overrides", {}))
    values["OUTSTANDING_LIMIT"] = args.outstanding_limit
    count = values.pop("PACKET_COUNT", args.count)
    reverse = values.pop("RX_PACKET_COUNT", args.rx_count)
    if count is not None or reverse:
        values["MESSAGE_SIZE_BYTES"] = values.get("PACKET_SIZE_BYTES", config.PACKET_SIZE_BYTES)
    if count is not None:
        values["MESSAGE_COUNT"] = count
    if reverse is not None:
        values["RX_MESSAGE_COUNT"] = reverse
    if values.get("DELAY_MODEL") == "random":
        values["DELAY_MODEL"] = "paths"
    return values


class Experiment:
    def __init__(self, args, summary):
        self.summary = summary
        overrides = form_defaults(args)
        # Profile settings without a form field are applied to every run.
        self.hidden = {key: value for key, value in overrides.items() if key not in FIELDS}
        self.defaults = {key: overrides.get(key, getattr(config, key)) for key in FIELDS}
        self.defaults.update(REORDERING=args.reordering,
                             CAPTURE_PACKETS=args.capture is not False, DEBUG_LOGGING=config.DEBUG_LOGGING)
        self.reset()

    def reset(self):
        self.sim = None
        self.settings = self.defaults
        self.capture_path = None
        self.error = ""

    @property
    def running(self):
        return self.sim is not None and self.sim.status == "RUNNING"

    def start(self, settings):
        if self.running:
            raise ValueError("A simulation is already running.")
        if not isinstance(settings, dict) or settings.keys() != self.defaults.keys():
            raise ValueError("Invalid settings. Reload the dashboard.")
        for key in ("REORDERING", "CAPTURE_PACKETS", "DEBUG_LOGGING", "RETRANSMISSION"):
            if type(settings[key]) is not bool:
                raise ValueError(f"Invalid option {key}")
        sim = from_fields({**self.hidden, **{k: settings[k] for k in FIELDS}},
                          reordering=settings["REORDERING"], capture=settings["CAPTURE_PACKETS"],
                          debug=settings["DEBUG_LOGGING"], record=False)
        self.reset()
        self.settings = settings
        self.sim = sim

    def advance(self, stop=False):
        if not self.running:
            return
        if stop:
            self.sim.stop()
        else:
            self.sim.run(batch=500 if self.sim.debug else 10000)
        if not self.running and self.sim.capture:
            try:
                self.capture_path = self.sim.capture.save(self.sim)
                print("Packet capture", self.capture_path, flush=True)
            except OSError as error:
                self.error = f"Could not save capture. {error}"
            self.sim.capture = None  # Release the trace once it is on disk.

    def state(self):
        sim = self.sim
        if sim is None:
            return {"status": "READY"}
        return dict(**sim.traffic_stats(), status=sim.status, events=sim.events, time_ns=sim.time_ps / 1000,
                    elapsed=sim.elapsed, sent=sim.a.sent + sim.b.sent,
                    total=sum(channel[3] for channel in sim.channels.values()),
                    received=sim.a.received + sim.b.received,
                    outstanding=len(sim.a.outstanding) + len(sim.b.outstanding),
                    requests=sim.a.requests_received + sim.b.requests_received,
                    valid=sim.a.valid_retr_requests + sim.b.valid_retr_requests,
                    summary=self.summary(sim), error=self.error,
                    capture=self.capture_path.name if self.capture_path else None)


class Handler(BaseHTTPRequestHandler):
    timeout = 1  # Browsers sometimes open speculative connections.

    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.send_error(403)
        app = self.server.app
        if self.path == "/":
            self.reply(Path(__file__).with_name("dashboard.html").read_bytes(), mime="text/html; charset=utf-8")
        elif self.path == "/settings":
            self.reply(app.settings)
        elif self.path == "/state":
            self.reply(app.state())
        elif app.capture_path and self.path == "/" + app.capture_path.name and app.capture_path.is_file():
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(app.capture_path.stat().st_size))
            self.end_headers()
            with app.capture_path.open("rb") as trace:
                shutil.copyfileobj(trace, self.wfile)
        else:
            self.send_error(404)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        app = self.server.app
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 8192:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if self.path == "/start":
                app.start(data)
            elif self.path == "/stop":
                app.advance(stop=True)
            elif self.path == "/reset" and not app.running:
                app.reset()
            else:
                return self.reply({"error": "Stop the running simulation first."}, 409)
        except (ValueError, OverflowError) as error:
            return self.reply({"error": str(error)}, 400)
        self.reply(app.state())


def serve(args, summary):
    with HTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.host = f"127.0.0.1:{server.server_port}"
        server.app = Experiment(args, summary)
        url = "http://" + server.host
        print(f"RUD dashboard  {url}   (Ctrl+C to stop)", flush=True)
        try:
            if not args.no_browser:
                webbrowser.open(url)
            while True:
                # Alternate simulation batches with HTTP requests even when the tab is hidden.
                server.timeout = 0 if server.app.running else None
                server.handle_request()
                server.app.advance()
        except KeyboardInterrupt:
            print("Dashboard stopped.")
