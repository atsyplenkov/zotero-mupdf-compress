# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class EligibilityTests(unittest.TestCase):
    def setUp(self):
        digest = "f" * 64
        self.needs = {
            "check": {"result": "success"},
            "build": {"result": "success"},
            "package": {"result": "success", "outputs": {"artifact": "123", "sha256": digest}},
        }
        for target in ("linux-x86_64", "windows-x86_64", "macos-x86_64", "macos-arm64"):
            self.needs[target] = {"result": "success", "outputs": {"tested": f"{target}:{digest}"}}

    def gate(self, needs):
        return subprocess.run(
            [sys.executable, Path(__file__).with_name("candidate.py"), "--gate"],
            env={**os.environ, "NEEDS": json.dumps(needs)}, text=True, capture_output=True,
        )

    def test_requires_positive_results_from_every_job(self):
        result = self.gate(self.needs)
        self.assertEqual(result.returncode, 0, result.stderr)
        for job, data in self.needs.items():
            others = self.needs.copy()
            del others[job]
            with self.subTest(job=job, state="missing"):
                self.assertNotEqual(self.gate(others).returncode, 0)
            for state in ("failure", "cancelled", "skipped"):
                with self.subTest(job=job, state=state):
                    self.assertNotEqual(self.gate({**others, job: {**data, "result": state}}).returncode, 0)

    def test_success_without_evidence_for_this_platform_and_candidate_is_insufficient(self):
        for outputs in ({}, {"tested": "macos-arm64:" + "0" * 64}, self.needs["macos-x86_64"]["outputs"]):
            with self.subTest(outputs=outputs):
                self.needs["macos-arm64"]["outputs"] = outputs
                self.assertNotEqual(self.gate(self.needs).returncode, 0)
