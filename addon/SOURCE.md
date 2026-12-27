# Corresponding source

MuPDF Compress is licensed AGPL-3.0-or-later. This XPI carries the source and
build information needed to study and rebuild what it contains.

## Extension source

The runtime extension files are at the root of this XPI: `bootstrap.js`,
`prefs.js`, `manifest.json`, and `content/`. The TypeScript and build inputs
are under `source/`:

- `source/src/` is the TypeScript source compiled into `content/scripts/`.
- `source/typings/global.d.ts` declares the sandbox globals used by the source.
- `source/package.json` and `source/package-lock.json` pin the build tooling.
- `source/tsconfig.json` and `source/zotero-plugin.config.ts` are the build
  configuration. `source/Makefile`, `source/mise.toml`, and `source/mise.lock`
  record the project commands and tool pins.
- `source/LICENSE` is the project license text.

Recorded toolchain: Node 26.12.1, npm 11.20.0, TypeScript 5.9.3, and
`zotero-plugin-scaffold` 0.8.2. Rebuild from the repository tag matching the
manifest version:

```sh
npm ci
npm run build
```

The build combines the runtime files in `addon/` with the TypeScript in `src/`.
The `source/` tree in this XPI is the matching TypeScript and build input, not
a standalone build tree.

The project repository is
<https://github.com/atsyplenkov/zotero-mupdf-compress>. Development candidates
record their build revision in `native/<platform>/build-record.json`; they
are not stable releases and need not have a version tag.

## MuPDF source

All bundled `mutool` programs start from the original MuPDF 1.28.5 archive:

- Archive: `https://casper.mupdf.com/downloads/archive/mupdf-1.28.5-source.tar.gz`
- SHA-256: `98a5c10cda20c3992cdf76ff6b2a1149c32bd79cc796d3f703230b1185b7e934`

A distributor of this XPI must make that verified archive available from the
same place as the XPI, for as long as the XPI is distributed. The candidate
Actions artifact includes that archive beside the XPI. For a GitHub release,
attach the archive to the release that carries the XPI. If an
equivalent mirror is used instead, its directions must stay next to the XPI and
the mirror must support equivalent copying.

### CVE-2026-112036 (Artifex bug 709768)

Keep the archive together with the following files from this XPI:

