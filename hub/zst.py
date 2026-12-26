"""Reading a .zst file: with Python's own module (3.14 or newer), else with the zstandard package Ubuntu has
(python3-zstandard). With neither, such a file counts as one that can't be read just now."""
import io

try:
    from compression import zstd
    ZstdError = zstd.ZstdError
except ImportError:
    zstd = None
    try:
        import zstandard
        ZstdError = zstandard.ZstdError
    except ImportError:
        zstandard, ZstdError = None, OSError


def open_at(path, pos):
    """The uncompressed data from `pos` on, as a file to read lines from."""
    if zstd:
        f = zstd.open(path, "rb")
        f.seek(pos)
        return f
    if not zstandard:
        raise OSError("no zstd reader")
    raw = open(path, "rb")
    f = io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True, closefd=True))
    while pos > 0:
        skipped = len(f.read(min(pos, 1 << 20)))
        if not skipped:
            break
        pos -= skipped
    return f
