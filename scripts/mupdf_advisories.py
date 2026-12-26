# SPDX-License-Identifier: AGPL-3.0-or-later
"""Report published NVD advisories for the checked-in MuPDF build."""
import hashlib
import json
import operator
import re
import sys
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

from prepare_mupdf import ARCHIVE, PATCH

PRODUCT = "cpe:2.3:a:artifex:mupdf"
API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
BACKPORT = "CVE-2026-112036"
MUPDF_1_28_5 = ("1.28.5", "98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934")
DATA_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError)
RANGE_COMPARISONS = {
    "versionStartIncluding": operator.ge,
    "versionStartExcluding": operator.gt,
    "versionEndIncluding": operator.le,
    "versionEndExcluding": operator.lt,
}


@dataclass(frozen=True)
class Review:
    source: tuple[str, str]
    rationale: str
    evidence: str
    last_modified: str | None = None
    end_including: str | None = None

    def still_matches(self, cve, criteria):
        if cve.get("lastModified") != self.last_modified:
            return False
        if self.end_including is None:
            return not cve.get("configurations")
        if len(criteria) != 1:
            return False
        item, negated = criteria[0]
        bounds = {key: item[key] for key in RANGE_COMPARISONS if key in item}
        return (not negated and item["criteria"] == PRODUCT + ":*:*:*:*:*:*:*:*"
                and bounds == {"versionEndIncluding": self.end_including})


REVIEWS = {
    "CVE-2016-8674": Review(
        MUPDF_1_28_5,
        "affects releases before 1.10; NVD upper bound 1.9a",
        "https://nvd.nist.gov/vuln/detail/CVE-2016-8674",
        last_modified="2026-06-17T00:54:47.240",
        end_including="1.9a",
    ),
    "CVE-2025-15569": Review(
        MUPDF_1_28_5,
        "CVE lists 1.26.2 as unaffected; 1.28.5 includes the fix",
        "https://github.com/ArtifexSoftware/mupdf/compare/ebb125334eb007d64e579204af3c264aadf2e244...1.28.5",
        last_modified="2026-06-17T08:38:02.857",
    ),
    "CVE-2026-3308": Review(
        MUPDF_1_28_5,
        "affects versions through 1.27.0; 1.28.5 includes the fix",
        "https://github.com/ArtifexSoftware/mupdf/compare/a26f0142e7d390d4a82c6e5ae0e312e07cc4ec85...1.28.5",
        last_modified="2026-07-25T10:10:00.167",
    ),
    "CVE-2026-92413": Review(
        MUPDF_1_28_5,
        "development commit; need upstream evidence for the release branch",
        "https://www.cve.org/CVERecord?id=CVE-2026-92413",
    ),
}


def query(parameter):
    start = 0
    total = None
    while total is None or start < total:
        url = f"{API}?{parameter}&noRejected&startIndex={start}"
        with urllib.request.urlopen(url, timeout=30) as response:
            page = json.load(response)
        if total is None:
            total = page["totalResults"]
        entries = page["vulnerabilities"]
        if (page["startIndex"] != start or page["totalResults"] != total or
                not isinstance(entries, list) or (not entries and start < total) or start + len(entries) > total):
            raise ValueError(f"incomplete response for {parameter}")
        for entry in entries:
            cve = entry["cve"]
            if not re.fullmatch(r"CVE-\d{4}-\d{4,}", cve["id"]):
                raise ValueError("invalid CVE identifier")
            yield cve
        start += len(entries)


def numeric(version):
    if not re.fullmatch(r"\d+(\.\d+){0,2}", version):
        return None
    parts = tuple(map(int, version.split(".")))
    return parts + (0,) * (3 - len(parts))


def matches(version, criterion) -> bool | None:
    """Return None when the version constraint needs human interpretation."""
    exact = criterion["criteria"].split(":")[5]
    current = numeric(version)
    if exact != "*" and numeric(exact) != current:
        if not exact or "*" in exact or "?" in exact:
            return None
        return False
    for key, compare in RANGE_COMPARISONS.items():
        if key in criterion:
            bound = numeric(criterion[key])
            if bound is None:
                return None
            if not compare(current, bound):
                return False
    return True


def product_criteria(cve):
    for config in cve["configurations"]:
        for node in config["nodes"]:
            for item in node["cpeMatch"]:
                if item["vulnerable"] is True and item["criteria"].startswith(PRODUCT + ":"):
                    yield item, config.get("negate") or node.get("negate")


def nvd_records():
    covered = False
    for cve in query(f"virtualMatchString={PRODUCT}"):
        criteria = list(product_criteria(cve))
        if any(not negated for _, negated in criteria):
            covered = True
        yield cve, criteria
    if not covered:
        raise ValueError(f"no evidence of coverage for {PRODUCT}")
    for cve in query("keywordSearch=MuPDF"):
        yield cve, list(product_criteria(cve)) if cve.get("configurations") else []


def advisories(version, findings):
    reviewed = set()
    for cve, criteria in nvd_records():
        identifier = cve["id"]
        review = REVIEWS.get(identifier)
        if review and review.last_modified:
            if review.still_matches(cve, criteria):
                reviewed.add(identifier)
                continue
            findings.setdefault(identifier, "NVD record changed since review")
        if not cve.get("configurations"):
            findings.setdefault(identifier, "MuPDF mention; no NVD configuration")
        for item, negated in criteria:
            result = None if negated else matches(version, item)
            if result is None:
                findings.setdefault(identifier, "uncertain range")
            elif result:
                findings[identifier] = "upstream version match"
    return reviewed


