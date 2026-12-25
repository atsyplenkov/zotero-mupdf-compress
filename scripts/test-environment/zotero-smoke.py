# SPDX-License-Identifier: AGPL-3.0-or-later
"""Launch the candidate and a separate test driver in a new disposable profile."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

app, candidate, root = (Path(arg).resolve() for arg in sys.argv[1:])
repo = Path(__file__).resolve().parents[2]
root.mkdir(mode=0o700)
logs = root / "logs"
logs.mkdir()
profile = root / "profile"
extensions = profile / "extensions"
extensions.mkdir(parents=True)
data = root / "data"
data.mkdir()
prefs = {
    "extensions.mupdf-compress.testMode": True,
    "extensions.zotero.useDataDir": True,
    "extensions.zotero.dataDir": str(data),
    "extensions.zotero.debug.store": True,
    "extensions.zotero.sync.autoSync": False,
    "extensions.zotero.firstRun2": False,
    "extensions.zotero.firstRunGuidance": False,
    "extensions.zotero.automaticScraperUpdates": False,
    "extensions.autoDisableScopes": 0,
    "extensions.update.enabled": False,
    "app.update.auto": False,
}
(profile / "user.js").write_text("".join(
    f"user_pref({json.dumps(key)}, {json.dumps(value)});\n" for key, value in prefs.items()
), encoding="utf-8")

with ZipFile(candidate) as xpi:
    manifest = json.loads(xpi.read("manifest.json"))
host = manifest["applications"]["zotero"]
shutil.copyfile(candidate, extensions / (host["id"] + ".xpi"))
driver = "smoke@example.invalid"
with ZipFile(extensions / (driver + ".xpi"), "w") as xpi:
    xpi.writestr("manifest.json", json.dumps({
        "manifest_version": 2, "name": "Smoke driver", "version": "1.0",
        "applications": {"zotero": {**host, "id": driver,
                                    "update_url": "https://example.invalid/update.json"}},
    }))
    xpi.write(Path(__file__).with_suffix(".js"), "bootstrap.js")

# Removable PDF comments before startxref leave the existing object offsets valid.
pdf = (repo / "src/test-fixtures/unicode-metadata.pdf").read_bytes()
(profile / "résumé test.pdf").write_bytes(pdf.replace(b"startxref", b"% padding\n" * 4096 + b"startxref"))
if sys.platform == "win32":
    for kind, args in [("inherited", []), ("protected", ["/inheritance:d"]),
                       ("mixed", ["/grant", "*S-1-5-11:R"])]:
        attachment = profile / f"{kind}.pdf"
        shutil.copyfile(profile / "résumé test.pdf", attachment)
        if args:
            subprocess.run(["icacls.exe", attachment, *args], check=True)
with (logs / "zotero.log").open("wb") as output:
    subprocess.run([app, "-no-remote", "-profile", profile, "-ZoteroDebugText"],
                   stdout=output, stderr=subprocess.STDOUT, timeout=180, check=True)
report = (logs / "report.json").read_text(encoding="utf-8")
result = json.loads(report)
if not result.get("passed"):
    sys.exit(f"Zotero smoke test failed: {result.get('error')}. See windows-zotero-diagnostics.")
print(f"Zotero {result['version']}: Compress and Revert passed")
