# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build and record one macOS component set on its native runner."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys

from macos_native import BUILD_SCRIPTS, TARGETS, inspect
from native_manifest import PLATFORMS
from prepare_mupdf import ARCHIVE, NATIVE, PATCH


ROOT = NATIVE.parents[1]
URL = "https://casper.mupdf.com/downloads/archive/mupdf-1.28.5-source.tar.gz"
INPUTS = [
    "scripts/prepare_mupdf.py", "addon/native/upstream.patch", "addon/native/backport.patch",
    *BUILD_SCRIPTS,
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def output(*args: str) -> str:
    return subprocess.check_output(args, text=True).strip()


def build(platform_id: str, work: Path) -> None:
    arch = platform_id.removeprefix("macos-")
    if sys.platform != "darwin" or platform.machine() != arch or output("uname", "-m") != arch:
        raise ValueError(f"requires a native {platform_id} host")
    if output("/usr/sbin/sysctl", "-in", "sysctl.proc_translated") not in ("", "0"):
        raise ValueError("translated execution is not supported")
    revision = os.environ["GITHUB_SHA"]
    if not re.fullmatch("[a-f0-9]{40}", revision) or revision != output("git", "rev-parse", "HEAD"):
        raise ValueError("source revision differs from checkout")
    toolchain = {
        "runner": os.environ["NATIVE_RUNNER"], "image": os.environ["ImageVersion"],
        "os": output("sw_vers"), "xcode": output("xcodebuild", "-version"),
        "sdk": output("xcrun", "--sdk", "macosx", "--show-sdk-version"),
        "clang": output("xcrun", "clang", "--version"), "make": output("make", "--version").splitlines()[0],
    }
    manifest_path = NATIVE / "components.json"
    manifest = json.loads(manifest_path.read_bytes())
    if manifest["source"] != URL or manifest["sourceSha256"] != ARCHIVE or manifest["patch"] != PATCH:
        raise ValueError("candidate source pins disagree")
    target = TARGETS[platform_id].minimum
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = target
    flags = ["-arch", arch, f"-mmacosx-version-min={target}"]
    work.mkdir()
    archive = work / URL.split("/")[-1]
    source = work / "mupdf-1.28.5-source"
    directory = NATIVE / platform_id
    directory.mkdir()
    commands = []
    with (directory / "build-trace.txt").open("w", encoding="utf-8") as trace:
        def run(*args):
            command = shlex.join(list(map(str, args)))
            commands.append(command)
            print(command, flush=True)
            print(command, file=trace, flush=True)
            subprocess.run(args, cwd=ROOT, check=True, stdout=trace, stderr=subprocess.STDOUT)

        run("curl", "--fail", "--location", "--retry", "3", URL, "-o", archive)
        run(sys.executable, "scripts/prepare_mupdf.py", archive, work)
        commands[-1] = PATCH["command"]
        run("make", "-C", source, "-j3", "build=release", "verbose=yes", "build/release/mutool",
            "HAVE_X11=no", "HAVE_GLUT=no", "HAVE_LIBCRYPTO=no", "HAVE_CURL=no", "USE_SYSTEM_LIBS=no",
            "XCFLAGS=" + " ".join(flags), "XLDFLAGS=" + " ".join(flags))
        shutil.copy(source / "build/release/mutool", directory / "mutool")
        run("xcrun", "clang", *flags, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "addon/native/session-lock-macos.c", "-o", directory / "session-lock")
        for name in ("mutool", "session-lock"):
            run("codesign", "--force", "--sign", "-", directory / name)
            run("xcrun", "otool", "-L", directory / name)
            run("xcrun", "vtool", "-show-build", directory / name)

    files = [inspect(name, (directory / name).read_bytes(), platform_id) for name in ("mutool", "session-lock")]
    record = {
        "schemaVersion": 1, "platform": platform_id, "sourceRevision": revision,
        "source": {"url": URL, "sha256": ARCHIVE}, "patch": PATCH,
        "helperSourceSha256": digest(NATIVE / "session-lock-macos.c"),
        "buildInputs": {path: digest(ROOT / path) for path in INPUTS},
        "toolchain": toolchain, "target": target, "commands": commands, "files": files,
    }
    (directory / "build-record.json").write_text(json.dumps(record, indent=2) + "\n")
    entries = [{"name": f["name"], "path": f"{platform_id}/{f['name']}",
                "sha256": f["sha256"], "executable": True} for f in files]
    os_name, abi = PLATFORMS[platform_id]
    manifest["platforms"][platform_id] = {
        "os": os_name, "abi": abi, "files": entries,
        "artifact": hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest(),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    with (ROOT / "addon/BUILD-RECORD.md").open("a", encoding="utf-8") as summary:
        print(f"\n## macOS {arch} candidate\n", file=summary)
        print(f"Deployment target: {target}. Built on `{toolchain['runner']}` image `{toolchain['image']}`.",
              f"See `native/{platform_id}/build-record.json` and `build-trace.txt` for the toolchain and commands.",
              f"Revision `{revision}` uses the same MuPDF preparation as Linux (patch `{PATCH['sha256']}`).\n", file=summary)
        for f in files:
            print(f"- `{f['name']}` SHA-256 `{f['sha256']}`; minimum macOS {f['minimumOS']}; "
                  f"imports: {', '.join(f['needed'])}", file=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=TARGETS)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    build(args.platform, args.work.resolve())
