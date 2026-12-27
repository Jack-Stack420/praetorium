"""What Windows itself says about a graphics card of any maker, read only and without admin rights: the D3DKMT queries of
gdi32.dll, which Task Manager shows too. Only "enumerate", "query" and "close" calls are made; nothing here can change a
clock, a fan or a power limit.

A card is known by its place on the PCI bus. The number Windows gives it (the LUID, also in the names of the memory
counters sampler.py reads) is a new one after every driver update, so it is looked up again rather than kept.
"""
import ctypes
import time
from dataclasses import dataclass

NVIDIA, AMD, INTEL = 0x10DE, 0x1002, 0x8086
_SEGMENTS, _ADDRESS, _NAMES, _TYPE, _IDS, _NODE, _PERF, _PERF_CAPS = 3, 6, 8, 15, 31, 61, 62, 63  # KMTQUERYADAPTERINFOTYPE
_SOFTWARE = 0x4  # in D3DKMT_ADAPTERTYPE: no graphics chip, Windows draws by itself
_U32, _U64 = ctypes.c_uint32, ctypes.c_uint64


class _Luid(ctypes.Structure):
    _fields_ = [("low", _U32), ("high", ctypes.c_int32)]


class _Adapter(ctypes.Structure):
    _fields_ = [("handle", _U32), ("luid", _Luid), ("sources", _U32), ("precise", ctypes.c_int32)]


class _Adapters(ctypes.Structure):
    _fields_ = [("count", _U32), ("list", ctypes.POINTER(_Adapter))]


class _Query(ctypes.Structure):
    _fields_ = [("handle", _U32), ("kind", _U32), ("data", ctypes.c_void_p), ("size", _U32)]


class _Segments(ctypes.Structure):
    _fields_ = [("own", _U64), ("own_system", _U64), ("shared", _U64)]


class _Address(ctypes.Structure):
    _fields_ = [("bus", _U32), ("device", _U32), ("function", _U32)]


class _Names(ctypes.Structure):
    _fields_ = [(name, ctypes.c_wchar * 260) for name in ("adapter", "bios", "dac", "chip")]


class _Ids(ctypes.Structure):
    _fields_ = [("index", _U32)] + [(name, _U32) for name in ("vendor", "device", "subvendor", "subsystem", "revision", "bus")]


class _Node(ctypes.Structure):
    _fields_ = [("node", _U32), ("index", _U32), ("hertz", _U64), ("most", _U64), ("most_oc", _U64), ("mv", _U32),
                ("mv_most", _U32), ("mv_most_oc", _U32), ("latency", _U64)]


class _Perf(ctypes.Structure):
    _fields_ = [("index", _U32), ("memory_hertz", _U64), ("memory_most", _U64), ("memory_most_oc", _U64), ("bandwidth", _U64),
                ("pcie", _U64), ("rpm", _U32), ("power", _U32), ("temperature", _U32), ("state", ctypes.c_ubyte)]


class _PerfCaps(ctypes.Structure):
    _fields_ = [("index", _U32), ("bandwidth", _U64), ("pcie", _U64), ("rpm", _U32), ("temperature_most", _U32),
                ("temperature_slow", _U32)]


class _Statistics(ctypes.Structure):
    """D3DKMT_QUERYSTATISTICS; of its large result only the first numbers are needed."""
    _fields_ = [("kind", _U32), ("luid", _Luid), ("process", ctypes.c_void_p), ("result", _U64 * 97), ("which", _U32),
                ("rest", _U32)]


@dataclass
class Card:
    place: tuple  # (bus, device, function) on the PCI bus
    vendor: int
    name: str
    luid: tuple  # (high, low)
    memory: int = 0  # bytes of its own
    shared: int = 0  # bytes of system RAM it may use

    @property
    def counter(self):
        """How the names of Windows' memory counters for it begin."""
        return "luid_0x{:08x}_0x{:08x}_".format(self.luid[0] & 0xFFFFFFFF, self.luid[1])


def _gdi():
    return ctypes.WinDLL("gdi32")


def _query(gdi, handle, kind, data):
    """`data`, filled in; None if the card or this Windows doesn't answer that."""
    ask = _Query(handle, kind, ctypes.cast(ctypes.pointer(data), ctypes.c_void_p), ctypes.sizeof(data))
    return data if gdi.D3DKMTQueryAdapterInfo(ctypes.byref(ask)) == 0 else None


def _opened(gdi):
    """[(handle, LUID)] of every adapter; each handle must be closed."""
    ask = _Adapters(0, None)
    if gdi.D3DKMTEnumAdapters2(ctypes.byref(ask)) or not ask.count:
        return []
    found = (_Adapter * ask.count)()
    ask.list = found
    return [(a.handle, (a.luid.high, a.luid.low)) for a in found[:ask.count]] if gdi.D3DKMTEnumAdapters2(ctypes.byref(ask)) == 0 else []


