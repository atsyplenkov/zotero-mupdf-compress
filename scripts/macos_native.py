# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verify thin Mach-O candidates, including on hosts without Apple tools."""
import hashlib
import struct
from typing import NamedTuple


class Target(NamedTuple):
    cpu: int
    subtype: int
    minimum: str


TARGETS = {
    "macos-x86_64": Target(0x01000007, 3, "10.15"),
    "macos-arm64": Target(0x0100000C, 0, "11.0"),
}
BUILD_SCRIPTS = ("scripts/build_macos.py", "scripts/macos_native.py", "scripts/native_manifest.py")
SYSTEM_LIBRARIES = {"/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib"}


def inspect(name: str, data: bytes, platform: str) -> dict:
    cpu, subtype, target = TARGETS[platform]
    if len(data) < 32:
        raise ValueError(f"{name}: truncated Mach-O header")
    magic, machine, variant, kind, count, size = struct.unpack_from("<6I", data)
    if (magic, machine, variant & 0xFFFFFF, kind) != (0xFEEDFACF, cpu, subtype, 2):
        raise ValueError(f"{name}: expected a thin {platform} executable")
    offset = 32
    end = offset + size
    minimum = []
    loaders = []
    needed = []
    for _ in range(count):
        if offset + 8 > end or end > len(data):
            raise ValueError(f"{name}: truncated load commands")
        command, length = struct.unpack_from("<II", data, offset)
        if length < 8 or length % 8 or offset + length > end:
            raise ValueError(f"{name}: invalid load command size")
        entry = data[offset:offset + length]
        offset += length
        command &= 0x7FFFFFFF  # LC_REQ_DYLD
        if command == 0x32:  # LC_BUILD_VERSION
            if length < 24 or struct.unpack_from("<I", entry, 8)[0] != 1:
                raise ValueError(f"{name}: expected macOS")
            minimum.append(struct.unpack_from("<I", entry, 12)[0])
        elif command in (0xC, 0xE):  # LC_LOAD_DYLIB, LC_LOAD_DYLINKER
            header = 24 if command == 0xC else 12
            if length <= header or struct.unpack_from("<I", entry, 8)[0] != header or b"\0" not in entry[header:]:
                raise ValueError(f"{name}: invalid library path")
            path = entry[header:].split(b"\0", 1)[0].decode("ascii")
            (needed if command == 0xC else loaders).append(path)
        # Refuse alternate imports, search paths, dyld overrides and legacy minimums.
        elif command in (0x18, 0x1C, 0x1F, 0x20, 0x23, 0x24, 0x25, 0x27, 0x2F, 0x30):
            raise ValueError(f"{name}: unsupported Mach-O load command {command:#x}")
    major, minor = map(int, target.split("."))
    if offset != end or minimum != [(major << 16) | (minor << 8)]:
        raise ValueError(f"{name}: expected macOS deployment target {target}")
    if loaders != ["/usr/lib/dyld"] or "/usr/lib/libSystem.B.dylib" not in needed or not set(needed) <= SYSTEM_LIBRARIES:
        raise ValueError(f"{name}: unexpected runtime dependencies {loaders}, {needed}")
    return {
        "name": name, "sha256": hashlib.sha256(data).hexdigest(),
        "machine": platform.removeprefix("macos-"), "minimumOS": target, "needed": sorted(needed),
    }
