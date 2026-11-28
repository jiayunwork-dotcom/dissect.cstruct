"""Demonstration of bounded reads (``region=(base, length)``) in dissect.cstruct.

Run with::

    PYTHONPATH=. python3 examples/region.py

The script prints three scenarios:

1. Cross-domain rejection: pointers count from the record's own start instead of the whole
   stream, and a parser restricted to one record cannot consume a neighbouring record's bytes.
2. Union reinterpretation: modifying a numeric member that shares bytes with a pointer member
   produces a new pointer with the *new* value but the *original* address domain, without
   writing anything back to the input stream.
3. Concurrent dereferencing: many records read from one stream with different domains can be
   dereferenced from multiple threads without a record ever borrowing another record's domain.
"""

from __future__ import annotations

import threading
from io import BytesIO

from dissect.cstruct import cstruct

DEFINITION = """
struct record {
    uint16  magic;
    uint16  *ptr;
    uint16  tail;
};

struct named {
    char    name[];
};

union slot {
    uint16 *ptr;
    uint16  raw;
};
"""

RECORD_SIZE = 6


def put(data: bytearray, offset: int, blob: bytes) -> None:
    data[offset : offset + len(blob)] = blob


def build_fixture() -> bytes:
    """Two records in one buffer, each with a pointer that must count from its own start."""
    data = bytearray(0x60)

    # Record A starts at 0x00. Its pointer value 0x10 targets 0x00 + 0x10.
    put(data, 0x00, b"\xaa\xaa")
    put(data, 0x02, (0x10).to_bytes(2, "little"))
    put(data, 0x04, b"\x11\x11")
    put(data, 0x10, b"\xad\xde")

    # Record B starts at 0x20 and deliberately reuses the same pointer value 0x10. If the base
    # were ignored, record B would resolve to record A's target (0x10) instead of its own (0x30).
    put(data, 0x20, b"\xbb\xbb")
    put(data, 0x22, (0x10).to_bytes(2, "little"))
    put(data, 0x24, b"\x22\x22")
    put(data, 0x30, b"\xef\xbe")

    # A union slot at 0x40 whose bytes encode pointer value 0x10 (target 0x40 + 0x10 = 0x50)
    # and 0x12 (target 0x52).
    put(data, 0x40, (0x10).to_bytes(2, "little"))
    put(data, 0x50, b"\x11\x22")
    put(data, 0x52, b"\x33\x44")

    return bytes(data)


def scenario_cross_domain(cs: cstruct, data: bytes) -> None:
    print("== 1. cross-domain rejection ==")
    stream = BytesIO(data)

    stream.seek(0x00)
    rec_a = cs.record.read(stream, region=(0x00, RECORD_SIZE))
    stream.seek(0x20)
    rec_b = cs.record.read(stream, region=(0x20, RECORD_SIZE))

    print(f"record A: ptr={rec_a.ptr:#x} -> {rec_a.ptr.dereference():#06x}")
    print(f"record B: ptr={rec_b.ptr:#x} -> {rec_b.ptr.dereference():#06x}")
    print("same raw pointer value, different address domains -> different targets")

    # A null-terminated string with no terminator inside the domain is rejected instead of
    # running into the neighbouring bytes.
    stream.seek(0x20)
    try:
        cs.named.read(stream, region=(0x20, 0x03))
    except EOFError as exc:
        print(f"bounded read rejected: {exc}")

    # Reads starting outside the domain are refused before any byte is consumed.
    stream.seek(0x00)
    try:
        cs.record.read(stream, region=(0x20, RECORD_SIZE))
    except ValueError as exc:
        print(f"entry position rejected: {exc}")
    print()


def scenario_union(cs: cstruct, data: bytes) -> None:
    print("== 2. union reinterpretation ==")
    base = 0x40
    stream = BytesIO(data)
    stream.seek(base)
    slot = cs.slot.read(stream, region=(base, 2))

    old = slot.ptr
    print(f"initial pointer: value={int(old):#06x} base={old._region_base:#x} -> {old.dereference():#06x}")

    # Reinterpret the same two bytes as pointer value 0x12: 0x40 + 0x12 = 0x52.
    slot.raw = 0x12
    print(
        f"after rewrite:   value={int(slot.ptr):#06x} base={slot.ptr._region_base:#x} "
        f"-> {slot.ptr.dereference():#06x}"
    )
    print(
        f"old pointer still: value={int(old):#06x} base={old._region_base:#x} -> {old.dereference():#06x}"
    )
    print(f"input written back? {stream.getvalue() != data}")
    print()


def scenario_concurrency(cs: cstruct) -> None:
    print("== 3. concurrent dereferencing ==")
    count = 32
    tail = count * RECORD_SIZE
    fixture = bytearray(tail + count * 2)
    regions = []

    for i in range(count):
        base = i * RECORD_SIZE
        target = tail + i * 2
        put(fixture, base, (0xA000 + i).to_bytes(2, "little"))
        put(fixture, base + 2, (target - base).to_bytes(2, "little"))
        put(fixture, base + 4, b"\x00\x00")
        put(fixture, target, (0x1000 + i).to_bytes(2, "little"))
        regions.append((base, RECORD_SIZE))

    stream = BytesIO(bytes(fixture))
    records = []
    for base, length in regions:
        stream.seek(base)
        records.append(cs.record.read(stream, region=(base, length)))

    failures: list[str] = []

    def worker(indices: list[int]) -> None:
        # Each dereference atomically saves, seeks, reads and restores the shared stream position,
        # so records read with different domains never borrow each other's domain, even when many
        # threads dereference at once.
        for _ in range(25):
            for i in indices:
                got = records[i].ptr.dereference()
                if got != 0x1000 + i:
                    failures.append(f"record {i}: {got:#06x} != {0x1000 + i:#06x}")
                    return

    threads = [threading.Thread(target=worker, args=(list(range(count))[t::8],)) for t in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    print(f"{count} records dereferenced across 8 threads, failures: {failures or 'none'}")
    print(f"shared stream position after all dereferences: {stream.tell()}")


def main() -> None:
    cs = cstruct(pointer="uint16").load(DEFINITION)
    data = build_fixture()
    scenario_cross_domain(cs, data)
    scenario_union(cs, data)
    scenario_concurrency(cs)


if __name__ == "__main__":
    main()
