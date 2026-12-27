# MuPDF Compress for Zotero

[![License: AGPL-3.0-or-later](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/atsyplenkov/zotero-mupdf-compress)](https://github.com/atsyplenkov/zotero-mupdf-compress/releases/latest)
[![Total downloads](https://img.shields.io/github/downloads/atsyplenkov/zotero-mupdf-compress/total)](https://github.com/atsyplenkov/zotero-mupdf-compress/releases)
[![Zotero 10 and 11](https://img.shields.io/badge/Zotero-10_and_11-CC2936?logo=zotero)](https://www.zotero.org/)

MuPDF Compress is a [Zotero](https://www.zotero.org/) extension for reducing the
size of PDF attachments directly from your library. It uses a bundled
[MuPDF](https://mupdf.com/) engine to process files locally, without uploading them
to an external service.

Select your items, right-click, and choose **Compress PDF → Compress**. Review the
results and, if needed, use **Revert** to recover the original PDFs during the
same Zotero session.

![MuPDF Compress context menu and settings](assets/interface.png)

## Features

- Compress individual PDFs or process multiple selected items in sequence.
- Work with both stored attachments and linked attachments.
- See the outcome and file-size reduction for each PDF.
- Replace an attachment only when the compressed output passes validation and is
  smaller.
- Keep a verified session backup so you can revert a successful compression before
  closing Zotero.

Compression uses fixed settings, including downsampling color and grayscale
images to 150 DPI and JPEG recompression at quality 85. **Image compression is
lossy:** inspect the results before discarding your originals. Savings depend on
the PDF; some files cannot be made smaller.

## Installation

> [!IMPORTANT]
> The universal development XPI includes **Linux x86-64, Windows x64, Intel
> Macs and Apple Silicon Macs**. Use a run with a successful `eligible` job.
> The artifact is uploaded before native tests start. Linux ARM64 and
> non-glibc systems are outside the supported targets.
>
> The manifest and update metadata allow **Zotero 10.x and 11.x**. See the
> `BUILD-RECORD.md` inside the XPI for measured requirements.

1. Download `universal-candidate` from a successful
   [check run](https://github.com/atsyplenkov/zotero-mupdf-compress/actions/workflows/check.yml)
   on a revision you trust, then extract `mu-pdf-compress_<version>.xpi`.
2. In Zotero, open **Tools → Plugins**.
3. Click the gear button, choose **Install Plugin From File…**, and select the
   downloaded `.xpi`.

If Firefox tries to install the file as a browser extension, right-click the
download link and choose **Save Link As…**.

After installation, Zotero can check for plugin updates. See the
[changelog](CHANGELOG.md) for release notes.

## Usage

### Compress PDFs

1. Close the PDFs you want to compress in Zotero’s reader.
2. Select PDF attachments or parent items in your library. Selecting a parent
   item includes its PDF attachments.
3. Right-click and choose **Compress PDF → Compress**.
4. Review the results window for each file’s outcome and size reduction.

![Batch compression results showing outcomes and file-size reductions](assets/batch_compression.png)

Compression keeps the same Zotero attachment item and file path. Stored
attachments are marked for upload through Zotero file sync. Linked attachments
are changed at their existing location.

Encrypted PDFs are not processed. Files open in Zotero’s reader must be closed
before compression or Revert.

Compression accepts PDFs up to 512 MiB and 2,000 pages. The extension checks
the input size before creating a session backup. Each engine command has
120 seconds to finish, and the engine stops before writing more than 512 MiB
of compressed output. If a limit is exceeded, the attachment stays unchanged
and the batch continues with the next file.

### Cancel a batch

Choose **Cancel** to stop the PDF engine and skip the remaining files. If file
replacement has already started, the extension finishes checking that file and
updating its sync and recovery information. Earlier changes stay in place. You
can start another batch once cancellation finishes.

Closing Zotero or disabling the extension also stops the engine. The extension
waits for the engine to exit before removing its working files and keeps the
session lock until active operations and backup cleanup finish.

### Revert a compression

Select the attachment or its parent item, then choose **Compress PDF → Revert**
from the context menu.

Revert restores the original PDF from its session backup. If the attachment’s
path or contents have changed since compression, Revert is blocked to avoid
overwriting those changes.

> [!WARNING]
> Session backups are temporary. They are removed when Zotero quits or the
> extension shuts down, and Revert is not available after a restart, including
> after a crash. Keep separate backups of important files.

### Temporary folder

Open **Zotero Settings → MuPDF Compress** to choose where session backups are
stored.

Leave **Temporary folder** blank to use Zotero’s temporary directory, or choose
an existing writable folder. Changes take effect the next time Zotero starts;
the current session keeps using its original folder.

## Development

Install [mise](https://mise.jdx.dev/) and GNU Make first. Tool versions are
pinned in [`mise.toml`](mise.toml) and [`package.json`](package.json).
`make setup` installs the pinned tools and npm dependencies.

```sh
make setup
make build
```

The installable extension is written to `mu-pdf-compress_<version>.xpi` in the
repository root. A plain checkout contains only the Linux development programs.

Run the same checks used by CI:

```sh
make test
```

This runs linting, type checking, tests, the build, and distribution checks.

### Dependency monitoring

The read-only [vulnerabilities workflow](.github/workflows/vulnerabilities.yml)
runs every Monday at 06:17 UTC and from **Actions → vulnerabilities → Run workflow**.
Its npm and MuPDF jobs run independently. To repeat either live check locally:

```sh
mise run vulnerabilities              # npm lockfile (OSV)
python3 scripts/mupdf_advisories.py   # bundled MuPDF (NVD)
```

The MuPDF job reads the archive URL and SHA-256 from
[`components.json`](addon/native/components.json) and checks each declared
platform in the checkout. It queries the [NVD CVE API](https://nvd.nist.gov/developers/vulnerabilities)
for [Artifex MuPDF](https://services.nvd.nist.gov/rest/json/cves/2.0?virtualMatchString=cpe:2.3:a:artifex:mupdf)
(`cpe:2.3:a:artifex:mupdf`) and compares the upstream version with published
exact versions and ranges. A second query includes mentions of MuPDF without
NVD configuration data. Indexing can lag publication.

- **REVIEW** (exit 1): follow the CVE links in the job summary. Check new
  matches, uncertain ranges, unclassified mentions and any previous decision
  the report could no longer verify. A mention alone can be unrelated to
  the bundled engine.
- **UNAFFECTED**: the reviewed upstream release falls outside the affected
  versions. The [review records](scripts/mupdf_advisories.py) pin the archive
  version and digest independently of the build recipe. Recheck the evidence
  before updating these pins or an NVD `lastModified` timestamp. A revised
  record, even a metadata-only edit, a missing entry or a conflicting range
  in either query sends the entry back to **REVIEW**. Pending decisions stay
  visible even if NVD stops returning them.
- **ADDRESSED**: only [CVE-2026-112036](https://nvd.nist.gov/vuln/detail/CVE-2026-112036)
  has a documented backport mapping. The archive, patch files, preparation
  command and inputs, platform records and `mutool` digests must agree. Update
  the mapping when reviewing a new backport. The report can verify local
  evidence even when the NVD query fails. Unpatched builds are valid inputs.
- **INCOMPLETE** (exit 2): check the metadata or retry the service. Missing
  product coverage, a partial response or conflicting evidence fails the job.
- **Exit 0**: no outstanding matches in the checked data.

See the [MuPDF decisions and 1.28.7 upgrade assessment](docs/mupdf-advisories.md)
for the evidence and rebuild plan. `make test` uses local fixtures for this
report. Neither live check gates releases.

### Verify a universal candidate

The read-only [check workflow](.github/workflows/check.yml) runs on pull
requests, pushes to `main` and `native-candidate/**`, and manual dispatch.
It can also be called by another workflow. Four native builds run at the
checked-out commit. The packaging job merges their records and files, runs
`make build` once on that combined tree, and checks the resulting XPI, source
archive and update entry. Each native job downloads the same artifact by ID
and checks the XPI SHA-256 before extraction.

Require `eligible` for the overall result. It checks the project, build,
package and four native results, including the platform and XPI hash each
test job reports. A missing, skipped, cancelled or failed job blocks it.
The reusable workflow returns the artifact ID and XPI SHA-256 only after
that check. No candidate job publishes a release.

To recheck downloaded bytes on Linux x86-64 with Python 3.10+, `readelf`
and `gh`, use a clean checkout of the run's commit. Set `RUN_ID` to its
Actions run ID from the `/actions/runs/<id>` URL:

```sh
candidate=$(mktemp -d)
gh run download "$RUN_ID" -n universal-candidate -D "$candidate"
(cd "$candidate" && sha256sum -c SHA256SUMS)
python3 scripts/check-distribution.py --candidate "$candidate" --source-revision "$(git rev-parse HEAD)"
```

Compare the XPI digest with the `eligible` log independently. The artifact
contains `REVISION`, `SHA256SUMS`, `update.json`, the original verified
MuPDF archive and the versioned XPI. It expires after seven days.

To retest those bytes, run `npm ci` on the matching host and use the
platform ID from `native/components.json`. For example, on Linux x86-64
set `SHA256` to the digest from `eligible` and run:

```sh
work=$(mktemp -d)
python3 scripts/extract-linux-candidate.py --sha256 "$SHA256" --platform linux-x86_64 \
  --manifest-output "$work/components.json" "$candidate"/*.xpi "$work/native"
export MUPDF_NATIVE_DIR="$work/native" MUPDF_NATIVE_MANIFEST="$work/components.json"
node --test src/engine.test.ts src/session-lock.test.ts src/session.test.ts src/native-extraction.test.ts src/files.test.ts
```

For the two Linux containers, use the Docker build commands in the
[Linux workflow](.github/workflows/linux-candidate.yml), then run
`scripts/run-linux-candidate-tests.sh IMAGE "$work/native" "$work/components.json"`
for each image. On macOS, use `macos-x86_64` or `macos-arm64` and the
clean `env -i` invocation in the macOS workflow. On Windows, use
`windows-x86_64` and set `MUPDF_WINDOWS_TEST_HOST` to `windows-test-host.exe`
from the same run's separate `windows-test-host` artifact.

For a fresh build of all four sets,
run **Actions → check → Run workflow** on the revision to verify. Compiler
versions and build timestamps can change between runs.

### Linux native tests

The Linux job builds MuPDF and the session-lock
helper in a digest-pinned Ubuntu 22.04 container on an `ubuntu-24.04` runner.
It checks both executables' ELF architecture, loader, runtime libraries, and
GLIBC symbol requirements against the 2.35 target. The
[Linux tests](.github/workflows/linux-candidate.yml) run the extracted engine
and helper in Ubuntu 22.04 and Ubuntu 24.04 containers.

`linux-x86_64-tests` contains both container logs. These
checks cover native execution and host-API adapters, not Zotero UI integration
or every Linux distribution. Container package versions and compiler commands
are recorded; the build is not claimed to be bit-for-bit reproducible.

The [earlier, unpatched candidate test run](https://github.com/atsyplenkov/zotero-mupdf-compress/actions/runs/42474409571)
measured `GLIBC_2.35` for `mutool` and `GLIBC_2.34` for `session-lock`.
Its 13 native/session tests passed in each of Ubuntu 22.04.5 (glibc 2.35)
and Ubuntu 24.04.5 (glibc 2.39). These are the tested container environments,
separate from the glibc 2.35 compatibility target.

Current candidates apply the [Artifex fix for CVE-2026-112036](https://github.com/ArtifexSoftware/mupdf/commit/3984925b660afb8a781ddf504021e91be1bc671e)
to the pinned MuPDF 1.28.5 archive. The version string stays the same.
See [SOURCE.md](addon/SOURCE.md) for both patch checksums, the reason for
adapting the context, and instructions to reproduce the patched source.

### Windows native tests

The Windows build targets `windows-2022` with Visual
Studio 2022 x64, the Windows 10 SDK, and the static MSVC runtime. It builds from
the same verified, patched MuPDF source as the Linux candidate. It checks the
x64 PE headers and direct system-library imports. The
[Windows tests](.github/workflows/windows-candidate.yml) run engine, lock,
cleanup, path, and extraction checks on the components extracted from the XPI.
See `windows-x86_64-tests` for the log. The build record gives the
runner image and toolchain versions and the measured imports for that run.

Windows session storage requires local drive paths with protected, owner-only
ACLs; UNC/device paths and reparse points are refused. An empty `<UUID>.lock`
file remains beside each session directory after cleanup, so one small
filesystem entry accumulates per session. These files contain no PDF data.
They retain the lock identity while a session directory is removed; their
presence is never used as proof that a session is abandoned.

Windows 10 remains a compatibility target, not a tested operating system. The
Node tests replace Gecko's js-ctypes binding with a separately compiled test
host; they do not test the real Gecko binding. That host is not included in the
XPI, and lock tests use the production helper extracted from the candidate.

The Windows job also launches Zotero 11.0 and 10.0.11
headlessly with that XPI and a separate test driver in fresh profiles. It runs the
Compress and Revert queues on a synthetic stored PDF and checks the restored
SHA-256. For linked PDFs with inherited, protected and mixed permissions, the
driver uses the separate test host to compare the owner, group and access
rules before compression, after Compress and after Revert. Zotero performs
both operations through the extension's Gecko binding.
Inspect `windows-zotero-diagnostics` for startup snapshots, queue
messages and debug logs, including on failure. Check the smoke step itself:
the candidate artifact can exist even if integration fails. The runner uses
Windows Server 2022, not Windows 11.

### macOS native tests

The read-only [macOS workflow](.github/workflows/macos-candidate.yml) requires
two native jobs. Each runs the extracted engine
and session helper with a clean environment and system-only `PATH`.

| Test log artifact | Deployment target | Configured Actions runner |
| --- | --- | --- |
| `macos-x86_64-tests` | macOS 10.15 | `macos-15-intel` |
| `macos-arm64-tests` | macOS 11.0 | `macos-15` |

Both use Xcode 16.4. The build rejects translation, a different Mach-O
architecture or minimum version, and dependencies outside the approved system
libraries. Zotero selects the component set using its running Gecko ABI.
The helper requires private, owner-only session directories and refuses
symlinks and extended ACL entries. The macOS `/var` and `/tmp` temporary
folder prefixes use their physical locations under `/private`.

The [candidate run for `c6f459b`](https://github.com/atsyplenkov/zotero-mupdf-compress/actions/runs/51992205148)
tested both architectures on **macOS 15.8.3** (24H241) with Apple Clang 17.0.0
and SDK 15.5. Each job passed 89 tests and skipped nine. Both executables on
each architecture imported only `/usr/lib/libSystem.B.dylib` and reported the
minimum OS in the table. See `native/<platform>/build-record.json` inside
each XPI and `<platform>-tests.txt` alongside it. These tests did not cover
older macOS versions or installation in Zotero. The build uses ad hoc
signatures without a paid identity or notarization.

On 2026-12-26 the [hosted runner table](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
listed both `macos-15-intel` and `macos-26-intel`. An [earlier announcement](https://github.com/actions/runner-images/issues/13045)
gave August 2027 for the end of Intel support. Recheck availability and Xcode
versions before changing images. Loss of either native job blocks verification
until the maintainer approves a replacement.

### Stable releases

Stable publication still refuses the incomplete checkout package before any
release writes. Connecting the verified candidate to the publisher is tracked
in [#46](https://github.com/atsyplenkov/zotero-mupdf-compress/issues/46).

The release workflow accepts only canonical stable tags such as `v0.1.6`, with
no leading zeroes, prerelease suffix, or build metadata. The tag must match the
version in `package.json` and point to the checked-out commit. Annotated tags
are checked by their target commit.

That commit must already be in `main`'s history. The workflow fetches complete
Git history and checks ancestry against `origin/main`; missing main history or
a shallow checkout is rejected. Tags on unmerged branches are not eligible.
An older commit in main can still be released, provided no newer version has
already been published or offered in the update feed.

Pushing an eligible version tag starts the workflow. Creating a local tag
without pushing it does not start GitHub Actions. For a manual retry, select
the existing version tag, or a branch whose selected commit has that matching
tag. Manual dispatch does not create a version tag or bypass the version,
checked-out commit, or main-history checks.

Eligibility is checked before publication writes, including on retries.
Publication remains serialized. Once a version is public, its assets are not
replaced: a retry validates and reuses those assets to repair the update feed.
A successful eligibility check does not prove platform compatibility or bypass
the incomplete-platform publication guard.

## License

Licensed under [AGPL-3.0-or-later](LICENSE), without warranty. The bundled MuPDF
engine and its dependencies are covered by their respective
[licenses and notices](addon/THIRD-PARTY.md). See
[SOURCE.md](addon/SOURCE.md) for source code and build instructions.
