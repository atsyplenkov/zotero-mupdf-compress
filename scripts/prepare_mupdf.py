# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prepare the pinned MuPDF source before any platform configuration."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

NATIVE = Path(__file__).resolve().parents[1] / "addon/native"
ARCHIVE = "98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934"
RESULT = "1fd032f10b1b4e210895e9534a1be830149445580858e919fbe046d86bf585f7"
OUTPUT_RESULT = "73ee92bfec6ab3e50fcad24dace1f68efb6e411d0685e60329ebceacd5d3b210"
PATCH = {
    "revision": "3984925b660afb8a781ddf504021e91be1bc671e",
    "upstreamSha256": "7afb3b043424f7e7c09d6c5e97706bd62cdcf7fae433392be28c8fcd4bf3ad7f",
    "sha256": "67e0dca8ef8e3b51246b2a9454428e6bec3746626558aa6a2f86ff6a197cde1f",
    "pdfXrefSha256": RESULT,
    "command": "python scripts/prepare_mupdf.py <archive> <work-directory>",
}

# Check the actual file offset at each flush, including writes after a seek.
# Only file-backed outputs use this callback; stdout and stderr stay pipes.
LIMITED_WRITE = b"""static void
limited_file_write(fz_context *ctx, void *opaque, const void *buffer, size_t count)
{
\tconst char *value = getenv("MUPDF_COMPRESS_MAX_BYTES");
\tif (value)
\t{
\t\tint64_t limit = strtol(value, NULL, 10);
\t\tif (limit <= 0 || count > (size_t)limit || file_tell(ctx, opaque) > limit - (int64_t)count)
\t\t\tfz_throw(ctx, FZ_ERROR_LIMIT, "PDF output size limit exceeded");
\t}
\tfile_write(ctx, opaque, buffer, count);
}

"""


def limit_output(data: bytes) -> bytes:
    anchor = b"static void\nfile_drop("
    callback = b"8192, file, file_write, NULL, file_drop"
    if data.count(anchor) != 1 or data.count(callback) != 1:
        raise ValueError("unexpected output.c context")
    data = data.replace(b"#include <stdio.h>", b"#include <stdio.h>\n#include <stdlib.h>")
    data = data.replace(anchor, LIMITED_WRITE + anchor)
    return data.replace(callback, b"8192, file, limited_file_write, NULL, file_drop")


def prepare(archive: Path, work: Path):
    source = work / "mupdf-1.28.5-source"
    if source.exists() or source.is_symlink():
        raise FileExistsError(source)
    for path, digest in ((archive, ARCHIVE), (NATIVE / "upstream.patch", PATCH["upstreamSha256"]),
                         (NATIVE / "backport.patch", PATCH["sha256"])):
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"checksum mismatch: {path}")
    subprocess.run(["tar", "-xzf", str(archive), "-C", str(work)], check=True)
    target = source / "source/pdf/pdf-xref.c"
    lines = target.read_bytes().splitlines(keepends=True)
    # The pinned single hunk has three context lines on either side.
    hunk = (NATIVE / "backport.patch").read_bytes().splitlines(keepends=True)[-7:]
    if lines[4179:4185] != [line[1:] for line in hunk if line.startswith(b" ")]:
        raise ValueError("backport context mismatch at pdf-xref.c:4180")
    lines.insert(4182, hunk[3][1:])
    target.write_bytes(b"".join(lines))
    if hashlib.sha256(target.read_bytes()).hexdigest() != RESULT:
        raise ValueError("unexpected patched pdf-xref.c")
    output = source / "source/fitz/output.c"
    output.write_bytes(limit_output(output.read_bytes()))
    if hashlib.sha256(output.read_bytes()).hexdigest() != OUTPUT_RESULT:
        raise ValueError("unexpected patched output.c")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps(PATCH))
