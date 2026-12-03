"""Process-local browser admission queue; existing OS profile locks remain authoritative."""
import threading


class BrowserQueue:
    def __init__(self, limit=2):
        self.limit = max(1, int(limit))
        self.condition = threading.Condition()
        self.active = set()
        self.waiting = []

    def acquire(self, uid, stopped):
        ticket = (object(), uid)
        with self.condition:
            self.waiting.append(ticket)
            try:
                while not stopped():
                    eligible = next((item for item in self.waiting if item[1] not in self.active), None)
                    if eligible == ticket and len(self.active) < self.limit:
                        self.active.add(uid)
                        return True
                    self.condition.wait(0.25)
                return False
            finally:
                self.waiting.remove(ticket)
                self.condition.notify_all()

    def release(self, uid):
        with self.condition:
            self.active.discard(uid)
            self.condition.notify_all()


browser_queue = BrowserQueue()
