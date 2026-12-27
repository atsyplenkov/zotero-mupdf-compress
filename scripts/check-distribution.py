#!/usr/bin/env python3
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import zipfile
from urllib.parse import urlsplit

import macos_native
from native_manifest import PLATFORMS, parse_json, program_names, verify_components
from prepare_mupdf import PATCH

REPO = pathlib.Path(__file__).resolve().parent.parent
XPI = REPO / ".scaffold/build/mu-pdf-compress.xpi"
MUPDF_SOURCE = "https://casper.mupdf.com/downloads/archive/mupdf-1.28.5-source.tar.gz"
MUPDF_SHA256 = "98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934"
UPDATE_JSON = REPO / ".scaffold/build/update.json"
UPDATE_URL = "https://github.com/atsyplenkov/zotero-mupdf-compress/releases/download/release/update.json"
SHA256 = re.compile(r"[a-f0-9]{64}")
REQUIRED = [
    "LICENSE",
    "SOURCE.md",
    "THIRD-PARTY.md",
    "BUILD-RECORD.md",
    "native/build-engine.sh",
    "native/backport.patch",
    "native/upstream.patch",
    "source/scripts/prepare_mupdf.py",
    "native/linux.Dockerfile",
    "native/session-lock.c",
    "native/session-lock-macos.c",
    "source/scripts/build_macos.py",
    "source/scripts/macos_native.py",
    "native/build-windows.ps1",
    "native/session-lock-windows.c",
    "native/linux-x86_64/build-record.json",
    "native/linux-x86_64/build-trace.txt",
    "source/scripts/inspect-linux-native.py",
    "source/scripts/extract-linux-candidate.py",
    "source/scripts/native_manifest.py",
    "source/scripts/candidate.py",
    "source/scripts/check-distribution.py",
    "source/.github/workflows/check.yml",
    "source/.gitattributes",
    "source/scripts/run-linux-candidate-tests.sh",
    "source/scripts/configure-windows-native.py",
    "source/scripts/inspect-windows-native.py",
    "source/scripts/record-windows-native.py",
    "source/.github/workflows/linux-candidate.yml",
    "source/.github/workflows/windows-candidate.yml",
    "source/.github/workflows/macos-candidate.yml",
    "native/digests.json",
    "native/components.json",
    "native/linux-x86_64/mutool",
    "native/linux-x86_64/session-lock",
    "notices/MuPDF-COPYING",
    "notices/Adobe-CMap-NOTICES.md",
    "notices/thirdparty/README",
    "notices/thirdparty/freetype/LICENSE.TXT",
    "notices/thirdparty/libjpeg/README",
    "notices/resources/README",
    "notices/resources/fonts/droid/NOTICE",
    "notices/resources/fonts/han/LICENSE.txt",
    "notices/resources/fonts/noto/COPYING",
    "notices/resources/fonts/sil/OFL.txt",
    "notices/resources/fonts/urw/OFL.txt",
    "notices/resources/hyphen/README",
    "notices/resources/hyphen/license/hyph-en-us.info",
    "notices/license-texts/GPL-3.0.txt",
    "notices/license-texts/LGPL-2.1.txt",
    "notices/license-texts/LGPL-3.0.txt",
    "notices/license-texts/LPPL-1.3c.txt",
    "notices/license-texts/SOURCES.md",
    "source/package.json",
    "source/package-lock.json",
    "source/tsconfig.json",
    "source/zotero-plugin.config.ts",
    "source/typings/global.d.ts",
    "source/LICENSE",
    "source/Makefile",
    "source/mise.toml",
    "source/mise.lock",
]
SOURCE_FILES = [
    "LICENSE",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "zotero-plugin.config.ts",
    "typings/global.d.ts",
    "Makefile",
    "mise.toml",
    "mise.lock",
    "scripts/inspect-linux-native.py",
    "scripts/extract-linux-candidate.py",
    "scripts/candidate.py",
    "scripts/check-distribution.py",
    ".github/workflows/check.yml",
    ".gitattributes",
    *macos_native.BUILD_SCRIPTS,
    "scripts/run-linux-candidate-tests.sh",
    "scripts/configure-windows-native.py",
    "scripts/inspect-windows-native.py",
    "scripts/record-windows-native.py",
    ".github/workflows/linux-candidate.yml",
    ".github/workflows/windows-candidate.yml",
    ".github/workflows/macos-candidate.yml",
]
AGPL = ("GNU AFFERO GENERAL PUBLIC LICENSE", "Version 3")


