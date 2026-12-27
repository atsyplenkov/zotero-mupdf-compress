# SPDX-License-Identifier: AGPL-3.0-or-later
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
import zipfile

from macos_native_test import executable
from inspect_windows_native_test import executable as pe

SPEC = importlib.util.spec_from_file_location(
    "distribution", Path(__file__).with_name("check-distribution.py")
)
distribution = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(distribution)


def artifact_identity(files):
    return hashlib.sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mupdf-distribution-")
        self.addCleanup(self.temporary.cleanup)
        self.original_xpi = distribution.XPI
        self.original_update = distribution.UPDATE_JSON
        self.addCleanup(self.restore_paths)
        with zipfile.ZipFile(self.original_xpi) as archive:
            self.files = {name: archive.read(name) for name in archive.namelist()}
        self.update = json.loads(self.original_update.read_text())
        distribution.XPI = Path(self.temporary.name) / "candidate.xpi"
        distribution.UPDATE_JSON = Path(self.temporary.name) / "update.json"

    def restore_paths(self):
        distribution.XPI = self.original_xpi
        distribution.UPDATE_JSON = self.original_update

    def check(self, **options):
        with zipfile.ZipFile(distribution.XPI, "w") as archive:
            for name, content in self.files.items():
                archive.writestr(name, content)
        entries = self.update["addons"]["mupdf-compress@atsyplenkov.github.io"]["updates"]
        entries[0]["update_hash"] = "sha512:" + hashlib.sha512(distribution.XPI.read_bytes()).hexdigest()
        distribution.UPDATE_JSON.write_text(json.dumps(self.update))
        output = io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            result = distribution.main(**options)
        return result, output.getvalue()

    def test_universal_candidate_cannot_fall_back_to_the_checkout_linux_build(self):
        result, output = self.check(source_revision="a" * 40)
        self.assertEqual(result, 1, output)
        self.assertIn("required platforms", output)
        self.assertIn("wrong source revision: linux-x86_64", output)

    def test_retained_candidate_requires_the_pinned_source_archive(self):
        self.add_universal_components()
        self.check()
        directory = Path(self.temporary.name)
        version = json.loads(self.files["source/package.json"])["version"]
        distribution.XPI.rename(directory / f"mu-pdf-compress_{version}.xpi")
        (directory / "REVISION").write_text("a" * 40)
        (directory / "mupdf-1.28.5-source.tar.gz").write_bytes(b"wrong source")
        result = subprocess.run([
            sys.executable, "scripts/check-distribution.py", "--candidate", directory,
            "--source-revision", "a" * 40,
        ], cwd=distribution.REPO, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("archive checksum", result.stderr)
        (directory / "REVISION").unlink()
        result = subprocess.run(result.args, cwd=distribution.REPO, capture_output=True, text=True)
        self.assertIn("candidate revision mismatch", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_universal_candidate_rejects_an_undeclared_native_library(self):
        self.add_universal_components()
        self.files["native/windows-x86_64/stale.dll"] = b"old"
        result, output = self.check(source_revision="a" * 40)
        self.assertEqual(result, 1, output)
        self.assertIn("stale.dll", output)

    def test_accepts_complete_candidate(self):
        result, output = self.check()
        self.assertEqual(result, 0, output)
        if sys.platform != "linux" or platform.machine() != "x86_64":
            return
        destination = Path(self.temporary.name) / "native"
        manifest = destination.with_suffix(".json")
        subprocess.run([
            sys.executable, "scripts/extract-linux-candidate.py", "--manifest-output", manifest,
            distribution.XPI, destination,
        ], check=True, cwd=distribution.REPO)
        self.check_runtime(MUPDF_NATIVE_MANIFEST=str(manifest), MUPDF_NATIVE_DIR=str(destination))

    def check_runtime(self, **environment):
        subprocess.run([
            "node", "--test", "--test-reporter=dot",
            "src/native-extraction.test.ts",
        ], cwd=distribution.REPO, check=True, env={**os.environ, **environment})

    def test_rejects_two_complete_sets_for_one_runtime(self):
        components = json.loads(self.files["native/components.json"])
        linux = components["platforms"]["linux-x86_64"]
        files = []
        for component in linux["files"]:
            path = "linux-other/" + component["name"]
            self.files["native/" + path] = self.files["native/" + component["path"]]
            files.append(dict(component, path=path))
        components["platforms"]["linux-other"] = dict(linux, files=files, artifact=artifact_identity(files))
        self.assert_unsupported_runtime(components, "ambiguous runtime: Linux x86_64-gcc3")

    def test_rejects_wrong_linux_abi(self):
        components = json.loads(self.files["native/components.json"])
        components["platforms"]["linux-x86_64"]["abi"] = "aarch64-gcc3"
        self.assert_unsupported_runtime(components, "incorrect runtime selection: linux-x86_64")

    def add_mac_candidates(self):
        manifest = json.loads(self.files["native/components.json"])
        linux = json.loads(self.files["native/linux-x86_64/build-record.json"])
        for arch, abi, version, data in (
            ("x86_64", "x86_64-gcc3", "10.15", executable()),
            ("arm64", "aarch64-gcc3", "11.0", executable(0x100000C, 0, 0x0B0000)),
        ):
            platform_id = "macos-" + arch
            files, measurements = [], []
            for name in ("mutool", "session-lock"):
                path = f"{platform_id}/{name}"
                self.files["native/" + path] = data + name.encode()
                digest = hashlib.sha256(self.files["native/" + path]).hexdigest()
                files.append(dict(name=name, path=path, sha256=digest, executable=True))
                measurements.append(dict(name=name, sha256=digest, machine=arch, minimumOS=version,
                                         needed=["/usr/lib/libSystem.B.dylib"]))
                self.files["BUILD-RECORD.md"] += digest.encode()
            manifest["platforms"][platform_id] = dict(os="Darwin", abi=abi, files=files, artifact=artifact_identity(files))
            self.files["native/components.json"] = json.dumps(manifest).encode()
            inputs = {path: hashlib.sha256((distribution.REPO / path).read_bytes()).hexdigest() for path in
                      ("scripts/build_macos.py", "scripts/macos_native.py", "scripts/native_manifest.py")}
            record = {
                "schemaVersion": 1, "platform": platform_id, "sourceRevision": "a" * 40,
                "source": linux["source"], "patch": linux["patch"], "target": version,
                "commands": [linux["patch"]["command"], "make", "clang"],
                "buildInputs": {**linux["buildInputs"], **inputs},
                "helperSourceSha256": hashlib.sha256(self.files["native/session-lock-macos.c"]).hexdigest(),
                "toolchain": dict.fromkeys(("runner", "image", "os", "xcode", "sdk", "clang", "make"), "test"),
                "files": measurements,
            }
            entry = f"native/{platform_id}/build-record.json"
            self.files[entry] = json.dumps(record).encode()
            self.files[f"native/{platform_id}/build-trace.txt"] = b"test trace"
            yield platform_id, data, entry, record

    def test_mac_candidates_bind_both_programs_to_their_measured_architecture(self):
        for platform_id, data, entry, record in self.add_mac_candidates():
            measurements = record["files"]
            version = record["target"]
            result, output = self.check()
            self.assertEqual(result, 0, output)
            destination = Path(self.temporary.name) / platform_id
            subprocess.run([sys.executable, "scripts/extract-linux-candidate.py", "--platform", platform_id,
                            distribution.XPI, destination], cwd=distribution.REPO, check=True)
            self.assertEqual((destination / "mutool").read_bytes(), data + b"mutool")
            measurements[1]["minimumOS"] = "14.0"
            self.files[entry] = json.dumps(record).encode()
            result, output = self.check()
            self.assertEqual(result, 1, output)
            self.assertIn("Mach-O measurements", output)
            measurements[1]["minimumOS"] = version
            self.files[entry] = json.dumps(record).encode()

    def assert_unsupported_runtime(self, components, diagnostic):
        self.files["native/components.json"] = json.dumps(components).encode()
        result, output = self.check()
        with self.subTest(tool="distribution"):
            self.assertEqual(result, 1, output)
            self.assertIn(diagnostic, output)
            self.assertNotIn("update_hash", output)
        destination = Path(self.temporary.name) / "native"
        with self.subTest(tool="extractor"):
            extraction = subprocess.run([
                sys.executable, "scripts/extract-linux-candidate.py", distribution.XPI, destination,
            ], cwd=distribution.REPO, capture_output=True, text=True)
            self.assertEqual(extraction.returncode, 1)
            self.assertIn(diagnostic, extraction.stderr)
            self.assertFalse(destination.exists())
        manifest = destination.with_suffix(".json")
        manifest.write_bytes(self.files["native/components.json"])
        self.check_runtime(MUPDF_REJECTED_MANIFEST=str(manifest))

    def test_requires_nonempty_startup_scripts(self):
        for path in ("bootstrap.js", "content/scripts/mupdf-compress.js"):
            original = self.files.pop(path)
            for state in ("missing", "empty"):
                with self.subTest(path=path, state=state):
                    if state == "empty":
                        self.files[path] = b""
                    result, output = self.check()
                    self.assertEqual(result, 1, output)
                    self.assertIn(path, output)
                    self.assertNotIn("update_hash", output)
            self.files[path] = original

    def test_windows_checkout_preserves_recorded_native_build_inputs(self):
        record = json.loads(self.files["native/linux-x86_64/build-record.json"])
        paths = ["addon/native/session-lock.c", *record["buildInputs"]]
        checkout = Path(self.temporary.name) / "checkout"
        subprocess.run([
            "git", "-c", "core.autocrlf=true", "-c", "core.eol=crlf",
            "checkout-index", f"--prefix={checkout.as_posix()}/", "--", *paths,
        ], cwd=distribution.REPO, check=True, capture_output=True)
        for path in paths:
            entry = path.removeprefix("addon/") if path.startswith("addon/") else f"source/{path}"
            self.files[entry] = (checkout / path).read_bytes()
        result, output = self.check()
        self.assertEqual(result, 0, output)

    def test_rejects_altered_native_component(self):
        self.files["native/linux-x86_64/session-lock"] = b"altered helper"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("component digest mismatch", output)

    def test_rejects_stale_artifact_identity(self):
        components = json.loads(self.files["native/components.json"])
        components["platforms"]["linux-x86_64"]["artifact"] = "0" * 64
        self.files["native/components.json"] = json.dumps(components).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("artifact identity", output)

    def test_rejects_duplicate_platform_keys_before_json_can_discard_them(self):
        manifest = self.files["native/components.json"]
        self.files["native/components.json"] = manifest.replace(
            b'"platforms": {', b'"platforms": {"linux-x86_64": {},', 1)
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("duplicate key: linux-x86_64", output)

    def test_rejects_changed_notice_even_with_matching_update_hash(self):
        self.files["notices/resources/fonts/droid/NOTICE"] = b"wrong notice"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("fonts/droid/NOTICE", output)

    def test_rejects_component_names_not_accepted_by_runtime(self):
        components = json.loads(self.files["native/components.json"])
        platform = components["platforms"]["linux-x86_64"]
        name = "_support.so"
        content = b"required runtime file"
        platform["files"].append({
            "name": name, "path": f"linux-x86_64/{name}",
            "sha256": hashlib.sha256(content).hexdigest(), "executable": False,
        })
        platform["artifact"] = artifact_identity(platform["files"])
        self.files["native/components.json"] = json.dumps(components).encode()
        self.files[f"native/linux-x86_64/{name}"] = content
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("invalid component name", output)

    def test_rejects_absent_required_runtime_file(self):
        components = json.loads(self.files["native/components.json"])
        platform = components["platforms"]["linux-x86_64"]
        platform["files"].append({
            "name": "runtime.so", "path": "linux-x86_64/runtime.so",
            "sha256": "0" * 64, "executable": False,
        })
        platform["artifact"] = artifact_identity(platform["files"])
        self.files["native/components.json"] = json.dumps(components).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("missing component: native/linux-x86_64/runtime.so", output)

    def test_rejects_a_higher_glibc_requirement(self):
        record = json.loads(self.files["native/linux-x86_64/build-record.json"])
        record["files"][0]["glibcMax"] = "2.43"
        self.files["native/linux-x86_64/build-record.json"] = json.dumps(record).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("exceeds the glibc 2.35 target", output)

    def test_rejects_disagreement_with_packaged_patch(self):
        path = "native/linux-x86_64/build-record.json"
        record = json.loads(self.files[path])
        record["patch"] = {"sha256": "0" * 64}
        self.files[path] = json.dumps(record).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("patch mismatch", output)

    def test_rejects_mismatched_helper_source(self):
        self.files["native/session-lock.c"] += b"\n/* changed source */\n"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("helper source mismatch", output)

    def test_rejects_mismatched_build_recipe(self):
        self.files["native/build-engine.sh"] += b"\n# changed recipe\n"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("build recipe mismatch", output)

    def add_windows_candidate(self, machine=0x8664):
        components = json.loads(self.files["native/components.json"])
        names = ("mutool.exe", "session-lock.exe")
        files = []
        measured = []
        for name in names:
            data = pe(machine=machine) + name.encode()
            checksum = hashlib.sha256(data).hexdigest()
            files.append({"name": name, "path": f"windows-x86_64/{name}", "sha256": checksum, "executable": True})
            measured.append({"name": name, "sha256": checksum, "machine": "AMD64",
                             "osVersion": "6.0", "subsystemVersion": "6.0", "needed": ["kernel32.dll"], "delayImports": []})
            self.files[f"native/windows-x86_64/{name}"] = data
            self.files["BUILD-RECORD.md"] += ("\n" + checksum).encode()
        components["platforms"]["windows-x86_64"] = {
            "os": "WINNT", "abi": "x86_64-msvc", "artifact": artifact_identity(files), "files": files,
        }
        self.files["native/components.json"] = json.dumps(components).encode()
        inputs = {
            "addon/native/upstream.patch": "native/upstream.patch",
            "addon/native/backport.patch": "native/backport.patch",
            "scripts/prepare_mupdf.py": "source/scripts/prepare_mupdf.py",
            "addon/native/build-windows.ps1": "native/build-windows.ps1",
            "scripts/configure-windows-native.py": "source/scripts/configure-windows-native.py",
            "scripts/inspect-windows-native.py": "source/scripts/inspect-windows-native.py",
            "scripts/record-windows-native.py": "source/scripts/record-windows-native.py",
        }
        build = {
            "schemaVersion": 1, "platform": "windows-x86_64", "sourceRevision": "a" * 40,
            "source": {"url": distribution.MUPDF_SOURCE, "sha256": distribution.MUPDF_SHA256},
            "patch": components["patch"],
            "helperSourceSha256": hashlib.sha256(self.files["native/session-lock-windows.c"]).hexdigest(),
            "buildInputs": {key: hashlib.sha256(self.files[value]).hexdigest() for key, value in inputs.items()},
            "toolchain": {key: "test" for key in ("runner", "runner_version", "os_version", "msbuild", "msvc", "sdk")},
            "target": "Windows 10 x64", "runtime": "MSVC static CRT (/MT)",
            "configuration": "test", "commands": [components["patch"]["command"], "test"], "files": measured,
        }
        self.files["native/windows-x86_64/build-record.json"] = json.dumps(build).encode()
        self.files["native/windows-x86_64/build-trace.txt"] = b"test trace"

    def add_universal_components(self):
        path = "native/linux-x86_64/build-record.json"
        self.files[path] = json.dumps(dict(json.loads(self.files[path]), sourceRevision="a" * 40)).encode()
        list(self.add_mac_candidates())
        self.add_windows_candidate()

    def test_assemble_only_the_four_matching_builds(self):
        from candidate import assemble

        addon = Path(self.temporary.name) / "addon"
        inputs = addon.parent / "inputs"
        checkout = json.loads(self.files["native/components.json"])
        baseline = self.files["BUILD-RECORD.md"]
        (addon / "native").mkdir(parents=True)
        (addon / "BUILD-RECORD.md").write_bytes(baseline)
        (addon / "native/components.json").write_bytes(self.files["native/components.json"])
        self.add_universal_components()
        complete = json.loads(self.files["native/components.json"])
        for target, declaration in complete["platforms"].items():
            build = inputs / f"native-{target}"
            directory = build / "native" / target
            directory.mkdir(parents=True)
            for name, data in self.files.items():
                if name.startswith(f"native/{target}/") and not name.endswith("/"):
                    (directory / Path(name).name).write_bytes(data)
            manifest = {**checkout, "platforms": {**checkout["platforms"], target: declaration}}
            (build / "native/components.json").write_text(json.dumps(manifest))
            (build / "native/digests.json").write_bytes(self.files["native/digests.json"])
            summary = baseline + b"".join(f["sha256"].encode() for f in declaration["files"])
            if target == "windows-x86_64":
                summary = summary.replace(b"\n", b"\r\n")
            (build / "BUILD-RECORD.md").write_bytes(summary)
        windows = inputs / "native-windows-x86_64/native"
        helper = windows / "windows-x86_64/session-lock.exe"
        helper.rename(windows / "missing")
        with self.assertRaisesRegex(ValueError, "incomplete build"):
            assemble(inputs, addon, "a" * 40)
        (windows / "missing").rename(helper)
        original = (windows / "components.json").read_bytes()
        (windows / "components.json").write_text(json.dumps(complete))
        with self.assertRaisesRegex(ValueError, "declarations"):
            assemble(inputs, addon, "a" * 40)
        (windows / "components.json").write_bytes(original)
        directory = inputs / "native-macos-arm64"
        directory.rename(addon.parent / "missing")
        with self.assertRaises(ValueError):
            assemble(inputs, addon, "a" * 40)
        (addon.parent / "missing").rename(directory)
        with self.assertRaisesRegex(ValueError, "revision"):
            assemble(inputs, addon, "b" * 40)
        assemble(inputs, addon, "a" * 40)
        for name in list(self.files):
            if name.startswith(tuple(f"native/{target}/" for target in complete["platforms"])):
                del self.files[name]
        for path in addon.rglob("*"):
            if path.is_file():
                self.files[path.relative_to(addon).as_posix()] = path.read_bytes()
        self.assertEqual(json.loads(self.files["native/components.json"]), complete)
        result, output = self.check(source_revision="a" * 40)
        self.assertEqual(result, 0, output)

    def test_universal_candidate_checks_architecture_even_with_matching_hashes(self):
        self.add_universal_components()
        result, output = self.check(source_revision="a" * 40)
        self.assertEqual(result, 0, output)
        self.add_windows_candidate(machine=0xAA64)
        result, output = self.check(source_revision="a" * 40)
        self.assertEqual(result, 1, output)
        self.assertIn("unexpected PE architecture", output)

    def test_accepts_windows_candidate_with_matching_records(self):
        self.add_windows_candidate()
        result, output = self.check()
        self.assertEqual(result, 0, output)

    def test_rejects_different_windows_backport(self):
        self.add_windows_candidate()
        path = "native/windows-x86_64/build-record.json"
        build = json.loads(self.files[path])
        build["patch"]["revision"] = "0" * 40
        self.files[path] = json.dumps(build).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("windows-x86_64 patch mismatch", output)

    def test_requires_exact_packaged_patches(self):
        for path in ("native/upstream.patch", "native/backport.patch"):
            original = self.files.pop(path)
            for state in ("missing", "altered"):
                with self.subTest(path=path, state=state):
                    if state == "altered":
                        self.files[path] = original + b"\n"
                    result, output = self.check()
                    self.assertEqual(result, 1, output)
                    self.assertIn(path, output)
            self.files[path] = original

    def test_rejects_case_insensitive_windows_component_collisions(self):
        self.add_windows_candidate()
        components = json.loads(self.files["native/components.json"])
        platform = components["platforms"]["windows-x86_64"]
        extra = dict(platform["files"][0])
        extra["name"] = "MUTOOL.exe"
        extra["path"] = "windows-x86_64/MUTOOL.exe"
        platform["files"].append(extra)
        platform["artifact"] = artifact_identity(platform["files"])
        self.files["native/components.json"] = json.dumps(components).encode()
        self.files["native/windows-x86_64/MUTOOL.exe"] = self.files["native/windows-x86_64/mutool.exe"]
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("duplicate component name", output)

    def test_rejects_windows_executable_with_mismatched_build_record(self):
        self.add_windows_candidate()
        build = json.loads(self.files["native/windows-x86_64/build-record.json"])
        build["files"][0]["sha256"] = "0" * 64
        self.files["native/windows-x86_64/build-record.json"] = json.dumps(build).encode()
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("Windows build record digest mismatch", output)

    def test_rejects_compatibility_beyond_zotero_11(self):
        manifest = json.loads(self.files["manifest.json"])
        manifest["applications"]["zotero"]["strict_max_version"] = "12.*"
        self.files["manifest.json"] = json.dumps(manifest).encode()
        entries = self.update["addons"]["mupdf-compress@atsyplenkov.github.io"]["updates"]
        entries[0]["applications"]["zotero"]["strict_max_version"] = "12.*"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("limited to Zotero 11", output)

    def test_rejects_pre_zotero_10_compatibility_even_when_feed_matches(self):
        manifest = json.loads(self.files["manifest.json"])
        manifest["applications"]["zotero"]["strict_min_version"] = "6.999"
        self.files["manifest.json"] = json.dumps(manifest).encode()
        entries = self.update["addons"]["mupdf-compress@atsyplenkov.github.io"]["updates"]
        entries[0]["applications"]["zotero"]["strict_min_version"] = "6.999"
        result, output = self.check()
        self.assertEqual(result, 1, output)
        self.assertIn("Zotero 10", output)


if __name__ == "__main__":
    unittest.main()
