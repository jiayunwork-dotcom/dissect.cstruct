from __future__ import annotations

from io import BytesIO
from unittest.mock import patch

import pytest

from dissect.cstruct.cstruct import cstruct
from dissect.cstruct.exceptions import NullPointerDereference
from dissect.cstruct.types.pointer import Pointer

from .utils import verify_compiled


def test_pointer(cs: cstruct) -> None:
    cs.pointer = cs.uint8

    ptr = cs._make_pointer(cs.uint8)
    assert issubclass(ptr, Pointer)
    assert ptr.__name__ == "uint8*"

    obj = ptr(b"\x01\xff")
    assert repr(obj) == "<uint8* @ 0x1>"

    assert obj == 1
    assert obj.dumps() == b"\x01"
    assert obj.dereference() == 255
    assert str(obj) == "255"

    with pytest.raises(NullPointerDereference):
        ptr(0, None).dereference()


def test_pointer_char(cs: cstruct) -> None:
    cs.pointer = cs.uint8

    ptr = cs._make_pointer(cs.char)
    assert ptr.__name__ == "char*"

    obj = ptr(b"\x02\x00asdf\x00")
    assert repr(obj) == "<char* @ 0x2>"

    assert obj == 2
    assert obj.dereference() == b"asdf"
    assert str(obj) == "b'asdf'"


def test_pointer_operator(cs: cstruct) -> None:
    cs.pointer = cs.uint8

    ptr = cs._make_pointer(cs.uint8)
    obj = ptr(b"\x01\x00\xff")

    assert obj == 1
    assert obj.dumps() == b"\x01"
    assert obj.dereference() == 0

    obj += 1
    assert obj == 2
    assert obj.dumps() == b"\x02"
    assert obj.dereference() == 255

    obj -= 2
    assert obj == 0

    obj += 4
    assert obj == 4

    obj -= 2
    assert obj == 2

    obj *= 12
    assert obj == 24

    obj //= 2
    assert obj == 12

    obj %= 10
    assert obj == 2

    obj **= 4
    assert obj == 16

    obj <<= 1
    assert obj == 32

    obj >>= 2
    assert obj == 8

    obj &= 2
    assert obj == 0

    obj ^= 4
    assert obj == 4

    obj |= 8
    assert obj == 12


def test_pointer_eof(cs: cstruct) -> None:
    cs.pointer = cs.uint8

    ptr = cs._make_pointer(cs.uint8)
    obj = ptr(b"\x01")

    with pytest.raises(EOFError):
        obj.dereference()


def test_pointer_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct ptrtest {
        uint32  *ptr1;
        uint32  *ptr2;
    };
    """
    cs.pointer = cs.uint16
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.ptrtest, compiled)
    assert cs.pointer is cs.uint16

    buf = b"\x04\x00\x08\x00\x01\x02\x03\x04\x05\x06\x07\x08"
    obj = cs.ptrtest(buf)

    assert repr(obj) == "<ptrtest ptr1=<uint32* @ 0x4> ptr2=<uint32* @ 0x8>>"

    assert obj.ptr1 != 0
    assert obj.ptr2 != 0
    assert obj.ptr1 != obj.ptr2
    assert obj.ptr1 == 4
    assert obj.ptr2 == 8
    assert obj.ptr1.dereference() == 0x04030201
    assert obj.ptr2.dereference() == 0x08070605

    obj.ptr1 += 2
    obj.ptr2 -= 2
    assert obj.ptr1 == obj.ptr2
    assert obj.ptr1.dereference() == obj.ptr2.dereference() == 0x06050403

    assert obj.dumps() == b"\x06\x00\x06\x00"

    with pytest.raises(NullPointerDereference):
        cs.ptrtest(b"\x00\x00\x00\x00").ptr1.dereference()


def test_pointer_struct_pointer(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };

    struct ptrtest {
        test    *ptr;
    };
    """
    cs.pointer = cs.uint16
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert verify_compiled(cs.ptrtest, compiled)
    assert cs.pointer is cs.uint16

    buf = b"\x02\x00testt\x00e\x00s\x00t\x00\x01\x02\x03\x04\x05\x06\x07lalala\x00t\x00e\x00s\x00t\x00\x00\x00"
    obj = cs.ptrtest(buf)

    assert obj.ptr != 0

    assert obj.ptr.magic == b"test"
    assert obj.ptr.wmagic == "test"
    assert obj.ptr.a == 0x01
    assert obj.ptr.b == 0x0302
    assert obj.ptr.c == 0x07060504
    assert obj.ptr.string == b"lalala"
    assert obj.ptr.wstring == "test"

    assert obj.dumps() == b"\x02\x00"

    with pytest.raises(NullPointerDereference):
        cs.ptrtest(b"\x00\x00\x00\x00").ptr.magic  # noqa: B018


