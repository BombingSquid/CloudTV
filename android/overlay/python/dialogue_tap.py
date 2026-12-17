"""Read-only Matroska tap on the existing drive response. Never wait for the consumer."""
from collections import deque
import threading

_CLUSTER = b"\x1f\x43\xb6\x75"
_MAX_HEADER = 1024 * 1024
_MAX_QUEUED = 6 * 1024 * 1024
_lock = threading.Lock()
_ticket = None
_header = b""
_ready = False
_active = None


def observe(ticket, offset, data):
    """Keep only container metadata before the first cluster, plus a bounded live queue."""
    global _ticket, _header, _ready
    if not data:
        return
    with _lock:
        if offset == 0 and data[:4] == b"\x1a\x45\xdf\xa3":
            _ticket, _header, _ready = ticket, b"", False
        if ticket != _ticket:
            return
        if not _ready and offset == len(_header):
            head = _header + data[:_MAX_HEADER - len(_header)]
            pos = cluster_at(head)
            if pos >= 0:
                _header, _ready = head[:pos], True
                if pos < offset:
                    data = head[pos:offset] + data
                    offset = pos
            elif len(head) == _MAX_HEADER:
                _ticket, _header = None, b""
            else:
                _header = head
        if _ready and _active is not None and _active.ticket == ticket:
            _active.push(offset, data)


def cluster_at(data):
    # SeekHead also contains the Cluster ID. Require its size VINT followed by a timecode or CRC.
    pos = data.find(_CLUSTER)
    while pos >= 0 and pos + 5 < len(data):
        length = 9 - data[pos + 4].bit_length()
        child = pos + 4 + length
        if length <= 8 and child < len(data) and data[child] in (0xe7, 0xbf, 0xa7):
            return pos
        pos = data.find(_CLUSTER, pos + 1)
    return -1


class Tap:
    def __init__(self, ticket):
        global _active
        self.ticket = ticket
        self.blocks = deque()
        self.queued = 0
        self.expected = None
        self.tail = b""
        self.waiting = True
        self.gap = False
        with _lock:
            _active = self

    def push(self, offset, data):
        if self.expected != offset or self.queued + len(data) > _MAX_QUEUED:
            self.gap = self.expected is not None
            self.blocks.clear()
            self.queued = 0
            self.waiting = True
            self.tail = b""
        self.expected = offset + len(data)
        if self.waiting:
            block = self.tail + data
            pos = cluster_at(block)
            if pos < 0:
                self.tail = block[-16:]
                return
            self.waiting = False
            self.blocks.append(_header)
            self.queued += len(_header)
            data = block[pos:]
        self.blocks.append(data)
        self.queued += len(data)

    def read(self):
        with _lock:
            if self.gap:
                self.gap = False
                return b""
            if self.blocks:
                block = self.blocks.popleft()
                self.queued -= len(block)
                return bytes(block)
            return None

    def close(self):
        global _active
        with _lock:
            if _active is self:
                _active = None
            self.blocks.clear()
