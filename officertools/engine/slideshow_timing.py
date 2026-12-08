"""Original percentage callbacks and the existing duration playback mode."""
import math
import time

from .slideshow_rules import advance

DEFAULTS = {"transition-timing": "duration", "transition-step": "3",
            "transition-delay": "30", "transition-exact": "1"}
MODES = ("duration", "step")
LABELS = ("按转场时长", "按原版百分比步进")


def settings(job):
    mode = job.opt("transition-timing", DEFAULTS["transition-timing"])
    if mode not in MODES:
        raise ValueError("请选择按时长或按原版百分比步进。")
    if mode == "duration":
        return dict(mode=mode, step=3, delay=30, exact=True)
    numbers = []
    for key, minimum, maximum, label in (
        ("transition-step", 1, 25, "百分比步长须为 1～25 的整数。"),
        ("transition-delay", 5, 5000, "步进间隔须为 5～5000 毫秒的整数。"),
    ):
        value = job.number(key, float(DEFAULTS[key]))
        if not math.isfinite(value) or not minimum <= value <= maximum or value != int(value):
            raise ValueError(label)
        numbers.append(int(value))
    exact = job.opt("transition-exact", "1")
    if exact not in ("0", "1"):
        raise ValueError("精确计时须为开启或关闭。")
    return dict(mode=mode, step=numbers[0], delay=numbers[1], exact=exact == "1")


def nominal_duration(timing):
    """Ideal periodic callbacks, independent of real operating-system delays."""
    return math.ceil(100 / timing["step"]) * timing["delay"] / 1000


def sample_progress(timing, frame, fps):
    """MP4 samples ideal callbacks at k*Delay; rounding has no frame-time drift."""
    callbacks = frame * 1000 // (fps * timing["delay"])
    return min(100, callbacks * timing["step"]) / 100


class TransitionClock:
    """Pause excludes elapsed wall time and preserves the next callback delay."""
    def __init__(self, timing, duration, clock=None):
        self.timing, self.duration = timing, duration * 1000
        self.clock = clock or (lambda: time.monotonic_ns() // 1_000_000)
        self.started = self.last = self.clock()
        self.next_due = self.started + timing["delay"]
        self.percent = 0
        self.paused_at = None

    @property
    def progress(self):
        if self.duration <= 0:
            return 1
        if self.timing["mode"] == "step":
            return self.percent / 100
        now = self.paused_at if self.paused_at is not None else self.clock()
        return min(1, max(0, (now - self.started) / self.duration))

    @property
    def delay(self):
        if self.timing["mode"] == "duration":
            return 16
        return max(1, self.next_due - self.clock())

    def tick(self):
        if self.paused_at is None and self.timing["mode"] == "step":
            now = self.clock()
            self.percent = advance(self.percent, self.timing["step"], self.timing["delay"],
                                   (now - self.last) & 0xffffffff, self.timing["exact"])
            self.last = self.clock() if self.timing["exact"] else now
            self.next_due = self.last + self.timing["delay"]
        return self.progress

    def pause(self):
        if self.paused_at is None:
            self.paused_at = self.clock()

    def resume(self):
        if self.paused_at is not None:
            elapsed = self.clock() - self.paused_at
            self.started += elapsed
            self.last += elapsed
            self.next_due += elapsed
            self.paused_at = None
