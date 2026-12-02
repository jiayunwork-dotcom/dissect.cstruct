from __future__ import annotations

import functools
from io import BytesIO
from typing import TYPE_CHECKING, Any, BinaryIO, ClassVar, TypeVar

from dissect.cstruct.exceptions import ArraySizeError
from dissect.cstruct.expression import Expression
from dissect.cstruct.region import RegionStream, eof_error, validate_region
from dissect.cstruct.source_layout import (
    attach_source_span,
    begin_source_layout,
    end_source_layout,
    get_source_span,
    require_source_span,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from typing_extensions import Self

    from dissect.cstruct.cstruct import cstruct


EOF = -0xE0F  # Negative counts are illegal anyway, so abuse that for our EOF sentinel


class MetaType(type):
    """Base metaclass for cstruct type classes."""

    cs: cstruct
    """The cstruct instance this type class belongs to."""
    size: int | None
    """The size of the type in bytes. Can be ``None`` for dynamic sized types."""
    dynamic: bool
    """Whether or not the type is dynamically sized."""
    alignment: int | None
    """The alignment of the type in bytes. A value of ``None`` will be treated as 1-byte aligned."""

    # This must be the actual type, but since Array is a subclass of BaseType, we correct this at the bottom of the file
    ArrayType: type[BaseArray] = "Array"
    """The array type for this type class."""

    def __call__(cls, *args, **kwargs) -> Self:  # type: ignore
        """Adds support for ``TypeClass(bytes | file-like object)`` parsing syntax."""
        # TODO: add support for Type(cs) API to create new bounded type classes, similar to the old API?
        if len(args) == 1 and not isinstance(args[0], cls):
            stream = args[0]

            if _is_readable_type(stream):
                return cls._read(stream)

            if issubclass(cls, bytes) and isinstance(stream, bytes) and len(stream) == cls.size:
                # Shortcut for char/bytes type
                return type.__call__(cls, *args, **kwargs)

            if _is_buffer_type(stream):
                return cls.reads(stream)

        return type.__call__(cls, *args, **kwargs)

    def __getitem__(cls, num_entries: int | Expression | None) -> type[BaseArray]:
        """Create a new array with the given number of entries."""
        return cls.cs._make_array(cls, num_entries)

    def __bool__(cls) -> bool:
        """Type class is always truthy."""
        return True

    def __len__(cls) -> int:
        """Return the byte size of the type."""
        if cls.size is None:
            raise TypeError("Dynamic size")

        return cls.size

    def __default__(cls) -> Self:  # type: ignore
        """Return the default value of this type."""
        return cls()

    def reads(
        cls,
        data: bytes | memoryview | bytearray,
        region: tuple[int, int] | None = None,
        source_layout: bool = False,
    ) -> Self:  # type: ignore
        """Parse the given data from a bytes-like object.

        Args:
            data: Bytes-like object to parse.
            region: Optional ``(base, length)`` address domain, in bytes of the original input.
                When given, parsing starts at ``base`` and no byte outside the half-open interval
                ``[base, base + length)`` can be consumed. Pointer values are still stored as read,
                but are dereferenced relative to ``base``.
            source_layout: Record the byte positions values are actually read from. The parsed value
                gains a :meth:`source_spans` query; positions are half-open offsets from byte 0 of
                ``data``. Recording adds no extra reads or seeks and never re-encodes the value.

        Returns:
            The parsed value of this type.

        Raises:
            ValueError: If ``region`` is not a ``(base, length)`` pair of valid integers.
        """
        bounds = validate_region(region)
        stream = BytesIO(data)

        if bounds is None:
            if not source_layout:
                return cls._read(stream)
            start = stream.tell()
            token = begin_source_layout()
            try:
                obj = cls._read(stream)
                attach_source_span(obj, (start, stream.tell()))
                return obj
            finally:
                end_source_layout(token)

        base, length = bounds
        return cls._read_in_region(stream, base, length, base, source_layout=source_layout)

    def read(
        cls,
        obj: BinaryIO | bytes | memoryview | bytearray,
        region: tuple[int, int] | None = None,
        source_layout: bool = False,
    ) -> Self:  # type: ignore
        """Parse the given data.

        Args:
            obj: Data to parse. Can be a bytes-like object or a file-like object.
            region: Optional ``(base, length)`` address domain, in bytes of the original input.
                The stream's current position must lie inside the half-open interval
                ``[base, base + length)``. Bytes outside the domain are never consumed and
                pointers are dereferenced relative to ``base``.
            source_layout: Record the byte positions values are actually read from. The parsed value
                gains a :meth:`source_spans` query with half-open offsets in the original input.
                Recording adds no extra reads or seeks and never re-encodes the value.

        Returns:
            The parsed value of this type.

        Raises:
            ValueError: If ``region`` is invalid, or the current stream position is not inside it.
        """
        bounds = validate_region(region)

        if _is_buffer_type(obj):
            return cls.reads(obj, region=bounds, source_layout=source_layout)

        if not _is_readable_type(obj):
            raise TypeError("Invalid object type")

        if bounds is None:
            if not source_layout:
                return cls._read(obj)
            start = obj.tell()
            token = begin_source_layout()
            try:
                parsed = cls._read(obj)
                attach_source_span(parsed, (start, obj.tell()))
                return parsed
            finally:
                end_source_layout(token)

        base, length = bounds
        return cls._read_in_region(obj, base, length, obj.tell(), source_layout=source_layout)

    def _read_in_region(
        cls,
        stream: BinaryIO,
        base: int,
        length: int,
        start: int,
        source_layout: bool = False,
    ) -> Self:  # type: ignore
        """Read from ``stream`` inside a bounded region, starting at ``start``."""
        if not base <= start < base + length:
            raise ValueError(
                f"Entry position 0x{start:x} is outside region "
                f"[0x{base:x}, 0x{base + length:x}) (base={base}, length={length})"
            )

        bounded = RegionStream(stream, base, length)
        bounded.seek(start)

        token = begin_source_layout() if source_layout else None
        try:
            try:
                parsed = cls._read(bounded)
            except EOFError as e:
                raise eof_error(bounded, e) from None

            if source_layout:
                # RegionStream.tell() reports absolute positions in the original input.
                attach_source_span(parsed, (start, bounded.tell()))
            return parsed
        finally:
            if token is not None:
                end_source_layout(token)

    def write(cls, stream: BinaryIO, value: Any) -> int:
        """Write a value to a writable file-like object.

        Args:
            stream: File-like objects that supports writing.
            value: Value to write.

        Returns:
            The amount of bytes written.
        """
        return cls._write(stream, value)

    def dumps(cls, value: Any) -> bytes:
        """Dump a value to a byte string.

        Args:
            value: Value to dump.

        Returns:
            The raw bytes of this type.
        """
        out = BytesIO()
        cls._write(out, value)
        return out.getvalue()

    def _read(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> Self:  # type: ignore
        """Internal function for reading value.

        Must be implemented per type.

        Args:
            stream: The stream to read from.
            context: Optional reading context.
        """
        raise NotImplementedError

    def _read_array(cls, stream: BinaryIO, count: int, context: dict[str, Any] | None = None) -> list[Self]:  # type: ignore
        """Internal function for reading array values.

        Allows type implementations to do optimized reading for their type.

        Args:
            stream: The stream to read from.
            count: The amount of values to read.
            context: Optional reading context.
        """
        if count == EOF:
            result = []
            while not _is_eof(stream):
                result.append(cls._read(stream, context))
            return result

        return [cls._read(stream, context) for _ in range(count)]

    def _read_0(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> list[Self]:
        """Internal function for reading null-terminated data.

        "Null" is type specific, so must be implemented per type.

        Args:
            stream: The stream to read from.
            context: Optional reading context.
        """
        raise NotImplementedError

    def _write(cls, stream: BinaryIO, data: Any) -> int:
        raise NotImplementedError

    def _write_array(cls, stream: BinaryIO, array: list[Self]) -> int:  # type: ignore
        """Internal function for writing arrays.

        Allows type implementations to do optimized writing for their type.

        Args:
            stream: The stream to read from.
            array: The array to write.
        """
        return sum(cls._write(stream, entry) for entry in array)

    def _write_0(cls, stream: BinaryIO, array: list[Self]) -> int:  # type: ignore
        """Internal function for writing null-terminated arrays.

        Allows type implementations to do optimized writing for their type.

        Args:
            stream: The stream to read from.
            array: The array to write.
        """
        return cls._write_array(stream, [*array, cls.__default__()])


class _overload:
    """Descriptor to use on the ``write`` and ``dumps`` methods on cstruct types.

    Allows for calling these methods on both the type and instance.

    Example:
        >>> int32.dumps(123)
        b'\\x7b\\x00\\x00\\x00'
        >>> int32(123).dumps()
        b'\\x7b\\x00\\x00\\x00'
    """

    def __init__(self, func: Callable[..., Any]) -> None:
        self.func = func

    def __get__(self, instance: BaseType | None, owner: type[BaseType]) -> Callable[[], bytes]:
        if instance is None:
            return functools.partial(self.func, owner)
        return functools.partial(self.func, instance.__class__, value=instance)


class BaseType(metaclass=MetaType):
    """Base class for cstruct type classes."""

    dumps = _overload(MetaType.dumps)
    write = _overload(MetaType.write)

    def source_spans(self) -> list[tuple[str, int, int]]:
        """Return the source positions this value was read from.

        Every call returns a fresh list of ``(path, start, end)`` tuples with half-open byte
        offsets into the original input. A scalar, plain array or union reports a single entry
        with an empty path. Structures override this method to expand their fields recursively.

        Raises:
            ValueError: If this value was not read with ``source_layout=True``.
        """
        return [("", *require_source_span(self))]

    def __len__(self) -> int:
        """Return the byte size of the type."""
        if self.__class__.size is None:
            raise TypeError("Dynamic size")

        return self.__class__.size


T = TypeVar("T", bound=BaseType)


class BaseArray(BaseType):
    """Implements a fixed or dynamically sized array type.

    Example:
        When using the default C-style parser, the following syntax is supported:

            x[3] -> 3 -> static length.
            x[] -> None -> null-terminated.
            x[expr] -> expr -> dynamic length.
    """

    type: ClassVar[type[BaseType]]
    num_entries: ClassVar[int | Expression | None]
    null_terminated: ClassVar[bool]

    @classmethod
    def __default__(cls) -> BaseType:
        return type.__call__(
            cls, [cls.type.__default__()] * (cls.num_entries if isinstance(cls.num_entries, int) else 0)
        )

    @classmethod
    def _read(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> list[BaseType]:
        if cls.null_terminated:
            return cls.type._read_0(stream, context)

        if isinstance(cls.num_entries, int):
            num = max(0, cls.num_entries)
        elif cls.num_entries is None:
            num = EOF
        elif isinstance(cls.num_entries, Expression):
            try:
                num = max(0, cls.num_entries.evaluate(cls.cs, context))
            except Exception:
                if cls.num_entries.expression != "EOF":
                    raise
                num = EOF

        return cls.type._read_array(stream, num, context)

    @classmethod
    def _write(cls, stream: BinaryIO, data: list[Any]) -> int:
        if cls.null_terminated:
            return cls.type._write_0(stream, data)

        if not cls.dynamic and cls.num_entries != (actual_size := len(data)):
            raise ArraySizeError(f"Expected static array size {cls.num_entries}, got {actual_size} instead.")

        return cls.type._write_array(stream, data)


class Array(list[T], BaseArray):
    @classmethod
    def _read(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> list[T]:
        return cls(super()._read(stream, context))

    def source_spans(self) -> list[tuple[str, int, int]]:
        # An array of structures is expanded by index; every other array is one plain span.
        from dissect.cstruct.types.structure import Structure, Union

        entry_type = self.__class__.type
        if not self or not issubclass(entry_type, Structure) or issubclass(entry_type, Union):
            return super().source_spans()

        spans: list[tuple[str, int, int]] = []
        for index, entry in enumerate(self):
            prefix = f"[{index}]"
            for path, start, end in entry.source_spans():
                spans.append((f"{prefix}.{path}" if path else prefix, start, end))
        return spans


def _is_readable_type(value: object) -> bool:
    return hasattr(value, "read")


def _is_buffer_type(value: object) -> bool:
    return isinstance(value, (bytes, memoryview, bytearray))


def _is_eof(stream: BinaryIO) -> bool:
    """Check if the stream has reached EOF."""
    pos = stream.tell()
    stream.read(1)

    if stream.tell() == pos:
        return True

    stream.seek(pos)
    return False


# As mentioned in the BaseType class, we correctly set the type here
MetaType.ArrayType = Array
