from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

# Holds the active recorder while a read with ``source_layout=True`` is running. The recorder itself
# is stateless; all positions are observed through the stream, so nested types only have to check
# whether a recorder is active. The variable is reset around unions because their members are parsed
# from an isolated copy of the bytes and must never report positions against that copy.
_ACTIVE: ContextVar[SourceRecorder | None] = ContextVar("cstruct_source_layout", default=None)


class SourceRecorder:
    """Marker for a read that records the byte positions values were read from.

    The recorder intentionally holds no state: stream positions are queried at the boundaries of each
    field read, so enabling source layout never performs an extra read or seek on the input stream.
    """


def source_layout_active() -> SourceRecorder | None:
    """Return the active :class:`SourceRecorder`, or ``None`` when source layout is disabled."""
    return _ACTIVE.get()


def begin_source_layout() -> Any:
    """Activate source layout recording and return the context token used to reset it."""
    return _ACTIVE.set(SourceRecorder())


def end_source_layout(token: Any) -> None:
    """Reset source layout recording to the state represented by ``token``."""
    _ACTIVE.reset(token)


@contextmanager
def suspend_source_layout() -> Iterator[None]:
    """Temporarily disable source layout recording for the duration of the block.

    Unions parse every member from an isolated buffer. Those member reads must not be recorded as
    positions in the original input, so union member parsing runs with recording suspended.
    """
    token = _ACTIVE.set(None)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def attach_source_span(value: Any, span: tuple[int, int]) -> None:
    """Attach the half-open ``(start, end)`` position ``value`` was read from.

    Every cstruct value instance can carry private attributes, so the span is stored on the value
    itself. A failed attach never breaks a successful read.
    """
    try:
        object.__setattr__(value, "__source_span__", span)
    except (AttributeError, TypeError):
        pass


def get_source_span(value: Any) -> tuple[int, int] | None:
    """Return the ``(start, end)`` span recorded on a value, if any."""
    return getattr(value, "__source_span__", None)


def require_source_span(value: Any) -> tuple[int, int]:
    """Return the recorded span of ``value`` or raise ``ValueError`` if it has none."""
    span = get_source_span(value)
    if span is None:
        raise ValueError(
            f"{value!r} has no recorded source positions: read it with source_layout=True before "
            "querying its layout"
        )
    return span


def attach_field_spans(structure: Any, spans: dict[str, tuple[int, int]]) -> None:
    """Attach the per-field position map of a structure read with source layout enabled."""
    object.__setattr__(structure, "__source_fields__", spans)


def get_field_spans(structure: Any) -> dict[str, tuple[int, int]] | None:
    """Return the per-field position map recorded on a structure, if any."""
    return getattr(structure, "__source_fields__", None)


def require_field_spans(structure: Any) -> dict[str, tuple[int, int]]:
    """Return the per-field position map of ``structure`` or raise ``ValueError`` if it has none."""
    spans = get_field_spans(structure)
    if spans is None:
        raise ValueError(
            f"{structure!r} has no recorded source positions: read it with source_layout=True "
            "before requesting its layout"
        )
    return spans
