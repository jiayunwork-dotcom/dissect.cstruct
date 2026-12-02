"""Demonstration of source layout reads (``source_layout=True``) in dissect.cstruct.

Run with::

    PYTHONPATH=. python3 examples/source_layout.py

When a structure contains alignment padding, a hexdump-based field report can assign the padding
bytes to the field that follows them. Reading with ``source_layout=True`` instead records the exact
half-open byte interval every field was actually read from, in the original input. The script shows:

1. Querying recorded positions with ``source_spans()``: nested structures use dotted paths,
   structure arrays are expanded by index, plain arrays and unions name one whole span, bit fields
   name their storage unit and skipped alignment padding is not listed.
2. Printing a plain text position table with ``dumpstruct(..., source_layout=True)``.
3. Combining source layout with a bounded ``region`` read, where positions stay absolute in the
   original input.
"""

from __future__ import annotations

from io import BytesIO

from dissect.cstruct import cstruct, dumpstruct

DEFINITION = """
struct inner {
    uint32  kind;
    uint32  value;
};

union choice {
    uint32  u32;
    uint16  u16[2];
};

struct record {
    char     magic[4];    // [0, 4)
    uint16   flags: 4;    // bit fields share one storage unit at [4, 6)
    uint16   type: 4;
    uint16   pad: 8;
    inner    head;        // named nested structure, expanded with dotted paths
    inner    items[2];    // structure array, expanded by index
    uint32   plain[3];    // plain array, one whole span
    uint32   empty[0];    // empty array, its own zero-length span
    choice   pick;        // union, one whole span
};
"""


def build_fixture() -> bytes:
    data = bytearray(48)

    def put(offset: int, blob: bytes) -> None:
        data[offset : offset + len(blob)] = blob

    put(0, b"MAGIC")
    put(4, b"\x12\x00")  # flags=2, type=1
    put(6, (1).to_bytes(4, "little"))
    put(10, (0x11223344).to_bytes(4, "little"))
    put(14, (2).to_bytes(4, "little"))
    put(18, (3).to_bytes(4, "little"))
    put(22, (4).to_bytes(4, "little"))
    put(26, (5).to_bytes(4, "little"))
    put(30, (10).to_bytes(4, "little"))
    put(34, (11).to_bytes(4, "little"))
    put(38, (12).to_bytes(4, "little"))
    # empty[0] names [42, 42)
    put(42, (0xAABBCCDD).to_bytes(4, "little"))
    return bytes(data)


def main() -> None:
    cs = cstruct().load(DEFINITION)
    data = build_fixture()

    print("== 1. recorded positions (source_spans) ==")
    record = cs.record.reads(data, source_layout=True)
    for path, start, end in record.source_spans():
        print(f"{path} [{start},{end})")

    print()
    print("== 2. plain text position table (dumpstruct) ==")
    print(dumpstruct(cs.record, data, source_layout=True, output="string"))

    print()
    print("== 3. bounded region read, positions stay absolute ==")
    stream = BytesIO(b"\xee\xee" + data)
    stream.seek(2)
    bounded = cs.record.read(stream, region=(2, len(data)), source_layout=True)
    print("first field:", bounded.source_spans()[0])
    print("same table with a display offset of 2:")
    print(dumpstruct(bounded, source_layout=True, output="string", offset=2).splitlines()[0])


if __name__ == "__main__":
    main()
