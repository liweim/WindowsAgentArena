"""Interrupt a synchronous coding call, including blocked model requests."""

from contextlib import contextmanager
import signal
import threading


CODING_CALL_TIMEOUT_SECONDS = 30 * 60


class CodingCallTimeout(BaseException):
    """Bypass model clients' ordinary Exception retry handlers."""


@contextmanager
def coding_call_deadline(seconds=CODING_CALL_TIMEOUT_SECONDS):
    # CoAct runs in the main thread of its Linux worker process. A background
    # thread timeout would leave the old coding call operating on the same VM.
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Coding call deadlines require the worker main thread")
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    if previous_timer[0] or previous_timer[1]:
        raise RuntimeError("Coding call deadline cannot replace an active real timer")

    def expired(signum, frame):
        raise CodingCallTimeout(f"Coding call exceeded {seconds:g} seconds")

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
