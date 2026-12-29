"""Application layer: PAPER trading loop."""

from hats.app.control import ControlFile, ControlState
from hats.app.paper_loop import (
    LoopSettings,
    PaperLoop,
    SignalSnapshot,
    candles_to_frame,
    default_signal_fn,
)

__all__ = [
    "ControlFile",
    "ControlState",
    "LoopSettings",
    "PaperLoop",
    "SignalSnapshot",
    "candles_to_frame",
    "default_signal_fn",
]
