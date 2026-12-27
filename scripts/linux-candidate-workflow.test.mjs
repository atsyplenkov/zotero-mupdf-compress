/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { doesNotMatch, match, ok } from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const workflow = readFileSync(new URL("../.github/workflows/check.yml", import.meta.url), "utf8");
const linux = readFileSync(new URL("../.github/workflows/linux-candidate.yml", import.meta.url), "utf8");

test("PRs and reusable verification gate one candidate on every native target", () => {
  match(workflow, /^  pull_request:/m);
  match(workflow, /^  workflow_call:/m);
  match(workflow, /^  contents: read$/m);
  doesNotMatch(workflow, /: write|secrets|continue-on-error|pull_request_target|publish-release/);
  match(workflow, /branches: \[main,/);
  match(workflow, /make test[\s\S]+commitlint/);
  match(workflow, /candidate\.py "\$RUNNER_TEMP\/inputs"[\s\S]+make build[\s\S]+check-distribution\.py --candidate .+ --source-revision "\$GITHUB_SHA"[\s\S]+name: universal-candidate/);
  match(workflow, /needs: \[check, build, package, linux-x86_64, windows-x86_64, macos-x86_64, macos-arm64\]\s+if: always\(\)/);
  match(workflow, /NEEDS: \$\{\{ toJSON\(needs\) \}\}[\s\S]+candidate.py --gate/);
  for (const id of ["linux-x86_64", "windows-x86_64", "macos-x86_64", "macos-arm64"]) {
    const family = id.split("-")[0];
    const job = workflow.split(`\n  ${id}:\n`)[1].split(/\n  \w/)[0];
    ok(job.includes(`uses: ./.github/workflows/${family}-candidate.yml`));
    match(job, /needs: package/);
    match(job, /artifact: \$\{\{ needs.package.outputs.artifact \}\}/);
    match(job, /sha256: \$\{\{ needs.package.outputs.sha256 \}\}/);
    const tests = readFileSync(new URL(`../.github/workflows/${family}-candidate.yml`, import.meta.url), "utf8");
    match(tests, /artifact-ids: \$\{\{ inputs.artifact \}\}/);
    match(tests, /extract-linux-candidate.py .*--sha256/);
    match(tests, /tested:.*\n/);
    doesNotMatch(tests, /: write|secrets|continue-on-error|pull_request_target|make build|npm run build|publish-release/);
  }
});

test("Linux executes the extracted programs and runtime adapter on both Ubuntu images", () => {
  match(workflow, /addon\/native\/build-engine.sh/);
  match(linux, /run-linux-candidate-tests.sh mupdf-linux-baseline:ci/);
  match(linux, /run-linux-candidate-tests.sh mupdf-linux-newer:ci/);
  const runner = readFileSync(new URL("./run-linux-candidate-tests.sh", import.meta.url), "utf8");
  match(runner, /MUPDF_NATIVE_DIR=\/candidate-native/);
  match(runner, /MUPDF_NATIVE_MANIFEST=/);
  match(runner, /src\/native-extraction.test.ts/);
  match(runner, /src\/engine\.test\.ts src\/session-lock\.test\.ts src\/session\.test\.ts/);
});
