# SPDX-License-Identifier: AGPL-3.0-or-later
import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mupdf_advisories


def advisory(identifier, **bounds):
    match = {"criteria": "cpe:2.3:a:artifex:mupdf:*:*:*:*:*:*:*:*", "vulnerable": True, **bounds}
    return {"cve": {"id": identifier, "configurations": [{"nodes": [{"cpeMatch": [match]}]}]}}


def response(*entries, start=0, total=None):
    return io.BytesIO(json.dumps({
        "startIndex": start, "totalResults": len(entries) if total is None else total, "vulnerabilities": entries,
    }).encode())


class ReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.native = self.root / "addon/native"
        self.linux = self.native / "linux-x86_64"
        self.linux.mkdir(parents=True)
        (self.linux / "mutool").write_bytes(b"fixture")
        digest = hashlib.sha256(b"fixture").hexdigest()
        source = "https://casper.mupdf.com/downloads/archive/mupdf-1.30.0-source.tar.gz"
        self.digests = {"source": source, "sourceSha256": "a" * 64, "mutool": digest}
        files = [{"name": "mutool", "sha256": digest}]
        self.manifest = {
            "schemaVersion": 1, "source": source, "sourceSha256": "a" * 64,
            "platforms": {"linux-x86_64": {"os": "Linux", "files": files}},
        }
        self.record = {
            "schemaVersion": 1, "platform": "linux-x86_64", "files": files,
            "source": {"url": source, "sha256": "a" * 64},
        }
        self.product = [advisory("CVE-2025-1111", versionEndExcluding="1.30.0")]
        self.mentions = []

    def patched_build(self):
        repo = Path(__file__).resolve().parents[1]
        for path in ("addon/native/backport.patch", "addon/native/upstream.patch", "scripts/prepare_mupdf.py"):
            (self.root / path).parent.mkdir(exist_ok=True)
            shutil.copyfile(repo / path, self.root / path)
        metadata = json.loads((repo / "addon/native/components.json").read_text())
        record = json.loads((repo / "addon/native/linux-x86_64/build-record.json").read_text())
        for key in ("source", "sourceSha256", "patch"):
            self.manifest[key] = self.digests[key] = metadata[key]
        for key in ("source", "patch", "buildInputs", "commands"):
            self.record[key] = record[key]
        self.product = [advisory("CVE-2026-112036", versionEndIncluding="1.28.5")]

    def report(self, replies=None, *, review_ids=None):
        (self.native / "components.json").write_text(json.dumps(self.manifest))
        (self.native / "digests.json").write_text(json.dumps(self.digests))
        (self.linux / "build-record.json").write_text(json.dumps(self.record))
        output = io.StringIO()
        if replies is None:
            replies = [response(*self.product), response(*self.mentions)]
        reviews = mupdf_advisories.REVIEWS
        if review_ids is not None:
            reviews = {key: reviews[key] for key in review_ids}
        with (patch.object(mupdf_advisories, "REVIEWS", reviews),
              patch("urllib.request.urlopen", side_effect=replies), contextlib.redirect_stdout(output)):
            status = mupdf_advisories.main(self.root)
        return status, output.getvalue()

    def test_unpatched_source_outside_affected_range(self):
        status, text = self.report(review_ids=())
        self.assertEqual(status, 0, text)
        self.assertIn("MuPDF 1.30.0", text)
        self.assertIn(self.manifest["source"], text)
        self.assertIn("a" * 64, text)
        self.assertIn("Backport: none", text)
        self.assertIn("No advisories need review", text)

    def test_numeric_version_boundaries_and_exact_versions(self):
        self.product += [
            advisory("CVE-2025-2222", versionStartExcluding="1.9", versionEndIncluding="1.30.0"),
            advisory("CVE-2025-3333", criteria="cpe:2.3:a:artifex:mupdf:1.30.0:*:*:*:*:*:*:*"),
            advisory("CVE-2025-4444", versionStartIncluding="1.30.1"),
        ]
        status, text = self.report()
        self.assertEqual(status, 1, text)
        self.assertIn("REVIEW CVE-2025-2222 (upstream version match)", text)
        self.assertIn("https://nvd.nist.gov/vuln/detail/CVE-2025-3333", text)
        self.assertNotIn("CVE-2025-1111", text)
        self.assertNotIn("CVE-2025-4444", text)

    def test_uncertain_range_and_mention_with_no_product_data_stay_visible(self):
        self.product.append(advisory("CVE-2025-2222", versionEndIncluding="1.9a"))
        self.product.append(advisory("CVE-2025-3333", criteria="cpe:2.3:a:artifex:mupdf:1.30.*:*:*:*:*:*:*:*"))
        self.product.append(advisory("CVE-2025-4444", criteria="cpe:2.3:a:artifex:mupdf:1.10a:*:*:*:*:*:*:*"))
        self.mentions = self.product + [{"cve": {"id": "CVE-2026-3333"}}]
        status, text = self.report()
        self.assertEqual(status, 1, text)
        self.assertIn("REVIEW CVE-2025-2222 (uncertain range)", text)
        self.assertIn("REVIEW CVE-2025-3333 (uncertain range)", text)
        self.assertIn("REVIEW CVE-2026-3333 (MuPDF mention; no NVD configuration)", text)
        self.assertNotIn("CVE-2025-1111", text)
        self.assertNotIn("CVE-2025-4444", text)

    def test_negated_criteria_are_not_positive_version_matches(self):
        excluded = advisory("CVE-2025-2222", versionStartIncluding="1.30.0")
        excluded["cve"]["configurations"][0]["nodes"][0]["negate"] = True
        self.product.append(excluded)
        status, text = self.report()
        self.assertEqual(status, 1, text)
        self.assertIn("REVIEW CVE-2025-2222 (uncertain range)", text)
        self.assertNotIn("upstream version match", text)

    def test_only_the_documented_advisory_is_addressed(self):
        self.patched_build()
        status, text = self.report(review_ids=())
        self.assertEqual(status, 0, text)
        self.assertIn("3984925b660afb8a781ddf504021e91be1bc671e", text)
        self.assertIn("67e0dca8ef8e3b51246b2a9454428e6bec3746626558aa6a2f86ff6a197cde1f", text)
        self.assertIn("ADDRESSED CVE-2026-112036 (upstream version match", text)
        self.product.append(advisory("CVE-2026-1234", versionStartIncluding="1.28.5"))
        status, text = self.report(review_ids=())
        self.assertEqual(status, 1, text)
        self.assertIn("REVIEW CVE-2026-1234", text)

    def test_reviewed_mentions_show_release_evidence_separately_from_backport(self):
        self.patched_build()
        self.mentions = [
            {"cve": {"id": "CVE-2025-15569", "lastModified": "2026-06-17T08:38:02.857"}},
            {"cve": {"id": "CVE-2026-3308", "lastModified": "2026-07-25T10:10:00.167"}},
        ]
        status, text = self.report(review_ids=("CVE-2025-15569", "CVE-2026-3308"))
        self.assertEqual(status, 0, text)
        self.assertIn("UNAFFECTED CVE-2025-15569", text)
        self.assertIn("1.26.2", text)
        self.assertIn("https://github.com/ArtifexSoftware/mupdf/compare/ebb125334eb007d64e579204af3c264aadf2e244...1.28.5", text)
        self.assertIn("UNAFFECTED CVE-2026-3308", text)
        self.assertIn("1.27.0", text)
        self.assertIn("https://github.com/ArtifexSoftware/mupdf/compare/a26f0142e7d390d4a82c6e5ae0e312e07cc4ec85...1.28.5", text)
        self.assertIn("ADDRESSED CVE-2026-112036", text)

    def test_only_the_reviewed_legacy_range_is_unaffected(self):
        self.patched_build()
        legacy = advisory("CVE-2016-8674", versionEndIncluding="1.9a")
        legacy["cve"]["lastModified"] = "2026-06-17T00:54:47.240"
        self.product.append(legacy)
        self.mentions = [legacy]
        status, text = self.report(review_ids=("CVE-2016-8674",))
        self.assertEqual(status, 0, text)
        self.assertIn("UNAFFECTED CVE-2016-8674", text)
        self.assertIn("before 1.10", text)
        self.assertIn("https://nvd.nist.gov/vuln/detail/CVE-2016-8674", text)

        nodes = legacy["cve"]["configurations"][0]["nodes"]
        for bound in ("1.29a", "1.28.5"):
            with self.subTest(bound=bound):
                extra = advisory("CVE-2016-8674", versionEndIncluding=bound)
                extra["cve"]["lastModified"] = "2026-06-17T00:54:47.240"
                extra["cve"]["configurations"][0]["nodes"].extend(nodes)
                self.mentions = [extra]
                status, text = self.report()
                self.assertEqual(status, 1, text)
                self.assertIn("REVIEW CVE-2016-8674", text)
                self.assertNotIn("UNAFFECTED", text)

    def test_review_does_not_transfer_to_another_version_or_repacked_archive(self):
        self.product = [advisory("CVE-2025-1111", versionEndExcluding="1.26.0")]
        self.mentions = [{"cve": {"id": "CVE-2025-15569", "lastModified": "2026-06-17T08:38:02.857"}}]
        archive = "98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934"
        for version, sha in (("1.28.7", archive), ("1.28.5", "b" * 64)):
            with self.subTest(version=version):
                url = f"https://casper.mupdf.com/downloads/archive/mupdf-{version}-source.tar.gz"
                self.manifest.update(source=url, sourceSha256=sha)
                self.digests.update(source=url, sourceSha256=sha)
                self.record["source"] = {"url": url, "sha256": sha}
                status, text = self.report()
                self.assertEqual(status, 1, text)
                self.assertIn("REVIEW CVE-2025-15569", text)
                self.assertIn("reviewed source 1.28.5", text)
                self.assertNotIn("UNAFFECTED", text)

    def test_revised_nvd_data_overrides_an_earlier_review_in_either_query(self):
        self.patched_build()
        mention = {"cve": {"id": "CVE-2026-3308", "lastModified": "2026-07-25T10:10:00.167"}}
        match = advisory("CVE-2026-3308", versionEndIncluding="1.28.5")
        revised = {"cve": {"id": "CVE-2026-3308", "lastModified": "2026-12-26T00:00:00.000"}}
        for product, mentions, reason in (
            ([match], [mention], "upstream version match"),
            ([], [match], "upstream version match"),
            ([], [revised], "NVD record changed"),
        ):
            with self.subTest(product=product, mentions=mentions):
                status, text = self.report([response(*self.product, *product), response(*mentions)])
                self.assertEqual(status, 1, text)
                self.assertIn(f"REVIEW CVE-2026-3308 ({reason}", text)
                self.assertNotIn("UNAFFECTED", text)

    def test_development_commit_still_needs_release_evidence(self):
        self.patched_build()
        for entry in ({"cve": {"id": "CVE-2026-92413"}},
                      advisory("CVE-2026-92413", versionEndIncluding="1.27.0")):
            with self.subTest(entry=entry):
                self.mentions = [entry]
                status, text = self.report()
                self.assertEqual(status, 1, text)
                self.assertIn("REVIEW CVE-2026-92413", text)
                self.assertIn("release", text)
                self.assertIn("https://nvd.nist.gov/vuln/detail/CVE-2026-92413", text)

    def test_missing_nvd_entries_cannot_erase_decisions_or_pending_review(self):
        self.patched_build()
        status, text = self.report()
        self.assertEqual(status, 1, text)
        for identifier in ("CVE-2016-8674", "CVE-2025-15569", "CVE-2026-3308"):
            self.assertIn(f"REVIEW {identifier} (absent from NVD results", text)
        self.assertIn("REVIEW CVE-2026-92413", text)
        self.assertIn("https://www.cve.org/CVERecord?id=CVE-2026-92413", text)

    def test_incomplete_build_does_not_claim_a_source_change_or_verified_decision(self):
        self.patched_build()
        self.mentions = [{"cve": {"id": "CVE-2025-15569", "lastModified": "2026-06-17T08:38:02.857"}}]
        (self.linux / "mutool").write_bytes(b"other")
        status, text = self.report()
        self.assertEqual(status, 2, text)
        self.assertIn("mutool checksum mismatch", text)
        self.assertIn("INCOMPLETE: CVE-2025-15569", text)
        self.assertNotIn("source differs", text)
        self.assertNotIn("UNAFFECTED", text)

    def test_missing_and_conflicting_platform_records_prevent_credit(self):
        self.patched_build()
        self.manifest["platforms"]["windows-x86_64"] = {"os": "WINNT", "files": []}
        self.record["patch"]["sha256"] = "b" * 64
        status, text = self.report()
        self.assertEqual(status, 2, text)
        self.assertIn("INCOMPLETE", text)
        self.assertIn("linux-x86_64", text)
        self.assertIn("b" * 64, text)
        self.assertIn("windows-x86_64", text)
        self.assertIn("REVIEW CVE-2026-112036", text)
        self.assertNotIn("ADDRESSED", text)

    def test_patch_requires_matching_inputs_command_archive_and_engine(self):
        for label, change in (
            ("command", lambda: self.record.update(commands=[])),
            ("invalid commands", lambda: self.record.update(commands="skip " + self.record["patch"]["command"])),
            ("input", lambda: self.record["buildInputs"].pop("addon/native/backport.patch")),
            ("archive", lambda: self.record["source"].update(sha256="b" * 64)),
            ("patch", lambda: (self.native / "backport.patch").write_bytes(b"edited")),
            ("digests", lambda: self.digests.pop("patch")),
            ("engine", lambda: (self.linux / "mutool").write_bytes(b"other")),
        ):
            with self.subTest(label=label):
                self.patched_build()
                change()
                status, text = self.report()
                self.assertEqual(status, 2, text)
                self.assertIn("REVIEW CVE-2026-112036", text)
                self.assertNotIn("ADDRESSED", text)

    def test_incomplete_if_service_fails_or_product_coverage_is_unconfirmed(self):
        for replies in (
            [TimeoutError("timeout")],
            [response()],
            [response(advisory("CVE-2026-1111", criteria="cpe:2.3:a:other:other:*:*:*:*:*:*:*:*"))],
            [response(*self.product), io.BytesIO(b"unavailable")],
            [io.BytesIO(b'{"startIndex":0,"totalResults":1,"vulnerabilities":[]}')],
        ):
            with self.subTest(replies=replies):
                status, text = self.report(replies)
                self.assertEqual(status, 2, text)
                self.assertIn("INCOMPLETE: NVD", text)
                self.assertNotIn("No advisories need review", text)

    def test_match_on_second_page_is_reported(self):
        status, text = self.report([
            response(*self.product, total=2),
            response(advisory("CVE-2026-1234"), start=1, total=2),
            response(),
        ])
        self.assertEqual(status, 1, text)
        self.assertIn("REVIEW CVE-2026-1234", text)

    def test_bad_manifest_cannot_pass_as_a_clean_build(self):
        for key, value in (("source", "mupdf.tar.gz"), ("sourceSha256", None), ("platforms", {})):
            with self.subTest(key=key), patch.dict(self.manifest, {key: value}):
                status, text = self.report()
                self.assertEqual(status, 2, text)
                self.assertIn("INCOMPLETE", text)

    def test_missing_patch_file_still_shows_affected_advisory(self):
        self.patched_build()
        (self.native / "upstream.patch").unlink()
        status, text = self.report()
        self.assertEqual(status, 2, text)
        self.assertIn("upstream.patch", text)
        self.assertIn("REVIEW CVE-2026-112036", text)

    def test_undeclared_record_prevents_backport_credit(self):
        self.patched_build()
        windows = self.native / "windows-x86_64"
        windows.mkdir()
        (windows / "build-record.json").write_text('{"platform":"windows-x86_64"}')
        status, text = self.report()
        self.assertEqual(status, 2, text)
        self.assertIn("windows-x86_64", text)
        self.assertNotIn("ADDRESSED", text)
