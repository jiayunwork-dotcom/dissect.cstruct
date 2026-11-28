from __future__ import annotations

from typing import TYPE_CHECKING, Any, BinaryIO, Generic, TypeVar

from dissect.cstruct.exceptions import NullPointerDereference
from dissect.cstruct.region import pointer_origin, pointer_target_stream, stream_lock
from dissect.cstruct.types.base import BaseType
from dissect.cstruct.types.char import Char
from dissect.cstruct.types.void import Void

if TYPE_CHECKING:
    from typing_extensions import Self

T = TypeVar("T", bound=BaseType)


class Pointer(int, BaseType, Generic[T]):
    """Pointer to some other type.

    The integer value of a pointer is exactly the value that was read from (or written to) the
    input. Dereferencing it reads the target type at the pointer value, relative to the base of the
    region the pointer was parsed in. The stream is left at its original position afterwards,
    whether the dereference succeeded or failed.
    """

    type: type[T]
    _stream: BinaryIO | None
    _region_base: int
    _context: dict[str, Any] | None
    _value: T | None

    def __new__(cls, value: int, stream: BinaryIO | None, context: dict[str, Any] | None = None) -> Self:
        obj = super().__new__(cls, value)
        obj._stream, obj._region_base = pointer_origin(stream)
        obj._context = context
        obj._value = None
        return obj

    def __repr__(self) -> str:
        return f"<{self.type.__name__}* @ {self:#x}>"

    def __str__(self) -> str:
        return str(self.dereference())

    def __getattr__(self, attr: str) -> Any:
        return getattr(self.dereference(), attr)

    def __add__(self, other: int) -> Self:
        return self._derive(int.__add__(self, other))

    def __sub__(self, other: int) -> Self:
        return self._derive(int.__sub__(self, other))

    def __mul__(self, other: int) -> Self:
        return self._derive(int.__mul__(self, other))

    def __floordiv__(self, other: int) -> Self:
        return self._derive(int.__floordiv__(self, other))

    def __mod__(self, other: int) -> Self:
        return self._derive(int.__mod__(self, other))

    def __pow__(self, other: int) -> Self:
        return self._derive(int.__pow__(self, other))

    def __lshift__(self, other: int) -> Self:
        return self._derive(int.__lshift__(self, other))

    def __rshift__(self, other: int) -> Self:
        return self._derive(int.__rshift__(self, other))

    def __and__(self, other: int) -> Self:
        return self._derive(int.__and__(self, other))

    def __xor__(self, other: int) -> Self:
        return self._derive(int.__xor__(self, other))

    def __or__(self, other: int) -> Self:
        return self._derive(int.__or__(self, other))

    def _derive(self, value: int) -> Self:
        """Create a pointer with a new value that keeps this pointer's origin and region."""
        obj = type.__call__(self.__class__, value, None, self._context)
        obj._stream = self._stream
        obj._region_base = self._region_base
        return obj

    @classmethod
    def __default__(cls) -> Self:
        return cls.__new__(cls, cls.cs.pointer.__default__(), None, None)

    @classmethod
    def _read(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> Self:
        return cls.__new__(cls, cls.cs.pointer._read(stream, context), stream, context)

    @classmethod
    def _write(cls, stream: BinaryIO, data: int) -> int:
        return cls.cs.pointer._write(stream, data)

    def dereference(self) -> T:
        if self == 0 or self._stream is None:
            raise NullPointerDereference

        if self._value is None and not issubclass(self.type, Void):
            self._value = self._dereference()

        return self._value

    def _dereference(self) -> T:
        """Read the target value from the original input at ``base + value``.

        The stream position is restored even if reading fails. A failed read is never cached, so a
        later dereference (or a read of another target) is unaffected.
        """
        stream = self._stream
        offset = self._region_base + int(self)
        # Targets can contain pointers of their own, which must resolve in the same region.
        target_stream = pointer_target_stream(stream, self._region_base)

        with stream_lock(stream):
            position = stream.tell()
            try:
                stream.seek(offset)

                if issubclass(self.type, Char):
                    # This assumes that a char pointer is a null-terminated string.
                    return self.type._read_0(target_stream, self._context)
                return self.type._read(target_stream, self._context)
            finally:
                stream.seek(position)
