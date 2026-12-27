/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { doesNotMatch, match, ok } from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

test("read-only macOS PR verification requires both native runners and tests each extracted XPI", () => {
  const workflow = readFileSync(new URL("../.github/workflows/macos-candidate.yml", import.meta.url), "utf8");
  const build = readFileSync(new URL("../.github/workflows/check.yml", import.meta.url), "utf8");
  match(workflow, /^  workflow_call:/m);
  match(workflow, /^  contents: read$/m);
  doesNotMatch(workflow, /write|secrets\.|continue-on-error|pull_request_target|publish-release/);
  match(build, /platform: macos-x86_64\s+runner: macos-15-intel\n/);
  match(build, /platform: macos-arm64\s+runner: macos-15\n/);
  match(build, /build_macos.py/);
  match(workflow, /runs-on: .*macos-15-intel.*macos-15/);
  match(workflow, /PLATFORM: \$\{\{ inputs\.platform \}\}/);
  match(workflow, /--platform "\$PLATFORM" --manifest-output/);
  let previous = -1;
  for (const step of ["actions/download-artifact", "extract-linux-candidate.py", "codesign --verify",
    "MUPDF_NATIVE_DIR=", "MUPDF_NATIVE_MANIFEST=", "--test ", "actions/upload-artifact"]) {
    const position = workflow.indexOf(step);
    ok(position > previous, step);
    previous = position;
  }
  for (const suite of ["engine", "session-lock", "session", "native-extraction", "files"]) {
    ok(workflow.includes(`src/${suite}.test.ts`), suite);
  }
});
