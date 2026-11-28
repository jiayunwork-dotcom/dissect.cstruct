from __future__ import annotations

import threading
from io import BytesIO

import pytest

from dissect.cstruct.cstruct import cstruct
from dissect.cstruct.exceptions import NullPointerDereference


def build(*records: tuple[int, int, bytes], size: int | None = None) -> bytes:
    """Build a byte fixture from ``(offset, length, payload)`` records."""
    end = max(offset + length for offset, length, _ in records)
    data = bytearray(size if size is not None else end)
    for offset, _, payload in records:
        data[offset : offset + len(payload)] = payload
    return bytes(data)


def load(cs: cstruct, compiled: bool) -> None:
    cs.load(
        """
        struct tiny {
            uint16  a;
        };

        struct region_ptr {
            uint16  *ptr1;
            uint16  *ptr2;
        };

        struct dynamic_rec {
            uint16  count;
            char    data[count];
        };

        struct string_rec {
            char    name[];
        };

        struct fixed_rec {
            char    name[4];
        };
        """,
        compiled=compiled,
    )


# ---------------------------------------------------------------------------
# Parameter validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "region",
    [
        (0,),
        (0, 1, 2),
        (-1, 4),
        (0, 0),
        (0, -4),
        (True, 1),
        (0, True),
        (0, 1.0),
        (1.0, 1),
        ("0", 1),
        object(),
    ],
)
def test_invalid_region(region: object, compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # Invalid arguments must raise before any byte is consumed.
    stream = BytesIO(b"\x00" * 16)
    with pytest.raises(ValueError):
        cs.region_ptr.read(stream, region=region)  # type: ignore[arg-type]
    assert stream.tell() == 0

    with pytest.raises(ValueError):
        cs.region_ptr.reads(b"\x00" * 16, region=region)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        cs.read("region_ptr", stream, region=region)  # type: ignore[arg-type]
    assert stream.tell() == 0


def test_region_none_is_unchanged(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    buf = b"\x08\x00\x0a\x00" + b"\x00" * 8 + b"\x11\x11\x22\x22"
    assert cs.region_ptr(buf) == cs.region_ptr.reads(buf, region=None)
    assert cs.region_ptr(BytesIO(buf)) == cs.region_ptr.read(BytesIO(buf), region=None)


# ---------------------------------------------------------------------------
# Entry position
# ---------------------------------------------------------------------------


def test_read_entry_position(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data = build((8, 4, b"\x00\x00\x00\x00"), size=16)
    stream = BytesIO(data)

    # Inside the region: success, parsed from the current position.
    stream.seek(8)
    obj = cs.tiny.read(stream, region=(8, 4))
    assert obj.a == 0
    assert stream.tell() == 10

    # Before the region.
    stream.seek(4)
    with pytest.raises(ValueError, match="outside region"):
        cs.tiny.read(stream, region=(8, 4))
    assert stream.tell() == 4

    # At the exclusive end of the region.
    stream.seek(12)
    with pytest.raises(ValueError, match="outside region"):
        cs.tiny.read(stream, region=(8, 4))


def test_reads_starts_at_base(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data = b"\xee\xee" + b"\x2a\x00" + b"\xff\xff"
    assert cs.tiny.reads(data, region=(2, 2)).a == 0x2A
    # Both cstruct-level entry points accept the region too.
    assert cs.read("tiny", data, region=(2, 2)).a == 0x2A
    assert cs.reads("tiny", data, region=(2, 2)).a == 0x2A


# ---------------------------------------------------------------------------
# Boundary enforcement while parsing
# ---------------------------------------------------------------------------


def test_dynamic_array_cannot_leave_region(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # Region [0, 4): count=4 but only two bytes are available before the neighbour begins.
    data = b"\x04\x00ab" + b"NEIGHBOUR"
    with pytest.raises(EOFError) as exc:
        cs.dynamic_rec.reads(data, region=(0, 4))

    message = str(exc.value)
    assert "region [0x0, 0x4)" in message
    assert "absolute offset" in message
    # The neighbour bytes must not be consumed.
    assert "N" not in message


def test_region_truncated_within_domain(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # Region claims 8 bytes but the input only has 4: truncation inside the domain.
    data = b"\x04\x00ab"
    with pytest.raises(EOFError) as exc:
        cs.dynamic_rec.reads(data, region=(0, 8))

    message = str(exc.value)
    assert "region [0x0, 0x8)" in message
    assert "base=0, length=8" in message


def test_null_terminated_string_bounded(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # A terminator exists, but only outside the region: must be rejected.
    data = b"abcd\x00"
    with pytest.raises(EOFError) as exc:
        cs.string_rec.reads(data, region=(0, 4))
    assert "region [0x0, 0x4)" in str(exc.value)

    # Terminator inside the region works and stops before the following bytes.
    data = b"ab\x00GHOST"
    obj = cs.string_rec.reads(data, region=(0, 8))
    assert obj.name == b"ab"
    assert obj.dumps() == b"ab\x00"


def test_fixed_array_bounded(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # A char[4] needs four bytes; the region only offers three.
    with pytest.raises(EOFError) as exc:
        cs.fixed_rec.reads(b"abc" + b"DEF", region=(0, 3))
    assert "region [0x0, 0x3)" in str(exc.value)

    assert cs.fixed_rec.reads(b"abcd" + b"DEF", region=(0, 4)).name == b"abcd"


def test_stream_position_after_failed_read(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    stream = BytesIO(b"\x04\x00abNEIGHBOUR")
    with pytest.raises(EOFError):
        cs.dynamic_rec.read(stream, region=(0, 4))
    # Whatever was consumed stays inside the region; the neighbour is untouched.
    assert stream.tell() <= 4


# ---------------------------------------------------------------------------
# Pointer values and dereferencing
# ---------------------------------------------------------------------------


def test_pointer_values_are_raw(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data = build((0, 4, b"\x08\x00\x0a\x00"), (8, 2, b"\x11\x11"), (10, 2, b"\x22\x22"), size=16)
    obj = cs.region_ptr.reads(data, region=(0, 4))

    # Values are the raw on-disk integers, not made absolute.
    assert obj.ptr1 == 8
    assert obj.ptr2 == 10
    assert obj.dumps() == b"\x08\x00\x0a\x00"


def test_pointer_dereference_uses_base(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    # Two records in one stream, each pointing at its own targets. Record B sits at base 16 and
    # stores the same values as record A (base 0), so an absolute dereference would leak record A.
    data = build(
        (0, 4, b"\x08\x00\x0a\x00"),
        (16, 4, b"\x08\x00\x0a\x00"),
        (8, 2, b"\xAA\xAA"),
        (10, 2, b"\xBB\xBB"),
        (24, 2, b"\xCC\xCC"),
        (26, 2, b"\xDD\xDD"),
        size=32,
    )
    stream = BytesIO(data)

    stream.seek(0)
    rec_a = cs.region_ptr.read(stream, region=(0, 4))
    stream.seek(16)
    rec_b = cs.region_ptr.read(stream, region=(16, 4))

    assert rec_a.ptr1 == rec_b.ptr1 == 8
    assert rec_a.ptr2 == rec_b.ptr2 == 10

    # Correct, region-relative targets.
    assert rec_a.ptr1.dereference() == 0xAAAA
    assert rec_a.ptr2.dereference() == 0xBBBB
    assert rec_b.ptr1.dereference() == 0xCCCC
    assert rec_b.ptr2.dereference() == 0xDDDD


def test_null_pointer_stays_null(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data = b"\x00\x00\x00\x00" + b"\x00" * 8
    obj = cs.region_ptr.reads(data, region=(0, 4))
    assert obj.ptr1 == 0
    with pytest.raises(NullPointerDereference):
        obj.ptr1.dereference()


def test_pointer_char_target(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        struct strptr {
            char *name;
        };
        """,
        compiled=compiled,
    )

    data = build((0, 2, b"\x04\x00"), (4, 8, b"hello\x00xx"), size=16)
    obj = cs.strptr.reads(data, region=(0, 2))
    assert obj.name == 4
    # char pointers are null-terminated strings read relative to base
    assert obj.name.dereference() == b"hello"


def test_nested_structure_pointer_region(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        struct inner {
            uint16 *ptr;
            uint16  x;
        };

        struct outer {
            inner   child;
        };

        struct outer_array {
            inner   children[2];
        };
        """,
        compiled=compiled,
    )

    data = build(
        (0, 4, b"\x08\x00\x34\x12"),  # child.ptr=8, child.x=0x1234
        (8, 2, b"\xCD\xAB"),
        (16, 8, b"\x08\x00\x11\x11\x0a\x00\x22\x22"),  # two children
        (24, 2, b"\x33\x33"),
        (26, 2, b"\x44\x44"),
        size=40,
    )

    outer = cs.outer.reads(data, region=(0, 4))
    assert outer.child.ptr == 8
    assert outer.child.ptr.dereference() == 0xABCD
    assert outer.child.x == 0x1234

    # Array of nested structures at base 16: each pointer resolves against 16.
    arr = cs.outer_array.reads(data, region=(16, 8))
    assert arr.children[0].ptr == 8
    assert arr.children[0].ptr.dereference() == 0x3333
    assert arr.children[1].ptr == 10
    assert arr.children[1].ptr.dereference() == 0x4444


def test_pointer_target_with_nested_pointer(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        struct inner {
            uint16 *ptr;
        };

        struct holder {
            inner *child;
        };
        """,
        compiled=compiled,
    )

    # holder at 0: child pointer value 4 -> target at 4. At 4 an inner whose ptr value 10 ->
    # target at 10 + base. All offsets are relative to the same base.
    data = build((0, 2, b"\x04\x00"), (4, 2, b"\x0a\x00"), (10, 2, b"\x77\x66"), size=16)
    obj = cs.holder.reads(data, region=(0, 2))
    holder = obj.child.dereference()
    assert holder.ptr == 10
    assert holder.ptr.dereference() == 0x6677


# ---------------------------------------------------------------------------
# Union reinterpretation
# ---------------------------------------------------------------------------


def test_union_pointer_reinterpretation(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        union value {
            uint16 *ptr;
            uint16  low;
        };
        """,
        compiled=compiled,
    )

    data = build((8, 2, b"\x14\x00"), (28, 2, b"\xAA\xAA"), (30, 2, b"\xBB\xBB"), size=40)
    stream = BytesIO(data)
    stream.seek(8)
    union = cs.value.read(stream, region=(8, 2))

    old = union.ptr
    derived = old + 2
    assert old == 0x14
    assert old.dereference() == 0xAAAA
    assert derived == 0x16
    assert derived.dereference() == 0xBBBB

    # Reinterpret the same bytes as a new pointer value.
    union.low = 0x16
    assert union.ptr == 0x16
    # New pointer uses the new value and the original region base.
    assert union.ptr.dereference() == 0xBBBB
    # Old pointers keep their own value and region.
    assert old == 0x14
    assert old.dereference() == 0xAAAA
    assert derived == 0x16
    assert derived.dereference() == 0xBBBB

    # The input stream is never written back to.
    assert stream.getvalue() == data


def test_union_nested_member_reinterpretation(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        union nested {
            struct {
                uint16 a;
                uint16 b;
            } parts;
            uint16 *ptr;
        };
        """,
        compiled=compiled,
    )

    data = build((8, 4, b"\x14\x00\x00\x00"), (28, 2, b"\xAA\xAA"), (30, 2, b"\xBB\xBB"), size=40)
    stream = BytesIO(data)
    stream.seek(8)
    union = cs.nested.read(stream, region=(8, 4))

    old = union.ptr
    assert old == 0x14
    assert old.dereference() == 0xAAAA

    # Assign through the nested member; the union bytes now encode pointer value 0x16.
    union.parts.a = 0x16
    assert union.ptr == 0x16
    assert union.ptr.dereference() == 0xBBBB
    assert old.dereference() == 0xAAAA

    assert stream.getvalue() == data


def test_union_cached_value_not_reused(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        union value {
            uint16 *ptr;
            uint16  low;
        };
        """,
        compiled=compiled,
    )

    data = build((0, 2, b"\x04\x00"), (4, 2, b"\x11\x11"), (6, 2, b"\x22\x22"), size=16)
    union = cs.value.reads(data, region=(0, 2))

    # Populate the dereference cache for value 4.
    assert union.ptr.dereference() == 0x1111
    assert union.ptr._value is not None

    # Rewrite to value 6; the new pointer must not inherit the cached target.
    union.low = 6
    assert union.ptr == 6
    assert union.ptr._value is None
    assert union.ptr.dereference() == 0x2222


def test_union_inside_structure(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        union value {
            uint16 *ptr;
            uint16  low;
        };

        struct record {
            uint16        tag;
            union value   value;
            char          tail[2];
        };
        """,
        compiled=compiled,
    )

    data = build((4, 6, b"\x01\x00\x08\x00\xff\xff"), (12, 2, b"\x42\x42"), size=20)
    stream = BytesIO(data)
    stream.seek(4)
    record = cs.record.read(stream, region=(4, 8))

    # union at offset 6 inside the region -> base 4 + 2. Pointer value 8 -> absolute 4 + 8 = 12.
    assert record.value.ptr == 8
    assert record.value.ptr.dereference() == 0x4242

    record.value.low = 8
    assert record.value.ptr.dereference() == 0x4242
    assert stream.getvalue() == data


# ---------------------------------------------------------------------------
# Laziness, stream restoration and failure recovery
# ---------------------------------------------------------------------------


def test_dereference_restores_position(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data = build((0, 4, b"\x08\x00\x0a\x00"), (8, 2, b"\xAA\xAA"), (10, 2, b"\xBB\xBB"), size=16)
    stream = BytesIO(data)
    obj = cs.region_ptr.read(stream, region=(0, 4))

    stream.seek(5)
    for pointer in (obj.ptr1, obj.ptr2):
        pointer.dereference()
        assert stream.tell() == 5

    # Also restore after a failed dereference: value 8 + 0x1000 lands far past the end of the
    # input, so the target read raises EOFError.
    stream.seek(7)
    with pytest.raises(EOFError):
        (obj.ptr1 + 0x1000).dereference()
    assert stream.tell() == 7


def test_dereference_failure_not_cached(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    cs.load(
        """
        struct one {
            uint16 *ptr;
        };
        """,
        compiled=compiled,
    )

    # Pointer value 0x40 = 64, but only 8 bytes exist -> dereference fails.
    stream = BytesIO(b"\x40\x00" + b"\x00" * 6)
    obj = cs.one.read(stream, region=(0, 2))
    with pytest.raises(EOFError):
        obj.ptr.dereference()
    assert obj.ptr._value is None
    assert stream.tell() == 2

    # Grow the stream; the previously failed pointer must now succeed (failure was not cached).
    stream.seek(0, 2)
    stream.write(b"\x00" * (64 - stream.tell()) + b"\x34\x12")
    assert obj.ptr.dereference() == 0x1234


# ---------------------------------------------------------------------------
# Multiple regions on one stream, interleaved and concurrent
# ---------------------------------------------------------------------------


def _multi_region_fixture(count: int) -> tuple[bytes, list[tuple[int, int]]]:
    """Return a byte buffer and ``(base, length)`` regions whose pointers own distinct targets."""
    record_size = 4
    records_end = count * record_size
    tail_start = records_end
    # Every record stores two pointer values relative to its own base, and every pointer has a
    # distinct target in a dedicated tail area.
    data = bytearray(records_end + count * 4)
    regions = []

    for i in range(count):
        base = i * record_size
        regions.append((base, record_size))
        absolute = tail_start + i * 2
        v1 = absolute - base
        v2 = absolute - base + count * 2
        data[base : base + 2] = v1.to_bytes(2, "little")
        data[base + 2 : base + 4] = v2.to_bytes(2, "little")
        data[absolute : absolute + 2] = (0x1000 + i).to_bytes(2, "little")
        data[absolute + count * 2 : absolute + count * 2 + 2] = (0x2000 + i).to_bytes(2, "little")

    return bytes(data), regions


def test_multiple_regions_interleaved(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    data, regions = _multi_region_fixture(6)
    stream = BytesIO(data)

    records = []
    for base, length in regions:
        stream.seek(base)
        records.append(cs.region_ptr.read(stream, region=(base, length)))

    # Dereference out of order; each pointer must keep its own region.
    for i in reversed(range(len(records))):
        assert records[i].ptr1.dereference() == 0x1000 + i
        assert records[i].ptr2.dereference() == 0x2000 + i


def test_multiple_regions_concurrent(compiled: bool) -> None:
    cs = cstruct(pointer="uint16")
    load(cs, compiled)

    count = 64
    data, regions = _multi_region_fixture(count)
    stream = BytesIO(data)

    records = []
    for base, length in regions:
        stream.seek(base)
        records.append(cs.region_ptr.read(stream, region=(base, length)))

    errors: list[tuple[int, object, object]] = []

    def worker(indices: list[int]) -> None:
        for _ in range(25):
            for i in indices:
                # Dereference pointers from different regions on the shared stream. Only the
                # dereference itself moves the stream (and restores it), so this exercises the
                # concurrency guarantee without relying on out-of-band seeks.
                got = records[i].ptr1.dereference()
                if got != 0x1000 + i:
                    errors.append((i, got, 0x1000 + i))
                    return
                got2 = records[i].ptr2.dereference()
                if got2 != 0x2000 + i:
                    errors.append((i, got2, 0x2000 + i))
                    return

    threads = [threading.Thread(target=worker, args=(list(range(count))[t::8],)) for t in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []


# ---------------------------------------------------------------------------
# Terminal demonstration (guard the shipped example script)
# ---------------------------------------------------------------------------


def test_example_script(capsys: pytest.CaptureFixture[str]) -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parent.parent / "examples" / "region.py"
    spec = importlib.util.spec_from_file_location("region_example", path)
    assert spec and spec.loader

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main()

    output = capsys.readouterr().out
    assert "record A: ptr=0x10 -> 0xdead" in output
    assert "record B: ptr=0x10 -> 0xbeef" in output
    assert "bounded read rejected" in output
    assert "entry position rejected" in output
    assert "after rewrite:" in output
    assert "input written back? False" in output
    assert "failures: none" in output
