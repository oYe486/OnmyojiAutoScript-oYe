"""Best-effort live log delivery; file logging remains independent and complete."""
from queue import Empty, Queue
from threading import Event, Thread


class _LiveQueue(Queue):
    """拥堵时优先淘汰普通日志，保留其余条目的原始顺序。"""

    dropped = 0

    @staticmethod
    def priority(message):
        level = str(message).lstrip()
        if level.startswith(('ERROR', 'CRITICAL')):
            return 2
        return 1 if level.startswith('WARNING') else 0

    def offer(self, message):
        # 在同一把队列锁内决定淘汰和入队，不等待管道消费者。
        with self.not_empty:
            if self.maxsize > 0 and len(self.queue) >= self.maxsize:
                self.dropped += 1
                # 优先淘汰最低级别中最早的一条。低级别新消息不能挤走告警。
                lowest, index = 3, 0
                for i, item in enumerate(self.queue):
                    priority = self.priority(item)
                    if priority < lowest:
                        lowest, index = priority, i
                        if not lowest:
                            break
                if self.priority(message) < lowest:
                    return
                del self.queue[index]
            self.queue.append(message)
            self.not_empty.notify()


class BufferedLogSender:
    def __init__(self, send, capacity=256):
        self.send = send
        self.queue = _LiveQueue(maxsize=capacity)
        self.closed = Event()
        self.thread = Thread(target=self._run, name='worker-live-log', daemon=True)
        self.thread.start()

    def __call__(self, message):
        if self.closed.is_set():
            return
        self.queue.offer(message)

    def _run(self):
        while True:
            try:
                message = self.queue.get(timeout=0.1)
            except Empty:
                if self.closed.is_set():
                    return
                continue
            try:
                self.send(message)
            except Exception:
                # A broken monitoring pipe must not abort the game task.
                self.closed.set()
                return

    def close(self, timeout=0.5):
        self.closed.set()
        self.thread.join(timeout)
