# dissect.cstruct

A Dissect module implementing a parser for C-like structures. Structure parsing in Python made easy. With cstruct, you
can write C-like structures and use them to parse binary data, either as file-like objects or bytestrings.

Parsing binary data with cstruct feels familiar and easy. No need to learn a new syntax or the quirks of a new parsing
library before you can start parsing data. The syntax isn't strict C but it's compatible with most common structure
definitions. You can often use structure definitions from open-source C projects and use them out of the box with little
to no changes. Need to parse an EXT4 super block? Just copy the structure definition from the Linux kernel source code.
Need to parse some custom file format? Write up a simple structure and immediately start parsing data, tweaking the
structure as you go.

By design cstruct is incredibly simple. No complex syntax, filters, pre- or post-processing steps. Just structure
parsing. For more information, please see [the documentation](https://docs.dissect.tools/en/latest/projects/dissect.cstruct/index.html).

## Requirements

This project is part of the Dissect framework and requires Python.

Information on the supported Python versions can be found in the Getting Started section of [the documentation](https://docs.dissect.tools/en/latest/index.html#getting-started).

## Installation

`dissect.cstruct` is available on [PyPI](https://pypi.org/project/dissect.cstruct/).

```bash
pip install dissect.cstruct
```

This module is also automatically installed if you install the `dissect` package.

## Build and test instructions

This project uses `tox` to build source and wheel distributions. Run the following command from the root folder to build
these:

```bash
tox -e build
```

The build artifacts can be found in the `dist/` directory.

`tox` is also used to run linting and unit tests in a self-contained environment. To run both linting and unit tests
using the default installed Python version, run:

```bash
tox
```

For a more elaborate explanation on how to build and test the project, please see [the
documentation](https://docs.dissect.tools/en/latest/contributing/tooling.html).

## Contributing

The Dissect project encourages any contribution to the codebase. To make your contribution fit into the project, please
refer to [the development guide](https://docs.dissect.tools/en/latest/contributing/developing.html).

## Usage
All you need to do is instantiate a new cstruct instance and load some structure definitions in there. After that you can start using them from your Python code.

```python
from dissect.cstruct import cstruct

# Default endianness is LE, but can be configured using a kwarg or setting the 'endian' attribute
# e.g. cstruct(endian='>') or c_parser.endian = '>'
parser_def = """
#define SOME_CONSTANT   5

enum Example : uint16 {
    A, B = 0x5, C
};

struct some_struct {
    uint8   field_1;
    char    field_2[SOME_CONSTANT];
    char    field_3[(field_1 & 1) * 5];  // Some random expression to calculate array length
    Example field_4[2];
};
"""
c_parser = cstruct().load(parser_def)

data = b"\x01helloworld\x00\x00\x06\x00"
result = c_parser.some_struct(data)  # Also accepts file-like objects
assert result.field_1 == 0x01
assert result.field_2 == b"hello"
assert result.field_3 == b"world"
assert result.field_4 == [c_parser.Example.A, c_parser.Example.C]

assert c_parser.Example.A == 0
assert c_parser.Example.C == 6
assert c_parser.Example(5) == c_parser.Example.B

assert result.dumps() == data

# You can also instantiate structures from Python by using kwargs
# Note that array sizes are not enforced
instance = c_parser.some_struct(
    field_1=5, field_2="lorem", field_3="ipsum", field_4=[c_parser.Example.B, c_parser.Example.A]
)
assert instance.dumps() == b"\x05loremipsum\x05\x00\x00\x00"

```

By default, all structures are compiled into classes that provide optimised performance. You can disable this by passing a `compiled=False` keyword argument to the `.load()` call. You can also inspect the resulting source code by accessing the source attribute of the structure: `print(c_parser.some_struct.source)`.

More examples can be found in the `examples` directory.

## Features
### Structure parsing
Write simple C-like structures and use them to parse binary data, as can be seen in the examples.

### Type parsing
Aside from loading structure definitions, any of the supported types can be used individually for parsing data. For example, the following is all supported:

```python
from dissect.cstruct import cstruct

cs = cstruct()
# Default endianness is LE, but can be configured using a kwarg or setting the attribute
# e.g. cstruct(endian='>') or cs.endian = '>'
assert cs.uint32(b"\x05\x00\x00\x00") == 5
assert cs.uint24[2](b"\x01\x00\x00\x02\x00\x00") == [1, 2]  # You can also parse arrays using list indexing
assert cs.char[None](b"hello world!\x00") == b"hello world!"  # A list index of None means null terminated
```

### Unions and nested structures
Unions and nested structures are supported, both anonymous and named.

```python
from dissect.cstruct import cstruct

c_def = """
struct test_union {
    char magic[4];
    union {
        struct {
            uint32 a;
            uint32 b;
        } a;
        struct {
            char   b[8];
        } b;
    } c;
};

struct test_anonymous {
    char magic[4];
    struct {
        uint32 a;
        uint32 b;
    };
    struct {
        char   c[8];
    };
};
"""
# Default endianness is LE, but can be configured using a kwarg or setting the attribute
# e.g. cstruct(endian='>') or cs.endian = '>'
c = cstruct().load(c_def)

assert len(c.test_union) == 12

a = c.test_union(b"ohaideadbeef")
assert a.magic == b"ohai"
assert a.c.a.a == 0x64616564
assert a.c.a.b == 0x66656562
assert a.c.b.b == b"deadbeef"

assert a.dumps() == b"ohaideadbeef"

b = c.test_anonymous(b"ohai\x39\x05\x00\x00\x28\x23\x00\x00deadbeef")
assert b.magic == b"ohai"
assert b.a == 1337
assert b.b == 9000
assert b.c == b"deadbeef"

```

### Parse bit fields
Bit fields are supported as part of structures. They are properly aligned to their boundaries.

```python
from dissect.cstruct import cstruct

bit_def = """
struct test {
    uint16  a:1;
    uint16  b:1;  // Read 2 bits from an uint16
    uint32  c;    // The next field is properly aligned
    uint16  d:2;
    uint16  e:3;
};
"""
bitfields = cstruct().load(bit_def)

d = b"\x03\x00\xff\x00\x00\x00\x1f\x00"
a = bitfields.test(d)

assert a.a == 0b1
assert a.b == 0b1
assert a.c == 0xFF
assert a.d == 0b11
assert a.e == 0b111
assert a.dumps() == d
```

### Enums and Flags
The API to access enum and flag members and their values in the same way as the native Enum types in Python 3. Functionally, it's best comparable to the IntEnum or IntFlag type.

### Custom types
You can implement your own types by subclassing `BaseType`, and adding them to your cstruct instance with `add_custom_type(name, type, size, alignment, ...)`

### Bounded reads with an address domain
When parsing many records out of a single stream, a pointer stored in one record must be resolved
relative to the start of *that* record, not relative to the start of the whole stream. Both
`read` and `reads` accept an optional `region=(base, length)` keyword argument that declares the
half-open byte interval `[base, base + length)` of the record inside the original input:

```python
from io import BytesIO

from dissect.cstruct import cstruct

cs = cstruct(pointer="uint16").load("""
struct record {
    uint16  magic;
    char    *ptr;
};
""")

# Two records in one stream. Both store the same pointer value 0x10, but each record has its own
# address domain, so the pointers resolve to different targets.
buf = bytearray(0x40)
buf[0x00:0x02] = b"\xaa\xaa"
buf[0x02:0x04] = (0x10).to_bytes(2, "little")
buf[0x10:0x16] = b"alpha\x00"
buf[0x20:0x22] = b"\xbb\xbb"
buf[0x22:0x24] = (0x10).to_bytes(2, "little")
buf[0x30:0x36] = b"bravo\x00"
stream = BytesIO(bytes(buf))

stream.seek(0x00)
a = cs.record.read(stream, region=(0x00, 0x04))
stream.seek(0x20)
b = cs.record.read(stream, region=(0x20, 0x04))

assert a.ptr == b.ptr == 0x10           # the raw, on-disk pointer value is preserved
assert a.ptr.dereference() == b"alpha"  # 0x00 + 0x10
assert b.ptr.dereference() == b"bravo"  # 0x20 + 0x10

# `reads` starts at `base` instead of at the start of the bytes object.
raw = bytearray(0x40)
raw[0x20:0x22] = b"\x11\x22"
assert cs.record.reads(bytes(raw), region=(0x20, 0x04)).magic == 0x2211
```

Semantics:

- The domain is measured in bytes of the original input. `read` parses from the stream's current
  position; `reads` parses from `base`. The entry position must lie inside the domain, otherwise a
  `ValueError` is raised before any byte is consumed.
- `base` must be a non-negative integer and `length` a positive integer (`bool` is rejected). An
  invalid `region` raises `ValueError` before reading.
- Parsing a structure, a fixed-length array or a null-terminated `char` string can never consume a
  byte outside the domain. Running out of bytes, either past the domain or because the actual input
  is truncated inside it, raises the library's `EOFError` describing the domain and the absolute
  offset of the failure.
- Pointers nested in structures, arrays and union members all use the domain of the record being
  read. Dereferencing uses the raw pointer value `v` at `base + v`; `v == 0` is still a null
  pointer. Serialization keeps the raw value.
- Assigning to a union member so that the bytes are reinterpreted as a pointer produces a pointer
  with the new value but the original domain — it never reuses a cached target. Pointers saved
  before the modification, and pointers derived through arithmetic, keep their own value and domain.
  Modifying a union never writes back to the input stream.
- Dereferencing always restores the stream position, whether it succeeds or fails, and a failed
  dereference is never cached.

A runnable demonstration lives in [`examples/region.py`](examples/region.py).

### Source layout: reporting the bytes a field was actually read from
When a structure contains alignment padding, reporting fields against a re-encoded hexdump can make
the padding bytes look like part of the field that follows them. Reading with `source_layout=True`
instead records the exact half-open byte interval every value was read from, measured from byte 0
of the original input:

```python
from dissect.cstruct import cstruct, dumpstruct

cs = cstruct().load("""
struct inner {
    uint32 kind;
    uint32 value;
};

struct record {
    char     magic[4];
    uint16   flags: 4;
    uint16   type: 4;
    inner    head;
    inner    items[2];
    uint32   plain[3];
    uint32   empty[0];
};
""")

obj = cs.record.reads(data, source_layout=True)
obj.source_spans()
# [('magic', 0, 4), ('flags', 4, 6), ('type', 4, 6), ('head.kind', 6, 10),
#  ('head.value', 10, 14), ('items[0].kind', 14, 18), ..., ('plain', 30, 42),
#  ('empty', 42, 42)]
```

Semantics:

- `source_spans()` returns a fresh list of `(path, start, end)` tuples, half-open and in field
  declaration order, recursively expanded. Named nested structures use dotted paths (`head.kind`),
  structure arrays are expanded by index (`items[0].kind`). Plain arrays and unions name one whole
  span, an empty array names its own zero-length span, and bit fields name the interval of their
  storage unit (fields sharing a unit list the same interval). Alignment padding the structure
  skipped is not listed. An anonymous embedded structure field raises `ValueError`.
- Pointers name only the bytes holding the pointer value, never the dereferenced target.
- Positions are fixed when the read succeeds: later mutations, shortened arrays, closing the stream
  or reading the next record never change them. Recording adds no extra reads or seeks and never
  derives positions from re-encoded bytes; compiled and interpreted reads report identical spans.
- Reading without `source_layout=True` keeps the original behavior, and such instances raise
  `ValueError` on a layout query. The flag combines with `region`; positions stay absolute in the
  original input.
- `dumpstruct(obj, source_layout=True, output="string")` (or the `Type, data` form) returns a plain
  text table with one `path [start,end)` entry per line. `output="print"` prints the same table and
  returns `None`, and the existing `offset` argument is added to both displayed endpoints only.

A runnable demonstration lives in [`examples/source_layout.py`](examples/source_layout.py).

### Custom definition parsers
Don't like the C-like definition syntax? Write your own syntax parser!

## Copyright and license

Dissect is released as open source by Fox-IT (<https://www.fox-it.com>) part of NCC Group Plc
(<https://www.nccgroup.com>).

Developed by the Dissect Team (<dissect@fox-it.com>) and made available at <https://github.com/fox-it/dissect>.

License terms: Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>). For more information, see the LICENSE file.
