/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { doesNotMatch, match, ok } from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

test("read-only macOS PR verification requires both native runners and tests each extracted XPI", () => {
  const workflow = readFileSync(new URL("../.github/workflows/macos-candidate.yml", import.meta.url), "utf8");
  match(workflow, /^  pull_request:/m);
  match(workflow, /^  contents: read$/m);
  doesNotMatch(workflow, /write|secrets\.|continue-on-error|pull_request_target|publish-release/);
  match(workflow, /platform: macos-x86_64\s+runner: macos-15-intel\n/);
  match(workflow, /platform: macos-arm64\s+runner: macos-15\n/);
  match(workflow, /runs-on: \$\{\{ matrix\.runner \}\}/);
  match(workflow, /PLATFORM: \$\{\{ matrix\.platform \}\}/);
  match(workflow, /--macos-platform "\$PLATFORM" --source-revision "\$GITHUB_SHA"/);
  match(workflow, /--platform "\$PLATFORM" --manifest-output/);
  match(workflow, /name: \$\{\{ matrix\.platform \}\}-candidate/);
  let previous = -1;
  for (const step of ["build_macos.py", "make build", "check-distribution.py", "extract-linux-candidate.py",
    "MUPDF_NATIVE_DIR=", "MUPDF_NATIVE_MANIFEST=", "--test ", "actions/upload-artifact"]) {
    const position = workflow.indexOf(step);
    ok(position > previous, step);
    previous = position;
  }
  for (const suite of ["engine", "session-lock", "session", "native-extraction", "files"]) {
    ok(workflow.includes(`src/${suite}.test.ts`), suite);
  }
});
