"""Match native turn/start responses with turn/started before forwarding room events."""
import threading

from factory.practice_core import require


class TurnBarrier:
    """The native server can acknowledge a start before emitting its start event.

    The BAND reader waits only for an acknowledged turn on the same thread. The
    Codex reader is independent and never waits on BAND. No event is synthesized,
    rewritten, queued for another turn, or resent.
    """

    def __init__(self):
        self.changed = threading.Condition()
        self.pending = self.active = None

    @staticmethod
    def key(thread, turn):
        require(all(type(v) is str and v.strip() for v in (thread, turn)), "Missing turn identity")
        return thread, turn

    def acknowledge(self, thread, turn):
        key = self.key(thread, turn)
        with self.changed:
            require(self.pending is None and self.active in (None, key), "Overlapping native starts")
            if self.active is None:
                self.pending = key

    def started(self, thread, turn):
        key = self.key(thread, turn)
        with self.changed:
            require(self.active is None and self.pending in (None, key), "Different turn started")
            self.pending = None
            self.active = key
            self.changed.notify_all()

    def completed(self, thread, turn):
        key = self.key(thread, turn)
        with self.changed:
            require(self.active == key, "Different turn ended")
            self.active = None
            self.changed.notify_all()

    def steer(self, thread, turn, *, timeout=5):
        key = self.key(thread, turn)
        with self.changed:
            if self.active == key:
                return False
            require(self.pending == key, "Unbound room event")
            self.changed.wait_for(lambda: self.pending != key, timeout)
            require(self.active == key, "Unconfirmed or completed native start")
            return True
