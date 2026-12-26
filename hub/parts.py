"""Working out the processor's kinds of core and the network adapter to show, from what winperf.py or linux.py read."""
from .system import LINUX

VIRTUAL = ("vethernet", "vmware", "virtualbox", "loopback", "local area connection*", "bluetooth", "vpn",
           "tailscale", "wireguard", "openvpn", "hyper-v")


def kinds_from_cores(cores):
    """cores: (efficiency class, [logical processors]). The higher class is the performance cores."""
    top = max((c for c, _ in cores), default=0)
    hybrid = len({c for c, _ in cores}) > 1
    found, counts = {}, {}
    for efficiency, threads in sorted(cores, key=lambda c: c[1][:1]):
        kind = ("P" if efficiency == top else "E") if hybrid else ""
        number = counts.get(kind, 0)
        counts[kind] = number + 1
        for thread in threads:
            found[thread] = (kind, number)
    return [found.get(i, ("", 0)) for i in range(len(found))]


def pick_adapter(stats, physical):
    """The adapter to show: stats {name: (up, speed)}, physical {connection name: description} from
    WMI or /sys (empty until it has answered). A connected wired one first."""
    def real(name):
        if physical:
            return name in physical
        return not any(word in name.lower() for word in VIRTUAL)

    def wired(name):
        return "ethernet" in name.lower() or LINUX and name.startswith(("en", "eth"))

    names = [n for n in stats if real(n)]
    names.sort(key=lambda n: (not stats[n][0], not wired(n), n))
    return names[0] if names else None
