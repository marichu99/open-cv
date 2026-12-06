"""Per-step timing + facts for the upload/extraction pipeline, emitted as one
greppable key=value INFO line per run, e.g.

    extraction_summary submission=… outcome=draft total_ms=7412 queue_wait_ms=210
      download_ms=180 prepare_image_ms=95 claude_api_ms=6890 position_check_ms=0 …
      orig_w=4032 orig_h=3024 sent_w=1568 sent_h=1176 sent_kb=402 input_tokens=2454 …

Same style as claude_vision_usage (regex-friendly for Cloud Logging
log-based metrics — see docs/DEPLOYMENT.md). The line is written even when
the run raises (outcome=error), so slow/failed runs are never invisible.

Code deeper in the pipeline (e.g. claude_vision.py) reaches the active run
through `current()` instead of threading a timer through every signature;
outside a run it gets a no-op, so tests and ad-hoc calls need nothing set up.
"""

from __future__ import annotations

import contextvars
import logging
import time
from contextlib import contextmanager

logger = logging.getLogger("tally333.pipeline")

_current: contextvars.ContextVar["PipelineRun | None"] = contextvars.ContextVar("pipeline_run", default=None)


def _fmt(value) -> str:
    if isinstance(value, float):
        return f"{value:.6f}" if value < 1 else f"{value:.1f}"
    text = str(value)
    # Keep each value a single token so `key=value` parsing stays trivial.
    return text.replace(" ", "_").replace("\n", "_") if text else "-"


class PipelineRun:
    def __init__(self, event: str, **context):
        self.event = event
        self.context = context
        self.steps: dict[str, float] = {}
        self.fields: dict = {}
        self._start = time.perf_counter()

    @contextmanager
    def step(self, name: str):
        """Times a step; repeated names accumulate (e.g. several DB writes)."""
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.steps[name] = self.steps.get(name, 0.0) + (time.perf_counter() - t0) * 1000

    def add(self, **fields) -> None:
        self.fields.update({k: v for k, v in fields.items() if v is not None})

    def emit(self, outcome: str, level: int = logging.INFO) -> None:
        total_ms = (time.perf_counter() - self._start) * 1000
        parts = [self.event]
        parts += [f"{k}={_fmt(v)}" for k, v in self.context.items()]
        parts += [f"outcome={_fmt(outcome)}", f"total_ms={total_ms:.0f}"]
        parts += [f"{name}_ms={ms:.0f}" for name, ms in self.steps.items()]
        # Time not covered by any named step — if this grows, something unmeasured got slow.
        parts.append(f"untracked_ms={max(total_ms - sum(self.steps.values()), 0):.0f}")
        parts += [f"{k}={_fmt(v)}" for k, v in self.fields.items()]
        logger.log(level, " ".join(parts))


class _NoopRun(PipelineRun):
    def __init__(self):
        super().__init__("noop")

    def emit(self, outcome: str, level: int = logging.INFO) -> None:
        pass


def current() -> PipelineRun:
    return _current.get() or _NoopRun()


@contextmanager
def pipeline_run(event: str, **context):
    """Opens a run, makes it `current()` for the duration, and always emits.
    Set the result by assigning `run.outcome`; an exception escaping the
    block is logged as outcome=error and re-raised."""
    run = PipelineRun(event, **context)
    run.outcome = "ok"
    token = _current.set(run)
    try:
        yield run
    except Exception as exc:
        run.add(error=type(exc).__name__, error_msg=str(exc)[:200])
        run.emit("error", logging.WARNING)
        raise
    else:
        run.emit(run.outcome)
    finally:
        _current.reset(token)
