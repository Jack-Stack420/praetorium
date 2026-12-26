"""Which program is calling a model server: the owners of the TCP connections to its port.

Every connection to the watched ports is noted with when it was first and last seen. A request's
callers are the programs whose connection was there for the whole of it, so a short status check made
meanwhile doesn't count. An idle keep-alive connection that stays open across someone else's request
can't be told apart, and is listed too.

Only a program's name is kept. Command lines are looked at only to recognise the Hub's own chat
windows, and are never stored or shown.
"""
import os

import psutil

from . import chat
from .sampler import stem

HUB_CHROME = "Chrome (Praetorium chat)"
HUB_OLLAMA = "ollama run (Praetorium chat)"
SLACK = 0.6  # seconds: the poll interval plus how late a log line can be noticed
KEEP = 900  # closed connections are forgotten after this
BROWSERS = ("chrome.exe", "msedge.exe", *chat.LINUX_BROWSERS)


def program(pid):
    """What to call the program with this pid."""
    try:
        process = psutil.Process(pid)
        name = process.name()
    except psutil.Error:
        return f"pid {pid}"
    short = stem(name)
    try:
        low = name.lower()
        if low in BROWSERS:
            # the connection belongs to a child process of the window's browser
            family = [process] + [p for p in process.parents() if p.name().lower() == low]
            if {p.pid for p in family} & {p.pid for p in chat.chat_browsers()}:
                return HUB_CHROME
        elif low in ("ollama.exe", "ollama") and "run" in process.cmdline()[1:2]:
            parent = process.parent()
            if parent and chat.is_chat_shell(parent.name(), parent.cmdline()):
                return HUB_OLLAMA
    except psutil.Error:
        pass
    return short


def connections():
    return psutil.net_connections("tcp")


class CallerTracker:
    def __init__(self, connections=connections, name=program, own_pid=None):
        self.connections, self.name = connections, name
        self.own = os.getpid() if own_pid is None else own_pid  # the Hub polls both servers itself
        self.seen = {}  # (server port, client port, pid) -> [server port, name, first seen, last seen]
        self.error = None

    def sample(self, now, ports):
        try:
            found = self.connections()
        except (psutil.Error, OSError) as e:
            self.error = f"Can't list connections ({type(e).__name__}), so callers are unknown."
            return
        self.error = None
        for c in found:
            # the caller's end: its remote port is the server's (the server's end has it as local)
            if (c.status != psutil.CONN_ESTABLISHED or not c.raddr or c.raddr[1] not in ports
                    or not c.pid or c.pid == self.own or not _local(c)):
                continue
            key = (c.raddr[1], c.laddr[1], c.pid)
            entry = self.seen.get(key)
            if entry is None or now - entry[3] > 5:  # new (or the port number was used again)
                self.seen[key] = [c.raddr[1], self.name(c.pid), now, now]
            else:
                entry[3] = now
        for key in [k for k, v in self.seen.items() if now - v[3] > KEEP]:
            del self.seen[key]

    def callers(self, port, start, end):
        """Programs connected to `port` during a request from `start` to `end` (wall-clock), joined
        with " + "; None if none was seen. start may be None (unknown)."""
        if end is None:
            return None
        start = end if start is None else start
        there = [v for v in self.seen.values() if v[0] == port and v[2] <= end + SLACK and v[3] >= start - SLACK]
        whole = [v for v in there if v[2] <= start + SLACK and v[3] >= end - SLACK]
        names = sorted({v[1] for v in whole or there})
        return " + ".join(names) or None


def _local(c):
    """Only connections within this PC: the far end of one to elsewhere is not our model server."""
    far = c.raddr[0]
    return far.startswith("127.") or far in ("::1", "::ffff:127.0.0.1") or far == c.laddr[0]