def inspect_packaged(archive, platform):
    family = platform.split("-")[0]
    with tempfile.TemporaryDirectory() as directory:
        for name in program_names(PLATFORMS[platform][0]):
            (pathlib.Path(directory) / name).write_bytes(archive.read(f"native/{platform}/{name}"))
        result = subprocess.run(
            [sys.executable, REPO / f"scripts/inspect-{family}-native.py", directory],
            text=True, capture_output=True,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip())
        return json.loads(result.stdout)


def main(source_revision=None, candidate=None) -> int:
    package = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
    problems: list[str] = []

    def require(condition: bool, message: str) -> None:
        if not condition:
            problems.append(message)

    xpi, update = XPI, UPDATE_JSON
    if candidate is not None:
        xpi = candidate / f"mu-pdf-compress_{package['version']}.xpi"
        update = candidate / "update.json"
        source = candidate / MUPDF_SOURCE.split("/")[-1]
        revision_file = candidate / "REVISION"
        require(revision_file.is_file() and revision_file.read_bytes().strip() == source_revision.encode(),
                "candidate revision mismatch or missing REVISION")
        require(source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == MUPDF_SHA256,
                "MuPDF source archive checksum mismatch")
    if not xpi.is_file():
        print(f"Missing {xpi}; run npm run build first", file=sys.stderr)
        return 1

    with zipfile.ZipFile(xpi) as archive:
        names = set(archive.namelist())
        read = archive.read

        missing = [name for name in REQUIRED if name not in names]
        require(not missing, f"XPI is missing: {', '.join(missing)}")
        if missing:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1

        for path in ("bootstrap.js", "content/scripts/mupdf-compress.js"):
            require(path in names and bool(read(path).strip()), f"Missing or empty startup script: {path}")

        manifest = parse_json(read("manifest.json"))
        zotero = manifest.get("applications", {}).get("zotero", {})
        require(manifest.get("manifest_version") == 2, "manifest_version must be 2")
        require(manifest.get("name") == package["config"]["addonName"], "manifest name differs from package config")
        require(manifest.get("version") == package["version"], "manifest version differs from package.json")
        require(zotero.get("id") == package["config"]["addonID"], "manifest add-on ID differs from package config")
        update_url = str(zotero.get("update_url", ""))
        require(bool(update_url), "manifest update_url is empty")
        require(
            urlsplit(update_url).hostname not in (None, "", "localhost"),
            "manifest update_url has no host",
        )
        require(
            update_url == UPDATE_URL,
            "manifest update_url is not the GitHub releases update manifest",
        )
        require(zotero.get("strict_min_version") == "10.0", "manifest must require Zotero 10")
        require(zotero.get("strict_max_version") == "11.*", "manifest must be limited to Zotero 11")
        require(update.is_file(), f"Missing {update}")
        if update.is_file():
            published = parse_json(update.read_bytes())
            updates = published.get("addons", {}).get(package["config"]["addonID"], {}).get("updates", [])
            if not isinstance(updates, list):
                updates = []
            version = package["version"]
            link = (
                "https://github.com/atsyplenkov/zotero-mupdf-compress/releases/download/"
                f"v{version}/mu-pdf-compress.xpi"
            )
            entry = updates[0] if len(updates) == 1 and updates[0].get("version") == version else None
            require(entry is not None, "update.json has no entry for the package version")
            if entry is not None:
                compatibility = (entry.get("applications") or {}).get("zotero") or {}
                require(
                    entry.get("update_link") == link,
                    "update.json update_link is not the GitHub release XPI",
                )
                require(
                    entry.get("update_hash") == "sha512:" + hashlib.sha512(xpi.read_bytes()).hexdigest(),
                    "update.json update_hash does not match the built XPI",
                )
                require(
                    compatibility.get("strict_min_version") == zotero.get("strict_min_version"),
                    "update.json strict_min_version differs from the manifest",
                )
                require(
                    compatibility.get("strict_max_version") == zotero.get("strict_max_version"),
                    "update.json strict_max_version differs from the manifest",
                )

        for name in ("LICENSE", "notices/MuPDF-COPYING"):
            text = read(name).decode("utf-8", errors="replace")
            for phrase in AGPL:
                require(phrase in text, f"{name} does not contain {phrase!r}")

        addon = REPO / "addon"
        for path in [REPO / "LICENSE", addon / "SOURCE.md", addon / "THIRD-PARTY.md",
                     *addon.glob("native/session-lock*.c"), *(addon / "notices").rglob("*")]:
            if path.is_file():
                entry = path.relative_to(addon).as_posix() if path.is_relative_to(addon) else "LICENSE"
                require(entry in names and read(entry) == path.read_bytes(), f"missing or changed asset: {entry}")

        digests = parse_json(read("native/digests.json"))
        for name in ("mutool", "session-lock"):
            digest = str(digests.get(name, ""))
            require(bool(SHA256.fullmatch(digest)), f"digests.json has no valid {name} digest")
            actual = hashlib.sha256(read("native/linux-x86_64/" + name)).hexdigest()
            require(actual == digest, f"packaged {name} does not match its recorded digest")
            require(actual in read("BUILD-RECORD.md").decode(), f"BUILD-RECORD.md does not state the {name} digest")
        try:
            components = parse_json(read("native/components.json"))
            verify_components(archive, components, "linux-x86_64")
        except ValueError as error:
            for problem in [*problems, str(error)]:
                print(problem, file=sys.stderr)
            return 1
        require(components.get("source") == MUPDF_SOURCE, "components.json source URL differs from the pin")
        require(components.get("sourceSha256") == MUPDF_SHA256, "components.json source checksum differs from the pin")
        platforms = components["platforms"]
        if source_revision is not None:
            require(platforms.keys() == PLATFORMS.keys(), f"required platforms: {', '.join(PLATFORMS)}")
            allowed = set(REQUIRED)
            for target, (os_name, _) in PLATFORMS.items():
                for name in (*program_names(os_name), "build-record.json", "build-trace.txt"):
                    allowed.add(f"native/{target}/{name}")
            for name in names - allowed:
                if name.startswith("native/") and not name.endswith("/"):
                    require(False, f"undeclared native file: {name}")
        require(components.get("patch") == digests.get("patch") == PATCH, "manifest patch mismatch")
        shared = {
            "addon/native/upstream.patch": "native/upstream.patch",
            "addon/native/backport.patch": "native/backport.patch",
            "scripts/prepare_mupdf.py": "source/scripts/prepare_mupdf.py",
        }
        for path, entry in shared.items():
            require(read(entry) == (REPO / path).read_bytes(), f"packaged build recipe differs: {path}")
        for entry, key in (("native/upstream.patch", "upstreamSha256"), ("native/backport.patch", "sha256")):
            require(hashlib.sha256(read(entry)).hexdigest() == PATCH[key], f"patch mismatch: {entry}")
        records = {}
        for platform, declaration in platforms.items():
            entry = f"native/{platform}/build-record.json"
            if entry not in names:
                require(False, f"missing build record: {platform}")
                continue
            evidence = parse_json(read(entry))
            records[platform] = evidence
            if source_revision is not None:
                require(evidence.get("sourceRevision") == source_revision, f"wrong source revision: {platform}")
            require(evidence.get("source") == {"url": MUPDF_SOURCE, "sha256": MUPDF_SHA256},
                    f"{platform} source mismatch")
            require(evidence.get("patch") == PATCH and PATCH["command"] in evidence.get("commands", []),
                    f"{platform} patch mismatch")
            for path, packaged in shared.items():
                require(evidence.get("buildInputs", {}).get(path) == hashlib.sha256(read(packaged)).hexdigest(),
                        f"{platform} build recipe mismatch: {path}")
            outputs = {item["name"]: item["sha256"] for item in declaration["files"]}
            measurements = evidence.get("files", [])
            label = declaration["os"] if declaration["os"] != "WINNT" else "Windows"
            require(len(outputs) == len(measurements) and
                    outputs == {item.get("name"): item.get("sha256") for item in measurements},
                    f"{label} build record digest mismatch")
            trace = f"native/{platform}/build-trace.txt"
            require(trace in names and bool(read(trace).strip()), f"missing build trace: {platform}")
            if source_revision is not None and platform in ("linux-x86_64", "windows-x86_64"):
                try:
                    require(inspect_packaged(archive, platform) == measurements,
                            f"{platform} measurements differ from build record")
                except ValueError as error:
                    require(False, str(error))
            if platform in macos_native.TARGETS:
                require(evidence.get("schemaVersion") == 1 and evidence.get("platform") == platform and
                        evidence.get("target") == macos_native.TARGETS[platform].minimum, f"invalid macOS target: {platform}")
                revision = evidence.get("sourceRevision", "")
                require(bool(re.fullmatch("[a-f0-9]{40}", revision)), f"wrong source revision: {platform}")
                require(all(evidence.get("toolchain", {}).get(key) for key in
                            ("runner", "image", "os", "xcode", "sdk", "clang", "make")), f"incomplete toolchain: {platform}")
                helper = read("native/session-lock-macos.c")
                require(evidence.get("helperSourceSha256") == hashlib.sha256(helper).hexdigest() and
                        helper == (REPO / "addon/native/session-lock-macos.c").read_bytes(), f"wrong helper: {platform}")
                for script in macos_native.BUILD_SCRIPTS:
                    require(evidence.get("buildInputs", {}).get(script) == hashlib.sha256(read("source/" + script)).hexdigest(),
                            f"{platform} build recipe mismatch: {script}")
                try:
                    actual = [macos_native.inspect(name, read(f"native/{platform}/{name}"), platform)
                              for name in ("mutool", "session-lock")]
                    require(actual == measurements, f"{platform} Mach-O measurements differ from build record")
                    require(all(item["sha256"] in read("BUILD-RECORD.md").decode() for item in actual),
                            f"missing macOS digest: {platform}")
                except ValueError as error:
                    require(False, f"{platform}: {error}")
        for component in platforms["linux-x86_64"]["files"]:
            name = component["name"]
            if name in ("mutool", "session-lock"):
                require(component["sha256"] == digests.get(name), f"{name} digest records disagree")

        require(digests.get("source") == MUPDF_SOURCE, "digests.json source URL differs from the pin")
        require(digests.get("sourceSha256") == MUPDF_SHA256, "digests.json source checksum differs from the pin")

        source = read("SOURCE.md").decode()
        require(MUPDF_SOURCE in source, "SOURCE.md does not name the pinned MuPDF source")
        require(MUPDF_SHA256 in source, "SOURCE.md does not state the pinned source checksum")
        record = read("BUILD-RECORD.md").decode()
        require("not" in record.lower(), "BUILD-RECORD.md does not state its limits")
        build = records["linux-x86_64"]
        require(build.get("schemaVersion") == 1 and build.get("platform") == "linux-x86_64", "invalid Linux build record")
        require(bool(re.fullmatch(r"[a-f0-9]{40}", build.get("sourceRevision", ""))), "build record has no source revision")
        require(build.get("helperSourceSha256") == hashlib.sha256(read("native/session-lock.c")).hexdigest(), "build record helper source mismatch")
        for path, entry in {
            "addon/native/build-engine.sh": "native/build-engine.sh",
            "addon/native/linux.Dockerfile": "native/linux.Dockerfile",
            "scripts/inspect-linux-native.py": "source/scripts/inspect-linux-native.py",
        }.items():
            require(build.get("buildInputs", {}).get(path) == hashlib.sha256(read(entry)).hexdigest(), f"build recipe mismatch: {path}")
            require(read(entry) == (REPO / path).read_bytes(), f"packaged build recipe differs: {path}")
        container = build.get("container", {})
        require(bool(re.fullmatch(r"ubuntu:22\.04@sha256:[a-f0-9]{64}", container.get("base", ""))), "build container must pin Ubuntu 22.04 by digest")
        require(bool(re.fullmatch(r"sha256:[a-f0-9]{64}", container.get("imageId", ""))), "build record has no container image identity")
        require('VERSION_ID="22.04"' in container.get("osRelease", ""), "build record OS is not Ubuntu 22.04")
        require(bool(build.get("commands")), "build record has no commands")
        require(all(build.get("toolchain", {}).get(key) for key in ("cc", "cxx", "make", "binutils", "packages")), "build record has incomplete toolchain evidence")
        measured = {item["name"]: item for item in build.get("files", [])}
        require(set(measured) == {"mutool", "session-lock"}, "build record is missing executable measurements")
        for name, item in measured.items():
            version = item.get("glibcMax", "")
            valid_version = bool(re.fullmatch(r"[0-9]+\.[0-9]+", version))
            require(valid_version and tuple(map(int, version.split("."))) <= (2, 35), f"{name} exceeds the glibc 2.35 target")
            require(item.get("interpreter") == "/lib64/ld-linux-x86-64.so.2", f"{name} has an unexpected ELF interpreter")
            needed = set(item.get("needed", []))
            require("libc.so.6" in needed and needed <= {"libc.so.6", "libm.so.6"}, f"{name} has unexpected runtime libraries")
            require(f"GLIBC_{version}" in record, f"BUILD-RECORD.md is missing measured {name} requirements")

        if "windows-x86_64" in platforms:
            windows_record = "native/windows-x86_64/build-record.json"
            windows_trace = "native/windows-x86_64/build-trace.txt"
            require(windows_record in names, "missing Windows build record")
            require(windows_trace in names, "missing Windows build trace")
            if windows_record in names:
                win_build = records["windows-x86_64"]
                require(win_build.get("schemaVersion") == 1 and win_build.get("platform") == "windows-x86_64", "invalid Windows build record")
                require(bool(re.fullmatch(r"[a-f0-9]{40}", win_build.get("sourceRevision", ""))), "Windows build record has no source revision")
                require(win_build.get("helperSourceSha256") == hashlib.sha256(read("native/session-lock-windows.c")).hexdigest(), "Windows helper source mismatch")
                for path, entry in {
                    "addon/native/build-windows.ps1": "native/build-windows.ps1",
                    "scripts/configure-windows-native.py": "source/scripts/configure-windows-native.py",
                    "scripts/inspect-windows-native.py": "source/scripts/inspect-windows-native.py",
                    "scripts/record-windows-native.py": "source/scripts/record-windows-native.py",
                }.items():
                    require(win_build.get("buildInputs", {}).get(path) == hashlib.sha256(read(entry)).hexdigest(), f"Windows build recipe mismatch: {path}")
                    require(read(entry) == (REPO / path).read_bytes(), f"packaged Windows build recipe differs: {path}")
                require(win_build.get("target") == "Windows 10 x64", "invalid Windows target")
                require(win_build.get("runtime") == "MSVC static CRT (/MT)", "Windows build does not select static CRT")
                require(bool(win_build.get("configuration")) and bool(win_build.get("commands")), "Windows build record is incomplete")
                require(all(win_build.get("toolchain", {}).get(key) for key in
                            ("runner", "runner_version", "os_version", "msbuild", "msvc", "sdk")), "Windows toolchain evidence is incomplete")
                measurements = {item["name"]: item for item in win_build.get("files", [])}
                require(set(measurements) == {"mutool.exe", "session-lock.exe"}, "Windows build measurements are incomplete")
                for name, item in measurements.items():
                    require(item.get("machine") == "AMD64", f"Windows build record has wrong architecture: {name}")
                    require(item.get("delayImports") == [], f"Windows build record has delay imports: {name}")
                    require(isinstance(item.get("needed"), list), f"Windows build record lacks imports: {name}")
                    require(item.get("sha256", "") in record, f"BUILD-RECORD.md is missing Windows {name} digest")

        for name in SOURCE_FILES:
            require(
                read("source/" + name) == (REPO / name).read_bytes(),
                f"source/{name} differs from the repository file",
            )
        for path in sorted((REPO / "src").rglob("*")):
            if not path.is_file():
                continue
            entry = "source/src/" + path.relative_to(REPO / "src").as_posix()
            require(entry in names, f"XPI is missing extension source {entry}")
            if entry in names:
                require(read(entry) == path.read_bytes(), f"{entry} differs from the repository file")

    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    print(f"Distribution checks passed for {xpi.name}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-revision")
    parser.add_argument("--candidate", type=pathlib.Path)
    args = parser.parse_args()
    if args.candidate and not args.source_revision:
        parser.error("--candidate requires --source-revision")
    sys.exit(main(args.source_revision, args.candidate))