def test_pointer_array(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct mainargs {
        uint8_t argc;
        char *args[4];
    }
    """
    cs.pointer = cs.uint16
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.mainargs, compiled)
    assert cs.pointer is cs.uint16

    buf = b"\x02\x09\x00\x16\x00\x00\x00\x00\x00argument one\x00argument two\x00"
    obj = cs.mainargs(buf)

    assert obj.argc == 2
    assert obj.args[2] == 0
    assert obj.args[3] == 0
    assert obj.args[0].dereference() == b"argument one"
    assert obj.args[1].dereference() == b"argument two"


def test_pointer_sys_size() -> None:
    with patch("sys.maxsize", 2**64):
        cs = cstruct()
        assert cs.pointer is cs.uint64

    with patch("sys.maxsize", 2**32):
        cs = cstruct()
        assert cs.pointer is cs.uint32

    cs = cstruct(pointer="uint16")
    assert cs.pointer is cs.uint16


def test_pointer_of_pointer(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  **ptr;
    };
    """
    cs.pointer = cs.uint8
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\x01\x02AAAA")
    assert isinstance(obj.ptr, Pointer)
    assert isinstance(obj.ptr.dereference(), Pointer)
    assert obj.ptr == 1
    assert obj.ptr.dereference() == 2
    assert obj.ptr.dereference().dereference() == 0x41414141


def test_pointer_default(cs: cstruct) -> None:
    cs.pointer = cs.uint8

    ptr = cs._make_pointer(cs.uint8)
    assert isinstance(ptr.__default__(), Pointer)
    assert ptr.__default__() == 0
    assert ptr[1].__default__() == [0]
    assert ptr[None].__default__() == []

    with pytest.raises(NullPointerDereference):
        ptr.__default__().dereference()


def test_pointer_region_struct(cs: cstruct, compiled: bool) -> None:
    """Pointers in a structure must count from the start of the record's address domain."""
    cdef = """
    struct ptrtest {
        uint32  *ptr1;
        uint32  *ptr2;
    };
    """
    cs.pointer = cs.uint16
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.ptrtest, compiled)

    # Two records, both holding the same pointer values. Record B lives at base 0x10. Its targets
    # are placed at base + value, while record A's values would resolve to completely different
    # (neighbouring) bytes if the base were ignored.
    data = bytearray(0x30)
    data[0x00:0x04] = b"\x04\x00\x08\x00"
    data[0x04:0x08] = b"\x01\x02\x03\x04"
    data[0x08:0x0C] = b"\x05\x06\x07\x08"
    data[0x10:0x14] = b"\x04\x00\x08\x00"
    data[0x14:0x18] = b"\x11\x12\x13\x14"
    data[0x18:0x1C] = b"\x15\x16\x17\x18"

    stream = BytesIO(bytes(data))
    stream.seek(0x00)
    rec_a = cs.ptrtest.read(stream, region=(0x00, 0x04))
    stream.seek(0x10)
    rec_b = cs.ptrtest.read(stream, region=(0x10, 0x04))

    # Pointer integers and serialization keep the raw on-disk value.
    assert rec_a.ptr1 == rec_b.ptr1 == 4
    assert rec_a.ptr2 == rec_b.ptr2 == 8
    assert rec_a.dumps() == b"\x04\x00\x08\x00"

    assert rec_a.ptr1.dereference() == 0x04030201
    assert rec_a.ptr2.dereference() == 0x08070605
    assert rec_b.ptr1.dereference() == 0x14131211
    assert rec_b.ptr2.dereference() == 0x18171615

    # Pointer arithmetic keeps the region of the pointer it was derived from.
    derived = rec_b.ptr1 + 0
    assert derived.dereference() == 0x14131211


def test_pointer_region_char(cs: cstruct, compiled: bool) -> None:
    """A char pointer is a null-terminated string read at ``base + value``."""
    cdef = """
    struct mainargs {
        uint8_t argc;
        char   *args[2];
    };
    """
    cs.pointer = cs.uint16
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.mainargs, compiled)

    data = bytearray(0x40)
    base = 0x08
    # argc at base, args[0] at base+1, args[1] at base+3.
    data[base + 0] = 0x02
    data[base + 1 : base + 3] = (0x10).to_bytes(2, "little")
    data[base + 3 : base + 5] = (0x14).to_bytes(2, "little")
    data[base + 0x10 : base + 0x10 + 4] = b"one\x00"
    data[base + 0x14 : base + 0x14 + 4] = b"two\x00"

    obj = cs.mainargs.reads(bytes(data), region=(base, 5))
    assert obj.argc == 2
    assert obj.args[0] == 0x10
    assert obj.args[1] == 0x14
    assert obj.args[0].dereference() == b"one"
    assert obj.args[1].dereference() == b"two"
