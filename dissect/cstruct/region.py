from __future__ import annotations

import io
import threading
import weakref
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from typing import BinaryIO


# Pointers are dereferenced lazily, long after the input was parsed. Multiple records can be read
# from the same stream and dereferenced concurrently, so every operation that temporarily moves
# the stream position must run under a lock that is shared by all views on that stream.
_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_LOCKS_GUARD = threading.Lock()
_FALLBACK_LOCK = threading.RLock()


def stream_lock(stream: object) -> threading.RLock:
    """Return the lock associated with a stream.

    The lock is shared by all bounded views wrapping the same underlying stream, so a dereference
    can atomically save the position, seek, read and restore the position.
    """
    try:
        with _LOCKS_GUARD:
            lock = _LOCKS.get(stream)
            if lock is None:
                lock = threading.RLock()
                _LOCKS[stream] = lock
            return lock
    except TypeError:
        # Streams that are not weak-referenceable or not hashable fall back to a global lock.
        return _FALLBACK_LOCK


class RegionStream:
    """A stream view bounded to the half-open byte interval ``[base, base + length)``.

    Positions reported by :meth:`tell` and accepted by :meth:`seek` are absolute positions in the
    original input stream. Reads are clamped to the region, so a bounded type can never consume
    bytes from a neighbouring record, even if the underlying stream contains them.
    """

    def __init__(self, stream: BinaryIO, base: int, length: int):
        self.stream = stream
        self.base = base
        self.length = length
        self.end = base + length

        # Bookkeeping used to build precise EOF errors.
        self.last_read_offset: int | None = None
        self.last_read_size: int | None = None

    def tell(self) -> int:
        return self.stream.tell()

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self.stream.seek(offset, whence)

    def read(self, size: int | None = -1) -> bytes:
        position = self.stream.tell()
        self.last_read_offset = position
        self.last_read_size = size

        # Never read bytes that live before the region or at/after its end. A position outside the
        # region has no readable bytes, which makes the caller raise EOFError.
        if position < self.base or position >= self.end:
            return b""

        remaining = self.end - position
        if size is None or size < 0 or size > remaining:
            size = remaining

        return self.stream.read(size)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def __getattr__(self, attr: str) -> Any:
        # Delegate any remaining stream API (e.g. ``name`` or ``fileno``) to the underlying stream.
        return getattr(self.stream, attr)


class BufferView:
    """A stream view over an in-memory buffer that remembers where pointers should resolve.

    Unions parse their members from an isolated copy of their bytes. Pointer members must still
    resolve against the original input (and its region), so the buffer view carries the stream that
    pointers should use. Pointer values themselves keep being read from the buffer, which is what
    makes reinterpreting the same bytes after a union modification work.
    """

    def __init__(self, data: bytes, pointer_stream: object | None = None):
        self._io = io.BytesIO(data)
        self.pointer_stream = pointer_stream

    def tell(self) -> int:
        return self._io.tell()

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self._io.seek(offset, whence)

    def read(self, size: int | None = -1) -> bytes:
        return self._io.read(-1 if size is None else size)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._io, attr)


class AnchoredStream:
    """A delegating stream view that only carries a region base.

    When a pointer target is read, any pointers inside that target must resolve against the same
    original input and region base. This view forwards all stream operations unchanged (targets may
    legitimately live outside the record) while carrying the base for nested pointer resolution.
    """

    def __init__(self, stream: Any, base: int):
        self.stream = stream
        self.base = base

    def tell(self) -> int:
        return self.stream.tell()

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self.stream.seek(offset, whence)

    def read(self, size: int | None = -1) -> bytes:
        return self.stream.read(-1 if size is None else size)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def __getattr__(self, attr: str) -> Any:
        return getattr(self.stream, attr)


def pointer_target_stream(stream: object, base: int) -> object:
    """Wrap ``stream`` so nested pointer resolution sees ``base``.

    Only wraps plain streams; region and buffer views already carry their base.
    """
    if base == 0 or isinstance(stream, (RegionStream, BufferView, AnchoredStream)):
        return stream
    return AnchoredStream(stream, base)


def pointer_origin(stream: object) -> tuple[Any, int]:
    """Return the original input stream and region base a pointer parsed from ``stream`` resolves against.

    Region and buffer views are unwrapped until the original input stream is reached. The bases of
    all nested views are accumulated, so ``base + pointer_value`` is an absolute offset in the
    original input.
    """
    if stream is None:
        return None, 0

    if isinstance(stream, BufferView):
        if stream.pointer_stream is None:
            # A standalone union created without an original input: resolve inside the buffer,
            # like pointers did before bounded reads existed.
            return stream, 0
        return pointer_origin(stream.pointer_stream)

    if isinstance(stream, AnchoredStream):
        anchor, base = pointer_origin(stream.stream)
        return anchor, stream.base + base

    if isinstance(stream, RegionStream):
        anchor, base = pointer_origin(stream.stream)
        return anchor, stream.base + base

    return stream, 0


def validate_region(region: object) -> tuple[int, int] | None:
    """Validate and normalize a ``region=(base, length)`` argument.

    Args:
        region: ``None`` or a two-element sequence of integers.

    Returns:
        ``None`` if no region was given, otherwise the validated ``(base, length)`` tuple.

    Raises:
        ValueError: If the region is malformed, the base is negative or the length is not positive.
    """
    if region is None:
        return None

    try:
        base, length = region  # type: ignore[misc]
    except (TypeError, ValueError):
        raise ValueError(f"Invalid region {region!r}: expected a (base, length) pair") from None

    # bool is a subclass of int, but ``region=(True, 1)`` is almost certainly a mistake.
    if isinstance(base, bool) or not isinstance(base, int) or base < 0:
        raise ValueError(f"Invalid region base {base!r}: expected a non-negative integer")

    if isinstance(length, bool) or not isinstance(length, int) or length <= 0:
        raise ValueError(f"Invalid region length {length!r}: expected a positive integer")

    return base, length


def eof_error(stream: RegionStream, cause: EOFError | None = None) -> EOFError:
    """Build an ``EOFError`` that identifies the region and the absolute position of the failure."""
    position = stream.last_read_offset
    if position is None:
        position = stream.stream.tell()

    size = stream.last_read_size
    if size is not None and size >= 0:
        action = f"read of {size} bytes at absolute offset 0x{position:x} (ends at 0x{position + size:x})"
    else:
        action = f"read at absolute offset 0x{position:x}"

    message = (
        f"{action} exceeds region [0x{stream.base:x}, 0x{stream.end:x}) "
        f"(base={stream.base}, length={stream.length})"
    )
    if cause is not None and str(cause):
        message = f"{message}: {cause}"

    return EOFError(message)
