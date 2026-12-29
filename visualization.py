import matplotlib.pyplot as plt
from matplotlib.widgets import Button, Slider

import config
from simulator import PACKET_SEND, ACK_ARRIVAL


class Viewer:
    def __init__(self, sim):
        self.sim = sim
        self.one_way = sim.channels["RX"][3] == 0
        self.fig = plt.figure(figsize=(12, 7), facecolor="#f3f6fa")
        self.fig.canvas.manager.set_window_title("RUD simulator")
        self.ax = self.fig.add_axes([.04, .25, .92, .71])
        self.timer = self.fig.canvas.new_timer()
        self.timer.add_callback(self.advance)
        self.buttons = []
        for i, (label, action) in enumerate([
            ("Start / Resume", self.start), ("Pause", self.pause),
            ("Step", self.step), ("Reset", self.reset)
        ]):
            axis = self.fig.add_axes([.05 + i * .145, .09, .13, .08])
            button = Button(axis, label, color="white", hovercolor="#cde9ff")
            button.on_clicked(action)
            self.buttons.append(button)

        axis = self.fig.add_axes([.72, .105, .18, .05])
        self.speed = Slider(axis, "Speed", .1, 10, valinit=config.ANIMATION_SPEED,
                            valfmt="%.1fx", valstep=.1)
        self.speed.on_changed(self.set_speed)
        self.set_speed(self.speed.val)
        self.reset()

    def set_speed(self, speed):
        self.timer.interval = round(400 / speed)

    def reset(self, event=None):
        self.timer.stop()
        self.running = False
        self.flight = self.sim.initial_flight.copy()
        self.stats = self.sim.initial_stats.copy()
        self.recent = {"TX": [], "RX": []}
        self.last_feedback = ""
        self.ack_count = self.mask_count = self.request_count = 0
        self.position = 0
        self.now = self.sim.history[0][0]
        self.draw()

    def start(self, event=None):
        if not self.running and self.position < len(self.sim.history):
            self.running = True
            self.timer.start()
            self.draw()

    def pause(self, event=None):
        self.running = False
        self.timer.stop()
        self.draw()

    def step(self, event=None):
        self.running = False
        self.timer.stop()
        self.advance()

    def advance(self):
        if self.position == len(self.sim.history):
            return
        self.now, name, kind, psn, due, *stats, retr_id, outcome = self.sim.history[self.position]
        self.stats[name] = stats
        if kind == ACK_ARRIVAL:
            ack = psn
            self.ack_count += 1
            self.mask_count += ack.mask_valid
            self.request_count += ack.retr_req
            if self.one_way:
                self.recent["RX"] = (self.recent["RX"] + [ack.ack_psn])[-10:]
            self.last_feedback = (f"{name} ACK received   PSN {ack.ack_psn}   "
                                  f"chunk {ack.mask_chunk_id}   MASK {ack.mask:#018x}   "
                                  f"RETR_REQ {int(ack.retr_req)}")
            if not ack.mask_valid:
                self.last_feedback = f"{name} regular ACK received   PSN {ack.ack_psn}"
            self.last_feedback += f"   retrID {retr_id}"
            if outcome:
                self.last_feedback += f"   {outcome}"
        elif kind == PACKET_SEND:
            if due is not None:
                self.flight[name, psn] = self.now, due, retr_id
        else:
            self.flight.pop((name, psn), None)
            self.recent[name] = (self.recent[name] + [f"{psn}/{retr_id}"])[-10:]
        self.position += 1
        if self.position == len(self.sim.history):
            self.running = False
            self.timer.stop()
        self.draw()

    def draw(self):
        ax = self.ax
        ax.clear()
        ax.set(xlim=(0, 1), ylim=(0, 1))
        ax.axis("off")
        status = "Running" if self.running else "Paused"
        if self.position == len(self.sim.history):
            status = "Replay complete"
        ax.text(.01, .94, "RUD   /   DATA and feedback" if self.one_way else "RUD   /   Full duplex", size=17, weight="bold", color="#183451")
        ax.text(.99, .94, f"{status}    |    Event {self.sim.begin + self.position:,}"
                f"    |    {self.now / 1000:,.3f} ns", ha="right", size=12)
        labels = ("Device 1\nInitiator", "Device 2\nTarget") if self.one_way else ("Device 1", "Device 2")
        for x, label in zip((.07, .93), labels):
            ax.text(x, .47, label, ha="center", va="center", color="white", weight="bold",
                    bbox=dict(boxstyle="round,pad=1", fc="#183451", ec="none"))
        for name, y, color in [("TX", .68, "#2058a4"), ("RX", .26, "#08766c")]:
            left, right = (.15, .85) if name == "TX" else (.85, .15)
            sent, received, ack = self.stats[name]
            if self.one_way and name == "RX":
                ax.text(.15, y + .15, f"RX   Feedback in replay     ACKs {self.ack_count}     MASK {self.mask_count}     RETR_REQ {self.request_count}",
                        weight="bold", color=color)
                ax.annotate("", (right, y), (left, y), arrowprops=dict(arrowstyle="->", color=color))
                recent = "  ".join(map(str, self.recent[name])) or "—"
                ax.text(.15, y - .12, f"Received ACK_PSN   {recent}", family="monospace", size=9)
                continue
            ax.text(.15, y + .15, f"{name} DATA    Sent {sent:,}     Received {received:,}"
                    f"     In flight {sum(k[0] == name for k in self.flight)}     ACK_PSN {ack}", weight="bold", color=color)
            ax.annotate("", (right, y), (left, y), arrowprops=dict(arrowstyle="->", color=color))
            # Stack nearby labels in separate rows. Dense overflow remains visible as dots.
            rows = [-1.0] * 5
            points = []
            for (channel, psn), (start, due, retr_id) in self.flight.items():
                if channel == name:
                    fraction = (self.now - start) / (due - start) if due > start else 0
                    points.append((left + (right - left) * fraction, f"{psn}/{retr_id}"))
            for x, psn in sorted(points):
                for row, previous in enumerate(rows):
                    if x - previous > .012 + .008 * len(str(psn)):
                        rows[row] = x
                        ax.text(x, y + (row - 2) * .046, str(psn), ha="center", va="center",
                                size=8, color="white", bbox=dict(boxstyle="round,pad=.22", fc=color, ec="none"))
                        break
                else:
                    ax.plot(x, y - .124, ".", color=color)
            history = "  ".join(map(str, self.recent[name])) or "—"
            ax.text(.15, y - .17, f"Arrivals (PSN/retrID)   {history}", family="monospace", size=9)
        ax.text(.5, .012, self.last_feedback, ha="center", family="monospace", color="#853f13")
        self.fig.canvas.draw_idle()


