from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from dissect.cstruct import cstruct, dumpstruct

from .utils import verify_compiled

if TYPE_CHECKING:
    pass


# ---------------------------------------------------------------------------
# Basic field positions and the alignment fixtures
# ---------------------------------------------------------------------------


def test_source_layout_basic(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;
        uint64  b;
        uint16  c;
    };
    """
    cs.load(cdef, compiled=compiled)
    assert verify_compiled(cs.test, compiled)

    buf = bytes(range(14))
    obj = cs.test.reads(buf, source_layout=True)

    assert obj.source_spans() == [("a", 0, 4), ("b", 4, 12), ("c", 12, 14)]
    # Every call returns an independent list of tuples.
    first = obj.source_spans()
    second = obj.source_spans()
    assert first == second
    assert first is not second
    assert all(isinstance(span, tuple) and len(span) == 3 for span in first)


def test_source_layout_skips_alignment_padding(cs: cstruct, compiled: bool) -> None:
    # Mirrors the alignment fixture in tests/test_align.py::test_align_struct.
    cdef = """
    struct test {
        uint32  a;  // 0x00
        uint64  b;  // 0x08
        uint16  c;  // 0x10
        uint32  d;  // 0x14
        uint8   e;  // 0x18
        uint16  f;  // 0x1a
    };
    """
    cs.load(cdef, compiled=compiled, align=True)
    assert verify_compiled(cs.test, compiled)

    buf = bytes.fromhex(
        """
        00 00 00 00 00 00 00 00  08 00 00 00 00 00 00 00
        10 00 00 00 14 00 00 00  18 00 1a 00 00 00 00 00
        """
    )
    obj = cs.test.reads(buf, source_layout=True)

    assert obj.source_spans() == [
        ("a", 0x00, 0x04),
        ("b", 0x08, 0x10),
        ("c", 0x10, 0x12),
        ("d", 0x14, 0x18),
        ("e", 0x18, 0x19),
        ("f", 0x1A, 0x1C),
    ]


def test_source_layout_dynamic_aligned(cs: cstruct, compiled: bool) -> None:
    # Mirrors tests/test_align.py::test_align_dynamic (trimmed to the first dynamic stretch).
    cdef = """
    struct test {
        uint8   a;
        uint16  b[a];
        uint32  c;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)
    assert verify_compiled(cs.test, compiled)

    buf = bytes.fromhex("06 00 02 00 04 00 06 00 08 00 0a 00 0c 00 00 00 10 00 00 00")
    obj = cs.test.reads(buf, source_layout=True)

    # a at [0,1); padding [1,2) skipped; b [2,14); padding [14,16) skipped; c [16,20).
    assert obj.source_spans() == [("a", 0, 1), ("b", 2, 14), ("c", 16, 20)]


def test_source_layout_compiled_matches_interpreted(cs: cstruct) -> None:
    cdef = """
    struct inner {
        uint32 kind;
        uint32 val;
    };

    struct outer {
        char     magic[4];
        uint32   plain[3];
        uint32   empty[0];
        inner    head;
        inner    items[2];
        uint8    n;
        char     blob[n];
        uint32  *ptr;
        uint16   tail[];
    };
    """

    def build() -> bytes:
        data = bytearray(64)

        def put(start: int, blob: bytes) -> None:
            data[start : start + len(blob)] = blob

        put(0, b"MAGIC")
        put(4, (10).to_bytes(4, "little"))
        put(8, (11).to_bytes(4, "little"))
        put(12, (12).to_bytes(4, "little"))
        # empty[0] at 16
        put(16, (7).to_bytes(4, "little"))
        put(20, (0x11223344).to_bytes(4, "little"))
        put(24, (1).to_bytes(4, "little"))
        put(28, (2).to_bytes(4, "little"))
        put(32, (3).to_bytes(4, "little"))
        put(36, (4).to_bytes(4, "little"))
        put(40, b"\x03")
        put(41, b"abc")
        put(44, (99).to_bytes(4, "little"))
        put(48, (5).to_bytes(2, "little"))
        put(50, (6).to_bytes(2, "little"))
        put(52, b"\x00\x00")
        return bytes(data)

    data = build()
    spans = None
    for compiled in (False, True):
        local = cstruct(pointer="uint32")
        local.load(cdef, compiled=compiled)
        assert verify_compiled(local.outer, compiled)
        obj = local.outer.reads(data, source_layout=True)
        got = obj.source_spans()
        if spans is None:
            spans = got
        else:
            assert got == spans

    assert spans == [
        ("magic", 0, 4),
        ("plain", 4, 16),
        ("empty", 16, 16),
        ("head.kind", 16, 20),
        ("head.val", 20, 24),
        ("items[0].kind", 24, 28),
        ("items[0].val", 28, 32),
        ("items[1].kind", 32, 36),
        ("items[1].val", 36, 40),
        ("n", 40, 41),
        ("blob", 41, 44),
        ("ptr", 44, 48),
        ("tail", 48, 54),
    ]


