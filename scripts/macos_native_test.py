# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import struct
import unittest

from macos_native import inspect


def executable(cpu=0x1000007, subtype=3, minimum=0x0A0F00, library=b"/usr/lib/libSystem.B.dylib", platform=1):
    build = struct.pack("<6I", 0x32, 24, platform, minimum, 0x0F0500, 0)
    loader = struct.pack("<3I20s", 0xE, 32, 12, b"/usr/lib/dyld")
    dependency = struct.pack("<6I40s", 0xC, 64, 24, 0, 0, 0, library)
    commands = build + loader + dependency
    return struct.pack("<8I", 0xFEEDFACF, cpu, subtype, 2, 3, len(commands), 0, 0) + commands


class MachOTests(unittest.TestCase):
    def test_native_macos_executables(self):
        for arch, data, version in (
            ("x86_64", executable(), "10.15"),
            ("arm64", executable(0x100000C, 0, 0x0B0000), "11.0"),
        ):
            self.assertEqual(inspect("mutool", data, "macos-" + arch), {
                "name": "mutool", "sha256": hashlib.sha256(data).hexdigest(),
                "machine": arch, "minimumOS": version, "needed": ["/usr/lib/libSystem.B.dylib"],
            })

    def test_incompatible_programs_are_refused(self):
        for data in (
            executable(0x100000C, 0), executable(subtype=8), executable(minimum=0x0B0000),
            executable(platform=2), executable(library=b"/opt/homebrew/lib/libz.dylib"),
            executable(library=b"@rpath/libz.dylib"), executable()[:-1], b"not Mach-O",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                inspect("session-lock", data, "macos-x86_64")