class Dashboard:
    def __init__(self, args, summary):
        from matplotlib.widgets import TextBox, CheckButtons

        self.summary = summary
        self.sim = self.viewer = None
        self.fig = plt.figure(figsize=(13, 8), facecolor="#f3f6fa")
        self.fig.canvas.manager.set_window_title("RUD • Experiment")
        self.inputs = {}
        self.buttons = []
        self.fig.text(.035, .94, "RUD    /    Experiment", color="#183451", size=18, weight="bold")
        self.fig.text(.36, .944, "Device 1 (Initiator)    →    DATA    →    Device 2 (Target)        |        ACK / MASK    ←", color="#183451")
        self.result = self.fig.text(.035, .34, "Ready", va="top", family="monospace",
                                    size=9, linespacing=1.2, color="#183451")
        self.overrides = getattr(args, "overrides", {})
        defaults = dict(self.overrides, PACKET_COUNT=args.count, RX_PACKET_COUNT=args.rx_count,
                        OUTSTANDING_LIMIT=args.outstanding_limit, EVENT_START=args.begin, EVENT_STOP=args.end)
        groups = [
            (.035, .88, "General", "PACKET_COUNT RX_PACKET_COUNT PACKET_SIZE_BYTES START_PSN RANDOM_SEED"),
            (.035, .57, "Initiator", "OUTSTANDING_LIMIT"),
            (.36, .88, "Target", "MIN_DISTANCE MAX_DISTANCE FAR_COUNT_LIMIT MASK_FEEDBACK_LIMIT ACK_EVERY_N_PACKETS"),
            (.685, .88, "Network", "LINK_SPEED_GBPS DATA_MIN_DELAY_NS DATA_MAX_DELAY_NS ACK_MIN_DELAY_NS ACK_MAX_DELAY_NS DATA_DROP_RATE ACK_DROP_RATE"),
            (.36, .57, "Simulation", "EVENT_LIMIT"),
        ]
        for x, y, title, keys in groups:
            self.fig.text(x, y, title, weight="bold", color="#08766c", size=12)
            for i, key in enumerate(keys.split()):
                bottom = y - .054 * (i + 1)
                self.fig.text(x, bottom + .012, key, size=9)
                ax = self.fig.add_axes([x + .177, bottom, .1, .04])
                value = defaults.get(key, getattr(config, key))
                self.inputs[key] = TextBox(ax, "", initial=str(value), color="white")
        self.begin, self.end = args.begin, args.end
        self.flags = CheckButtons(self.fig.add_axes([.36,.377,.185,.115], frameon=False),
                                  ["Replay", "Debug logging", "Save event history"],
                                  [args.visualize or config.VISUALIZATION, config.DEBUG_LOGGING,
                                   config.SAVE_EVENT_HISTORY])
        for i, (title, action) in enumerate([("Start", self.start), ("Stop", self.stop), ("Reset", self.reset)]):
            button = Button(self.fig.add_axes([.035+i*.097,.402,.087,.055]), title,
                            color="white", hovercolor="#cde9ff")
            button.on_clicked(action)
            self.buttons.append(button)
        self.fig.text(.685, .375, "Delay: off = MIN   /   on = random MIN to MAX", size=9, color="#506780")
        self.network_flags = CheckButtons(self.fig.add_axes([.685,.408,.16,.08], frameon=False),
                                          ["Reordering", "Capture packets"],
                                          [args.reordering, args.capture is not False])
        self.capture_path = None
        self.open_button = Button(self.fig.add_axes([.845,.41,.115,.055]), "Open capture", color="white")
        self.open_button.on_clicked(self.open_capture)
        self.timer = self.fig.canvas.new_timer(interval=10)
        self.timer.add_callback(self.advance)
        self.fig.canvas.mpl_connect("close_event", self.stop)

    def build(self):
        from simulator import from_fields

        self.replay, debug, save = self.flags.get_status()
        reorder, capture = self.network_flags.get_status()
        return from_fields({**self.overrides, **{key: box.text for key, box in self.inputs.items()}},
                           reordering=reorder, capture=capture, debug=debug,
                           record=save or self.replay, begin=self.begin, end=self.end)

    def save_capture(self):
        if self.sim.capture:
            self.capture_path = self.sim.capture.save(self.sim)
            print("Packet capture", self.capture_path)

    def open_capture(self, event=None):
        import webbrowser
        if self.capture_path:
            webbrowser.open(self.capture_path.as_uri())
        elif not self.sim or self.sim.status != "RUNNING":
            self.show("Enable Capture packets and run a simulation first.")

    def show(self, message):
        self.result.set_text(message)
        self.fig.canvas.draw_idle()

    def start(self, event=None):
        if self.sim and self.sim.status == "RUNNING":
            return
        self.reset()
        try:
            self.sim = self.build()
        except (ValueError, OverflowError) as error:
            self.show(str(error))
            return
        self.show("Running…")
        self.timer.start()

    def advance(self):
        if not self.sim or self.sim.status != "RUNNING":
            return
        self.sim.run(batch=500 if self.sim.debug else 10000)
        if self.sim.status == "RUNNING":
            self.show(f"Running    {self.sim.events:,} events    {self.sim.time_ps/1000:,.2f} ns")
            return
        self.timer.stop()
        report = self.summary(self.sim)
        self.save_capture()
        print(report)
        if self.replay:
            if self.sim.history:
                self.viewer = Viewer(self.sim)
                self.viewer.fig.show()
            else:
                report += "\nNo events in replay range."
        self.show(report)

    def stop(self, event=None):
        self.timer.stop()
        if self.sim and self.sim.status == "RUNNING":
            self.sim.stop()
            self.save_capture()
            self.show(self.summary(self.sim))

    def reset(self, event=None):
        self.stop()
        if self.viewer:
            plt.close(self.viewer.fig)
        self.capture_path = None
        self.viewer = self.sim = None
        self.show("Ready")