# ---------------------------------------------------------------------------
# Nested structures, arrays, unions, bit fields and pointers
# ---------------------------------------------------------------------------


def test_source_layout_nested_and_structure_arrays(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct inner {
        uint32 kind;
        uint32 val;
    };

    struct outer {
        inner head;
        inner items[2];
    };
    """
    cs.load(cdef, compiled=compiled)
    assert verify_compiled(cs.outer, compiled)

    buf = b"".join(
        [
            (7).to_bytes(4, "little"),
            (8).to_bytes(4, "little"),
            (1).to_bytes(4, "little"),
            (2).to_bytes(4, "little"),
            (3).to_bytes(4, "little"),
            (4).to_bytes(4, "little"),
        ]
    )
    obj = cs.outer.reads(buf, source_layout=True)

    assert obj.source_spans() == [
        ("head.kind", 0, 4),
        ("head.val", 4, 8),
        ("items[0].kind", 8, 12),
        ("items[0].val", 12, 16),
        ("items[1].kind", 16, 20),
        ("items[1].val", 20, 24),
    ]


def test_source_layout_plain_and_empty_arrays(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  many[3];
        uint32  none[0];
        char    bytes[4];
    };
    """
    cs.load(cdef, compiled=compiled)

    buf = b"\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00abcd"
    obj = cs.test.reads(buf, source_layout=True)

    assert obj.source_spans() == [
        ("many", 0, 12),
        ("none", 12, 12),
        ("bytes", 12, 16),
    ]


def test_source_layout_union_is_one_span(cs: cstruct, compiled: bool) -> None:
    cdef = """
    union slot {
        uint32 u32;
        uint16 u16[2];
    };

    struct rec {
        uint16  tag;
        slot    value;
        char    tail[2];
    };
    """
    cs.load(cdef, compiled=compiled)

    data = b"\x01\x00\x08\x00\x00\x00\xff\xff"
    obj = cs.rec.reads(data, source_layout=True)

    # The union names one whole interval (4 bytes); its members are not expanded.
    assert obj.source_spans() == [("tag", 0, 2), ("value", 2, 6), ("tail", 6, 8)]

    # A union read on its own reports a single, empty-path span.
    union = cs.slot.reads(b"\x01\x00\x00\x00", source_layout=True)
    assert union.source_spans() == [("", 0, 4)]


def test_source_layout_bit_fields_share_storage_unit(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;
        uint16  b:4;
        uint16  c:4;
        uint16  d:4;
        uint32  e;
    };
    """
    cs.load(cdef, compiled=compiled)
    assert verify_compiled(cs.test, compiled)

    obj = cs.test.reads(b"\x12\x34\xff\x00\x00\x00", source_layout=True)

    assert obj.source_spans() == [
        ("a", 0, 2),
        ("b", 0, 2),
        ("c", 0, 2),
        ("d", 0, 2),
        ("e", 2, 6),
    ]


def test_source_layout_pointer_names_value_bytes_only(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct rec {
        uint32 *p;
        uint32  z;
    };
    """
    cs.pointer = cs.uint32
    cs.load(cdef, compiled=compiled)

    data = (8).to_bytes(4, "little") + (0).to_bytes(4, "little") + (0x77).to_bytes(4, "little")
    obj = cs.rec.reads(data, source_layout=True)

    assert obj.source_spans() == [("p", 0, 4), ("z", 4, 8)]
    # Dereferencing reads elsewhere in the input and must not change the recorded positions.
    assert obj.p.dereference() == 0x77
    assert obj.source_spans() == [("p", 0, 4), ("z", 4, 8)]


def test_source_layout_anonymous_structure_raises(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        struct {
            uint32 a;
            uint32 b;
        };
        uint32 c;
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = cs.test.reads(b"\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00", source_layout=True)
    with pytest.raises(ValueError, match="anonymous structure field"):
        obj.source_spans()


# ---------------------------------------------------------------------------
# Root-level queries
# ---------------------------------------------------------------------------


def test_source_layout_root_values(cs: cstruct) -> None:
    assert cs.uint32.reads(b"\x01\x00\x00\x00", source_layout=True).source_spans() == [("", 0, 4)]
    assert cs.uleb128.reads(b"\x80\x01", source_layout=True).source_spans() == [("", 0, 2)]
    assert cs.uint16[3].reads(b"\x01\x00\x02\x00\x03\x00", source_layout=True).source_spans() == [("", 0, 6)]
    assert cs.char[4].reads(b"abcd", source_layout=True).source_spans() == [("", 0, 4)]
    assert cs.uint32[0].reads(b"", source_layout=True).source_spans() == [("", 0, 0)]
    assert cs.char[None].reads(b"hi\x00", source_layout=True).source_spans() == [("", 0, 3)]


def test_source_layout_root_structure_array_expands(cs: cstruct, compiled: bool) -> None:
    cs.load("struct point { uint16 x; uint16 y; };", compiled=compiled)
    points = cs.point[2].reads(b"\x01\x00\x02\x00\x03\x00\x04\x00", source_layout=True)

    assert points.source_spans() == [
        ("[0].x", 0, 2),
        ("[0].y", 2, 4),
        ("[1].x", 4, 6),
        ("[1].y", 6, 8),
    ]


# ---------------------------------------------------------------------------
# Streams, regions and IO neutrality
# ---------------------------------------------------------------------------


def test_source_layout_stream_positions_are_absolute(cs: cstruct, compiled: bool) -> None:
    cs.load("struct test { uint32 a; uint32 b; };", compiled=compiled)
    data = b"\x01\x00\x00\x00\x02\x00\x00\x00"

    stream = BytesIO(b"\xde\xad" + data)
    stream.seek(2)
    obj = cs.test.read(stream, source_layout=True)

    assert obj.source_spans() == [("a", 2, 6), ("b", 6, 10)]
    assert stream.tell() == 10


def test_source_layout_combines_with_region(cs: cstruct, compiled: bool) -> None:
    cs.load("struct tiny { uint16 a; };", compiled=compiled)

    data = b"\xee\xee\x2a\x00\xff"
    obj = cs.tiny.reads(data, region=(2, 2), source_layout=True)
    assert obj.a == 0x2A
    assert obj.source_spans() == [("a", 2, 4)]

    stream = BytesIO(data)
    stream.seek(2)
    obj_stream = cs.tiny.read(stream, region=(2, 2), source_layout=True)
    assert obj_stream.source_spans() == [("a", 2, 4)]


def test_source_layout_adds_no_extra_io(cs: cstruct, compiled: bool) -> None:
    cs.load(
        """
        struct test {
            uint32  a;
            uint16  b[2];
            char    name[];
        };
        """,
        compiled=compiled,
    )
    data = b"\x01\x00\x00\x00\x02\x00\x03\x00hello\x00"

    class Counting(BytesIO):
        def __init__(self, payload: bytes) -> None:
            super().__init__(payload)
            self.read_count = 0
            self.seek_count = 0

        def read(self, size: int | None = -1) -> bytes:
            self.read_count += 1
            return super().read(-1 if size is None else size)

        def seek(self, offset: int, whence: int = 0) -> int:
            self.seek_count += 1
            return super().seek(offset, whence)

    plain = Counting(data)
    cs.test.read(plain)
    laid_out = Counting(data)
    cs.test.read(laid_out, source_layout=True)

    assert laid_out.read_count == plain.read_count
    assert laid_out.seek_count == plain.seek_count


# ---------------------------------------------------------------------------
# Positions are fixed once the read succeeds
# ---------------------------------------------------------------------------


def test_source_layout_positions_are_fixed(cs: cstruct, compiled: bool) -> None:
    cs.load(
        """
        struct test {
            uint32  a;
            uint16  tail[];
        };
        """,
        compiled=compiled,
    )
    data = b"\x01\x00\x00\x00\x05\x00\x06\x00\x00\x00"
    stream = BytesIO(data)
    obj = cs.test.read(stream, source_layout=True)
    before = obj.source_spans()

    obj.a = 0xFFFFFFFF
    obj.tail = obj.tail[:1]
    stream.close()

    assert obj.source_spans() == before

    # Reading another record with the same type does not touch earlier positions.
    again = cs.test.reads(data, source_layout=True)
    assert again.source_spans() == before
    assert obj.source_spans() == before


def test_source_layout_disabled_keeps_old_behavior(cs: cstruct, compiled: bool) -> None:
    cs.load("struct test { uint32 a; };", compiled=compiled)
    obj = cs.test.reads(b"\x01\x00\x00\x00")

    assert getattr(obj, "__source_fields__", None) is None
    with pytest.raises(ValueError):
        obj.source_spans()


# ---------------------------------------------------------------------------
# dumpstruct source layout tables
# ---------------------------------------------------------------------------


def test_dumpstruct_source_layout(cs: cstruct, compiled: bool, capsys: pytest.CaptureFixture) -> None:
    cdef = """
    struct test {
        uint32  a;
        uint16  b;
    };
    """
    cs.load(cdef, compiled=compiled)
    buf = b"\x01\x00\x00\x00\x02\x00"
    obj = cs.test.reads(buf, source_layout=True)

    expected = "a [0,4)\nb [4,6)"
    assert dumpstruct(obj, source_layout=True, output="string") == expected
    assert dumpstruct(cs.test, buf, source_layout=True, output="string") == expected

    assert dumpstruct(obj, source_layout=True, output="print") is None
    assert capsys.readouterr().out == expected + "\n"

    # offset shifts the displayed endpoints only; the query is untouched.
    assert dumpstruct(obj, source_layout=True, output="string", offset=10) == "a [10,14)\nb [14,16)"
    assert obj.source_spans() == [("a", 0, 4), ("b", 4, 6)]


def test_dumpstruct_source_layout_requires_recording(cs: cstruct, compiled: bool) -> None:
    cs.load("struct test { uint32 a; };", compiled=compiled)
    obj = cs.test.reads(b"\x01\x00\x00\x00")

    with pytest.raises(ValueError):
        dumpstruct(obj, source_layout=True, output="string")


def test_dumpstruct_source_layout_with_region(cs: cstruct, compiled: bool) -> None:
    cs.load("struct tiny { uint16 a; };", compiled=compiled)
    data = b"\xee\xee\x2a\x00\xff"

    assert dumpstruct(cs.tiny, data, source_layout=True, output="string", region=(2, 2)) == "a [2,4)"


def test_dumpstruct_default_output_unchanged(cs: cstruct, compiled: bool) -> None:
    cs.load("struct test { uint32 testval; };", compiled=compiled)
    buf = b"\x39\x05\x00\x00"

    # Without source_layout the hexdump output is preserved.
    out = dumpstruct(cs.test, buf, output="string", color=False)
    assert "struct test:" in out
    assert "testval" in out