def _close(gdi, handle):
    gdi.D3DKMTCloseAdapter(ctypes.byref(_U32(handle)))


def _card(gdi, handle, luid):
    kind = _query(gdi, handle, _TYPE, _U32())
    if kind is None or kind.value & _SOFTWARE:
        return None
    place, ids = _query(gdi, handle, _ADDRESS, _Address()), _query(gdi, handle, _IDS, _Ids())
    if not place or not ids:
        return None
    names, sizes = _query(gdi, handle, _NAMES, _Names()), _query(gdi, handle, _SEGMENTS, _Segments())
    return Card((place.bus, place.device, place.function), ids.vendor, names.adapter.strip() if names else "", luid,
                sizes.own if sizes else 0, sizes.shared if sizes else 0)


def cards(gdi=None):
    """[Card] of the graphics chips Windows runs, each once; [] when it won't say."""
    try:
        gdi, out = gdi or _gdi(), {}
        for handle, luid in _opened(gdi):
            try:
                card = _card(gdi, handle, luid)
            finally:
                _close(gdi, handle)
            if card:
                out.setdefault(card.place, card)
        return list(out.values())
    except (OSError, AttributeError):  # an older Windows without these calls
        return []


def counter_of(place, look=cards):
    """How the memory counters of the card at `place` are called now, or None."""
    return next((c.counter for c in look() if c.place == place), None)


class Readings:
    """The live readings of one card. Any of them can be None: not every driver gives them all."""

    FIRST = 0.2  # seconds load() watches when it is asked for the first time

    def __init__(self, place, gdi=None, clock=time.perf_counter, wait=time.sleep):
        self.gdi, self.clock, self.wait = gdi or _gdi(), clock, wait
        self.handle, self.card = None, None
        for handle, luid in _opened(self.gdi):
            card = None if self.card else _card(self.gdi, handle, luid)
            if card and card.place == place:
                self.handle, self.card = handle, card
            else:
                _close(self.gdi, handle)
        self.nodes = self._nodes() if self.card else 0
        caps = self._ask(_PERF_CAPS, _PerfCaps())
        self.top_rpm = caps.rpm if caps else 0
        slow = round(caps.temperature_slow / 10) if caps else 0
        self.slow_temp = slow if 60 <= slow <= 125 else None  # some drivers put nothing sensible there
        self._busy = None  # the last _spent()

    def _ask(self, kind, data):
        return _query(self.gdi, self.handle, kind, data) if self.handle else None

    def _statistics(self, kind, which=0):
        high, low = self.card.luid
        ask = _Statistics(kind=kind, luid=_Luid(low, high), which=which)
        return ask.result if self.gdi.D3DKMTQueryStatistics(ctypes.byref(ask)) == 0 else None

    def _nodes(self):
        found = self._statistics(0)  # the adapter: (segments, engines), four bytes each
        return min(found[0] >> 32, 64) if found else 0

    def load(self):
        """% of the time its busiest engine worked since the last call, as Task Manager shows it, or None."""
        if self._busy is None:
            self._busy = self._spent()
            self.wait(self.FIRST)
        before, self._busy = self._busy, self._spent()
        if not before or not self._busy or self._busy[0] <= before[0]:
            return None
        most = max(b - a for a, b in zip(before[1], self._busy[1]))
        return max(0, min(100, round(most * 100 / (self._busy[0] - before[0]))))

    def _spent(self):
        """(now, the seconds each engine has worked since it started), or None: never a 0 that isn't one."""
        found = [self._statistics(5, node) for node in range(self.nodes)]
        return (self.clock(), [f[0] / 1e7 for f in found]) if found and None not in found else None

    def read(self):
        """{"temp" °C, "rpm", "fan" %, "gfx", "max_gfx", "mem", "max_mem" MHz}; what the driver leaves at 0 is None, except
        a fan it has a top speed for: that one stands still."""
        perf, node = self._ask(_PERF, _Perf()), self._ask(_NODE, _Node())

        def mhz(hertz):
            return round(hertz / 1e6) or None

        turning = perf is not None and bool(perf.rpm or self.top_rpm)
        return {"temp": round(perf.temperature / 10) or None if perf else None,
                "rpm": perf.rpm if turning else None,
                "fan": min(100, round(100 * perf.rpm / self.top_rpm)) if turning and self.top_rpm else None,
                "gfx": mhz(node.hertz) if node else None, "max_gfx": mhz(node.most) if node else None,
                "mem": mhz(perf.memory_hertz) if perf else None, "max_mem": mhz(perf.memory_most) if perf else None}

    def close(self):
        if self.handle:
            _close(self.gdi, self.handle)
            self.handle = None