- `native/upstream.patch` is the [original Artifex patch](https://github.com/ArtifexSoftware/mupdf/commit/3984925b660afb8a781ddf504021e91be1bc671e.patch),
  SHA-256 `7afb3b043424f7e7c09d6c5e97706bd62cdcf7fae433392be28c8fcd4bf3ad7f`.
- `native/backport.patch` is the applied patch,
  SHA-256 `67e0dca8ef8e3b51246b2a9454428e6bec3746626558aa6a2f86ff6a197cde1f`.

The original hunk expects `list_len` and `list_cap` at line 4196. Version
1.28.5 uses `len` and `max` at line 4180. With [maintainer approval](https://github.com/atsyplenkov/zotero-mupdf-compress/issues/34#issuecomment-8070695951)
only the hunk location and surrounding context changed. The backport
inserts `c->list = NULL;` after freeing the list in `free_char_list`.

From the recorded repository revision, or with `source/scripts/prepare_mupdf.py`
copied to `scripts/` and both patches copied to `addon/native/`, run with
Python 3 and `tar` on PATH in a fresh directory:

```sh
mkdir work
python3 scripts/prepare_mupdf.py mupdf-1.28.5-source.tar.gz work
```

The tool checks all three input hashes before extraction, refuses an existing
source tree, checks the exact six context lines without offsets or fuzz, and
verifies `work/mupdf-1.28.5-source/source/pdf/pdf-xref.c` against SHA-256
`1fd032f10b1b4e210895e9534a1be830149445580858e919fbe046d86bf585f7`.
All recipes run this step themselves. Use fresh build directories for each run.

### PDF output limit

The same preparation script includes a local change to `source/fitz/output.c`.
It checks the file offset and pending byte count before each file write when
`MUPDF_COMPRESS_MAX_BYTES` is set. The extension sets this to `536870912` for
`mutool clean`. A write past that limit raises a MuPDF limit error before
writing any part of the block. The script verifies the resulting `output.c`
against SHA-256 `73ee92bfec6ab3e50fcad24dace1f68efb6e411d0685e60329ebceacd5d3b210`.

### Native builds

`source/.github/workflows/check.yml` defines the four native builds at one
revision. In a clean checkout, download that run's `native-*` artifacts to
separate directories under `inputs/`, retaining their artifact names. Run
`python3 scripts/candidate.py inputs` before `make build` to assemble the
universal XPI. Run `python3 scripts/check-distribution.py --source-revision
"$(git rev-parse HEAD)"` on Linux with `readelf` to verify the result.
For the original delivered bytes, download `universal-candidate` and pass
its extracted directory with `--candidate` to the same check.

`native/build-engine.sh` verifies the SHA-256 before extracting, applies the
flags recorded in `BUILD-RECORD.md`, and regenerates the Linux executables,
`native/components.json`, `native/digests.json`, and the build records inside
the controlled Ubuntu 22.04 build container. The packaged
`source/.github/workflows/check.yml` shows the Docker build and run
commands; `native/linux.Dockerfile` defines the build environment.
`source/scripts/inspect-linux-native.py` checks measured ELF requirements.
The extraction and runtime test scripts are also under `source/scripts/`.

The compatibility target is glibc 2.35. Measured symbol and runtime-library
requirements are recorded separately for each executable. Native test logs
identify the environments used; they do not establish Zotero integration or
support for every Linux distribution.

A Windows x64 development candidate additionally contains
`native/windows-x86_64/mutool.exe` and `native/windows-x86_64/session-lock.exe`.
`native/build-windows.ps1` builds the same verified source archive on the
Windows 2022 Actions image with Visual Studio 2022, x64, and the static MSVC
runtime. `source/scripts/configure-windows-native.py` changes the extracted
MSBuild project runtime settings for all dependencies; it does not patch the
MuPDF C/C++ source. `source/scripts/inspect-windows-native.py` checks PE
architecture and direct imports, and `source/scripts/record-windows-native.py`
records build inputs, commands, tool versions, revision, and measurements.
`source/.github/workflows/windows-candidate.yml` shows the Windows
native/adapter checks. Those adapter tests use a separate test-only helper and
not Gecko's js-ctypes binding; the packaged helper is used for the native lock
tests. The Windows target is Windows 10, not a claim that a Windows 10 machine
or Zotero has been tested.

For macOS, use the matching native runner and Xcode selection recorded in
`source/.github/workflows/check.yml`. From a clean checkout of the
recorded revision with the runner's `ImageVersion`, `GITHUB_SHA` and
`NATIVE_RUNNER` set as in that workflow, run:

```sh
python3 scripts/build_macos.py "$PLATFORM" "$RUNNER_TEMP/mupdf-build"
```

`PLATFORM` is `macos-x86_64` (deployment target 10.15) or `macos-arm64`
(11.0). The script prepares the same archive and patches, builds with Apple
Clang, applies ad hoc signatures and records the final digests. The exact
commands, runner, SDK, compiler and Mach-O measurements are under
`native/<platform>/`. `source/scripts/macos_native.py` checks the CPU,
deployment target, system loader and direct library imports. See each
candidate's test log for the macOS version actually exercised. The macOS
and Linux native checks use host adapters without running Zotero. Only the
Windows job also exercises Compress and Revert inside Zotero.

## Session-lock helper

`native/session-lock.c` in this XPI is the complete source of the
`native/linux-x86_64/session-lock` helper. It has no PDF functionality and is
licensed AGPL-3.0-or-later. The same build recipe compiles it.
`native/session-lock-windows.c` is the corresponding Windows helper source,
compiled by `native/build-windows.ps1` when a Windows candidate is built.
`native/session-lock-macos.c` is the helper source for both Mac architectures.
It holds exclusive locks on the session directory and `session.lock` until
its input closes or the process terminates.

## Licenses and notices

- `LICENSE`: project license text.
- `notices/MuPDF-COPYING`: MuPDF license.
- `THIRD-PARTY.md`: index of third-party, CMap, font, and hyphenation notices.
- `notices/`: the complete notice files.