def describe(patch):
    if patch is None:
        return "none"
    return f"{patch.get('revision')} SHA-256: {patch.get('sha256')}"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def engine_digest(files, name):
    (value,) = [item["sha256"] for item in files if item["name"] == name]
    return value


def build_issues(root, manifest, version):
    native = root / "addon/native"
    source = {"url": manifest["source"], "sha256": manifest["sourceSha256"]}
    patch = manifest.get("patch")
    if manifest["schemaVersion"] != 1 or not manifest["platforms"]:
        yield "unsupported components.json or no declared platforms"
    for path in native.glob("*/build-record.json"):
        if path.parent.name not in manifest["platforms"]:
            yield f"{path.parent.name}: undeclared build record"
    if not re.fullmatch(r"[a-f0-9]{64}", source["sha256"]):
        yield "invalid archive SHA-256"
    digests = json.loads((native / "digests.json").read_text())
    if any(digests.get(key) != manifest.get(key) for key in ("source", "sourceSha256", "patch")):
        yield f"digests.json: inconsistent source or patch: {describe(digests.get('patch'))}"
    inputs = {}
    if patch is not None:
        if (version != "1.28.5" or source["sha256"] != ARCHIVE or patch != PATCH or
                patch["revision"] != "3984925b660afb8a781ddf504021e91be1bc671e"):
            yield "unrecognized source or backport"
        inputs = {
            "addon/native/upstream.patch": PATCH["upstreamSha256"],
            "addon/native/backport.patch": PATCH["sha256"],
            "scripts/prepare_mupdf.py": digest(root / "scripts/prepare_mupdf.py"),
        }
        for path, expected in inputs.items():
            if digest(root / path) != expected:
                yield f"{path}: checksum mismatch"
    for platform, declaration in manifest["platforms"].items():
        try:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", platform):
                raise ValueError("invalid platform name")
            record = json.loads((native / platform / "build-record.json").read_text())
            print(f"- {platform} backport: {describe(record.get('patch'))}")
            if record["schemaVersion"] != 1 or record["platform"] != platform:
                yield f"{platform}: invalid build record"
            if record["source"] != source:
                yield f"{platform}: source mismatch: {record['source']}"
            if record.get("patch") != patch:
                yield f"{platform}: patch mismatch"
            if patch is not None:
                if not isinstance(record["commands"], list) or PATCH["command"] not in record["commands"]:
                    yield f"{platform}: missing source preparation command"
                for path, expected in inputs.items():
                    if record["buildInputs"].get(path) != expected:
                        yield f"{platform}: build input mismatch: {path}"
            name = "mutool.exe" if declaration["os"] == "WINNT" else "mutool"
            actual = digest(native / platform / name)
            if not (actual == engine_digest(declaration["files"], name) == engine_digest(record["files"], name)):
                yield f"{platform}: {name} checksum mismatch"
            if platform == "linux-x86_64" and actual != digests["mutool"]:
                yield "digests.json: mutool checksum mismatch"
        except DATA_ERRORS as error:
            yield f"{platform}: {error}"


def main(root: Path) -> int:
    native = root / "addon/native"
    try:
        manifest = json.loads((native / "components.json").read_text())
        source = manifest["source"]
        match = re.fullmatch(
            r"https://casper\.mupdf\.com/downloads/archive/mupdf-(\d+\.\d+\.\d+)-source\.tar\.gz", source
        )
        if not match:
            raise ValueError(f"unsupported source: {source}")
        version = match[1]
    except DATA_ERRORS as error:
        print(f"INCOMPLETE: components.json: {error}")
        return 2
    print(f"### MuPDF {version}: {source}")
    print(f"- NVD: {PRODUCT}")
    patch = manifest.get("patch")
    problems = []
    try:
        print(f"- Archive SHA-256: {manifest['sourceSha256']}")
        print(f"- Backport: {describe(patch)}")
        problems.extend(build_issues(root, manifest, version))
    except DATA_ERRORS as error:
        problems.append(f"native metadata: {error}")
    addressed = patch is not None and not problems
    source_identity = (version, manifest.get("sourceSha256"))
    findings = {key: review.rationale for key, review in REVIEWS.items() if not review.last_modified}
    try:
        reviewed = advisories(version, findings)
    except (*DATA_ERRORS, HTTPException) as error:
        problems.append(f"NVD: {error}")
        reviewed = set()
    if addressed:
        reason = findings.pop(BACKPORT, "build record")
        print(f"- ADDRESSED {BACKPORT} ({reason}; documented backport) https://nvd.nist.gov/vuln/detail/{BACKPORT}")
    for identifier, review in REVIEWS.items():
        if identifier in findings:
            continue
        if problems:
            print(f"- INCOMPLETE: {identifier} (review could not be verified) {review.evidence}")
        elif review.source != source_identity:
            release, sha256 = review.source
            findings[identifier] = f"source differs from reviewed source {release} SHA-256: {sha256}"
        elif identifier not in reviewed:
            findings[identifier] = "absent from NVD results"
        else:
            print(f"- UNAFFECTED {identifier} ({review.rationale}) {review.evidence}")
    for identifier, reason in findings.items():
        nvd = f"https://nvd.nist.gov/vuln/detail/{identifier}"
        review = REVIEWS.get(identifier)
        evidence = f" {review.evidence}" if review and review.evidence != nvd else ""
        print(f"- REVIEW {identifier} ({reason}) {nvd}{evidence}")
    if problems:
        for problem in problems:
            print(f"- INCOMPLETE: {problem}")
        return 2
    if findings:
        return 1
    print("No advisories need review")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(__file__).resolve().parents[1]))
