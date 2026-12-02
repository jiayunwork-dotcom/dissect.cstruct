# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `read` and `reads` now accept an optional `region=(base, length)` address domain. Parsing is
  constrained to the half-open interval `[base, base + length)` of the original input, and pointers
  are dereferenced at `base + value` relative to that domain. Dereferencing is thread-safe and
  always restores the stream position.
- `read`, `reads` and the `cstruct` equivalents now accept `source_layout=True`. Values parsed this
  way record the exact byte positions they were read from, queryable through `source_spans()`.
  Positions are half-open offsets from byte 0 of the original input, are fixed once the read
  succeeds, add no extra reads or seeks, and never re-encode the value. `dumpstruct` gained a
  `source_layout=True` mode that prints a plain text `path [start,end)` position table.

### Changed

- Optimize storage of field sizes.
- Rename `_sizes` property of `Structure` to `__sizes__`.
- Rename `_values` property of `Structure` to `__values__`.
- Added `load` argument to `cstruct` class, allowing direct initialization with a definition (i.e. `cstruct(cdef)` instead of `cstruct().load(cdef)`. Other arguments to `cstruct` are now keyword only.

## [4.5] - 20-05-2025

### Added 

- Introduce experimental tool `cstruct-stubgen` to generate type stubs for cstruct definitions.

### Fixed

- Generated classes are now hashable.
- Suppress spurious `TypeError: Dynamic size` errors when using cstruct interactively.

## [4.4] - 03-10-2025

### Fixed

- Resolve documentation warnings.

### Changed

- Use the Ruff linter.

## [4.3] - 11-18-2024

### Fixed

- All cstruct types are now correctly default-initialized using the `__default__` member.

## [4.2] - 10-10-2024

### Fixed

- The string representation of enums now outputs the name of the constants. 

## [4.1] - 10-09-2024

### Fixed

- Declaring an array of a nested struct type now works as intended.

