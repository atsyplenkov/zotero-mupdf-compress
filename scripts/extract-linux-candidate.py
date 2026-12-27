#!/usr/bin/env python3
"""Extract and verify one platform's components from a candidate XPI for native tests."""

import argparse
import hashlib
import pathlib
import sys
import zipfile

from native_manifest import PLATFORMS, parse_json, verify_components


def extract(
    xpi: pathlib.Path,
    destination: pathlib.Path,
    platform_id: str = "linux-x86_64",
    manifest_output: pathlib.Path | None = None,
    sha256: str | None = None,
) -> None:
    if sha256 is not None and hashlib.sha256(xpi.read_bytes()).hexdigest() != sha256:
        raise ValueError("XPI digest mismatch")
    with zipfile.ZipFile(xpi) as archive:
        manifest_bytes = archive.read("native/components.json")
        verified = verify_components(archive, parse_json(manifest_bytes), platform_id)

    # Refuse reuse: a previous extraction must never supply an unchecked file.
    if manifest_output is not None and manifest_output.resolve().is_relative_to(destination.resolve()):
        raise ValueError("manifest output must be outside the component directory")
    destination.mkdir(mode=0o700)
    for name, (contents, executable) in verified.items():
        path = destination / name
        path.write_bytes(contents)
        path.chmod(0o700 if executable else 0o600)
    if manifest_output is not None:
        with manifest_output.open("xb") as output:
            output.write(manifest_bytes)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=PLATFORMS, default="linux-x86_64")
    parser.add_argument("--manifest-output", type=pathlib.Path)
    parser.add_argument("--sha256")
    parser.add_argument("xpi", type=pathlib.Path)
    parser.add_argument("destination", type=pathlib.Path)
    args = parser.parse_args()
    try:
        extract(args.xpi, args.destination, args.platform, args.manifest_output, args.sha256)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        print(f"Cannot extract candidate: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
