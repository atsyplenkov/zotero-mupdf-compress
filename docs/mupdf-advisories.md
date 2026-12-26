# MuPDF advisory review, 2026-12-26

The decisions below apply to the [1.28.5 source archive](https://casper.mupdf.com/downloads/archive/mupdf-1.28.5-source.tar.gz),
SHA-256 `98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934`.
Only Linux x86-64 has a checked-in build record. The
[weekly report](../README.md#dependency-monitoring) checks all declared
platforms before giving credit for a review or a backport.

| Advisory | Decision and evidence |
| --- | --- |
| [CVE-2016-8674](https://nvd.nist.gov/vuln/detail/CVE-2016-8674) | **UNAFFECTED**. NVD describes releases before 1.10. Its `1.9a` upper bound needs human interpretation; this decision applies only to that range. |
| [CVE-2025-15569](https://www.cve.org/CVERecord?id=CVE-2025-15569) | **UNAFFECTED**. The record lists 1.26.0 and 1.26.1 as affected and 1.26.2 as unaffected. [The referenced fix is an ancestor of 1.28.5](https://github.com/ArtifexSoftware/mupdf/compare/ebb125334eb007d64e579204af3c264aadf2e244...1.28.5). |
| [CVE-2026-3308](https://www.cve.org/CVERecord?id=CVE-2026-3308) | **UNAFFECTED**. The affected range ends at 1.27.0 inclusive. [The referenced fix is an ancestor of 1.28.5](https://github.com/ArtifexSoftware/mupdf/compare/a26f0142e7d390d4a82c6e5ae0e312e07cc4ec85...1.28.5). |
| [CVE-2026-112036](https://nvd.nist.gov/vuln/detail/CVE-2026-112036) | **ADDRESSED** only for builds with the [verified backport from #34](../addon/SOURCE.md#cve-2026-112036-artifex-bug-709768). The upstream version string remains 1.28.5. |
| [CVE-2026-92413](https://www.cve.org/CVERecord?id=CVE-2026-92413) | **REVIEW**. The record identifies a development commit. Neither [that commit](https://github.com/ArtifexSoftware/mupdf/compare/b6d17493700c621c0e70036980a6ebd06d2202c9...1.28.5) nor [the referenced fix](https://github.com/ArtifexSoftware/mupdf/compare/3df1e30f9d7b77260e13bd0dbe1928ddeba8386e...1.28.5) is an ancestor of 1.28.5. Commit ancestry alone cannot establish release applicability. |

## Recommendation for 1.28.7

Proceed with a separate candidate rebuild. The [1.28.7 tag includes the
release-branch fix for bug 709768](https://github.com/ArtifexSoftware/mupdf/compare/4d1565c1d07bb4c26f2b8a9bd1350817ca35c9d2...1.28.7).
Use the unmodified [1.28.7 archive](https://casper.mupdf.com/downloads/archive/mupdf-1.28.7-source.tar.gz).
Its measured SHA-256, `4052527c5064dc15033f8c2d842665afd409be520c9f52945ef703e5dec9d3ea`,
matches the [Artifex release asset](https://github.com/ArtifexSoftware/mupdf-downloads/releases/tag/1.28.7).
No 1.28.7 binaries have been built or tested here.

Keep **CVE-2026-92413** open. The [development commit](https://github.com/ArtifexSoftware/mupdf/compare/b6d17493700c621c0e70036980a6ebd06d2202c9...1.28.7)
and [fix](https://github.com/ArtifexSoftware/mupdf/compare/3df1e30f9d7b77260e13bd0dbe1928ddeba8386e...1.28.7)
also diverge from 1.28.7. Obtain an Artifex statement on affected releases
or evidence of the corresponding change on the release branch before
recording a decision for either archive.

### Rebuild and verification

1. Update both native recipes, `prepare_mupdf.py`, the Windows recorder and
   distribution checks together. Verify the archive before extraction. Remove
   the #34 patch step, patch inputs and backport claims from the new package,
   records and fixtures. Retain the old evidence with the 1.28.5 artifacts.
   Reassess the advisories against the new digest, including the upstream
   resolution of CVE-2026-112036.
2. Rebuild `mutool` and `session-lock` for each target. Regenerate component
   identities, digests, build records and traces. Update the source instructions
   and notices, and distribute the verified archive with each candidate XPI.
   Test the executables extracted from the package.

| Target | Required checks |
| --- | --- |
| [Linux x86-64](../.github/workflows/linux-candidate.yml) | Rebuild the checked-in pair in the pinned Ubuntu 22.04 container. Inspect ELF architecture, loader, libraries and GLIBC symbols (maximum 2.35). Run engine and ownership tests on Ubuntu 22.04 and 24.04. |
| [Windows x64](../.github/workflows/windows-candidate.yml) | Build against the refreshed Linux manifest on Windows Server 2022 with VS 2022, Windows 10 SDK and static CRT. Verify PE architecture and imports, extraction, paths, locks and cleanup. Check the Zotero 10 and 11 Compress/Revert smoke results, including linked-file permissions, after artifact upload. |
| [macOS Intel](https://github.com/atsyplenkov/zotero-mupdf-compress/issues/44) | First build pending. Verify native x86-64 execution, macOS 10.15 deployment target, dependencies and packaged engine, lock and cleanup tests on an Intel runner. |
| [macOS Apple Silicon](https://github.com/atsyplenkov/zotero-mupdf-compress/issues/44) | First build pending. Verify arm64 execution without emulation, macOS 11 deployment target and the same dependency and runtime checks on Apple Silicon. |

Run `make test` and the live report separately. Stable publication still
requires [one complete XPI verified on all four targets](https://github.com/atsyplenkov/zotero-mupdf-compress/issues/45).
