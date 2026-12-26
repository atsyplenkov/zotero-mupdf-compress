# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import io
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import prepare_mupdf as prep


class PreparationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "fixture.tar.gz"
        self.target = self.root / "mupdf-1.28.5-source/source/pdf/pdf-xref.c"
        self.before = b"\n" * 4179 + (
            b"\tfor (i = c->len-1; i >= 0; i--)\n\t\tfz_free(ctx, c->list[i]);\n"
            b"\tfz_free(ctx, c->list);\n\tc->len = 0;\n\tc->max = 0;\n}\n"
        )
        self.after = self.before.replace(b"\tc->len =", b"\tc->list = NULL;\n\tc->len =")
        self.output = self.target.parents[1] / "fitz/output.c"
        self.writer = b"#include <stdio.h>\nstatic void\nfile_drop(void);\n8192, file, file_write, NULL, file_drop"
        for name in ("upstream.patch", "backport.patch"):
            shutil.copy(prep.NATIVE / name, self.root)
        self.pack(self.before)
        pins = patch.multiple(
            prep, NATIVE=self.root, RESULT=hashlib.sha256(self.after).hexdigest(),
            OUTPUT_RESULT="90f22c7a31e2800c8a03a5ea90bf5268c9ca442c85c3de8185cc6aaa0b98577d",
        )
        pins.start()
        self.addCleanup(pins.stop)

    def pack(self, data):
        with tarfile.open(self.archive, "w:gz") as archive:
            entry = tarfile.TarInfo(self.target.relative_to(self.root).as_posix())
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
            entry = tarfile.TarInfo(self.output.relative_to(self.root).as_posix())
            entry.size = len(self.writer)
            archive.addfile(entry, io.BytesIO(self.writer))
        pin = patch.object(prep, "ARCHIVE", hashlib.sha256(self.archive.read_bytes()).hexdigest())
        pin.start()
        self.addCleanup(pin.stop)

    def test_inserts_only_upstream_line_once(self):
        prep.prepare(self.archive, self.root)
        self.assertEqual(self.target.read_bytes(), self.after)
        self.assertIn(b"file, limited_file_write, NULL, file_drop", self.output.read_bytes())
        with self.assertRaises(FileExistsError):
            prep.prepare(self.archive, self.root)

    def test_rejects_changed_or_missing_inputs_before_extraction(self):
        for path in (self.archive, self.root / "upstream.patch", self.root / "backport.patch"):
            original = path.read_bytes()
            path.write_bytes(original + b"\n")
            with self.assertRaises(ValueError):
                prep.prepare(self.archive, self.root)
            self.assertFalse(self.target.exists())
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                prep.prepare(self.archive, self.root)
            path.write_bytes(original)

    def test_rejects_offset_context(self):
        self.pack(b"\n" + self.before)
        with self.assertRaisesRegex(ValueError, "context"):
            prep.prepare(self.archive, self.root)

    def test_rejects_prepatched_input(self):
        self.pack(self.after)
        with self.assertRaisesRegex(ValueError, "context"):
            prep.prepare(self.archive, self.root)

    def test_verifies_entire_result(self):
        self.pack(self.before + b"\n")
        with self.assertRaisesRegex(ValueError, "unexpected patched"):
            prep.prepare(self.archive, self.root)


if __name__ == "__main__":
    unittest.main()
