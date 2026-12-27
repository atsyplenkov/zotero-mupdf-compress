# SPDX-License-Identifier: AGPL-3.0-or-later
"""Assemble the four native builds and gate the resulting candidate."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from native_manifest import PLATFORMS, parse_json, program_names


def assemble(inputs: Path, addon: Path, revision: str) -> None:
    if {p.name for p in inputs.iterdir()} != {f"native-{target}" for target in PLATFORMS}:
        raise ValueError("expected exactly four native build artifacts")
    native = addon / "native"
    checkout = parse_json((native / "components.json").read_bytes())
    baseline = (addon / "BUILD-RECORD.md").read_text()
    linux = "linux-x86_64"
    platforms = {}
    summaries = {}
    for target in PLATFORMS:
        build = inputs / f"native-{target}"
        manifest = parse_json((build / "native/components.json").read_bytes())
        # Windows and macOS builders append their own set to the checkout manifest.
        if manifest.keys() != checkout.keys() or set(manifest["platforms"]) != {linux, target}:
            raise ValueError(f"unexpected declarations for {target}")
        platforms[target] = manifest["platforms"].pop(target)
        if manifest != {**checkout, "platforms": {} if target == linux else checkout["platforms"]}:
            raise ValueError(f"native inputs differ for {target}")
        directory = build / "native" / target
        record = parse_json((directory / "build-record.json").read_bytes())
        if record["platform"] != target or record["sourceRevision"] != revision:
            raise ValueError(f"wrong platform or revision: {target}")
        expected = {*program_names(PLATFORMS[target][0]), "build-record.json", "build-trace.txt"}
        if {p.name for p in directory.iterdir()} != expected:
            raise ValueError(f"unexpected or incomplete build: {target}")
        summary = (build / "BUILD-RECORD.md").read_text()
        if target != linux:
            if not summary.startswith(baseline):
                raise ValueError(f"unexpected build summary: {target}")
            summary = summary.removeprefix(baseline)
        summaries[target] = summary

    for target in PLATFORMS:
        shutil.copytree(inputs / f"native-{target}/native" / target, native / target, dirs_exist_ok=True)
    shutil.copyfile(inputs / f"native-{linux}/native/digests.json", native / "digests.json")
    (native / "components.json").write_text(json.dumps({**checkout, "platforms": platforms}, indent=2) + "\n")
    (addon / "BUILD-RECORD.md").write_text("\n".join(summaries.values()))


def gate(needs):
    for job in ("check", "build", "package", *PLATFORMS):
        result = needs.get(job, {}).get("result", "missing")
        if result != "success":
            sys.exit(f"Candidate blocked: {job} result is {result}")
    package = needs["package"]["outputs"]
    digest = package.get("sha256", "")
    if not re.fullmatch("[a-f0-9]{64}", digest) or not package.get("artifact"):
        sys.exit("Candidate artifact ID or SHA-256 missing")
    for target in PLATFORMS:
        if needs[target].get("outputs", {}).get("tested") != f"{target}:{digest}":
            sys.exit(f"Missing test evidence for {target} on {digest}")
    print(f"Verified candidate {package['artifact']} SHA-256 {digest}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--gate"]:
        gate(parse_json(os.environ["NEEDS"]))
    else:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        assemble(Path(sys.argv[1]), Path("addon"), revision)
