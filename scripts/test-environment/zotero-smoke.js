/* SPDX-License-Identifier: AGPL-3.0-or-later */

function startup() {
  // Return immediately so Zotero can start both extensions in either order.
  void runSmoke();
}

async function runSmoke() {
  const profile = PathUtils.profileDir;
  const logs = PathUtils.join(PathUtils.parent(profile), "logs");
  const report = { version: Zotero.version, stages: [] };
  async function record(stage) {
    report.stages.push({ stage, snapshot: Zotero.MuPDFCompress?.operation?.snapshot(),
      rows: Zotero.ProgressQueues?.get("mupdf-compress")?.getRows().map(row => ({ ...row })) });
    await IOUtils.writeJSON(PathUtils.join(logs, "report.json"), report);
    await IOUtils.writeUTF8(PathUtils.join(logs, "debug.log"), await Zotero.Debug.get());
  }
  async function waitFor(check) {
    for (let i = 0; i < 300; i++) {
      if (check()) return;
      await Zotero.Promise.delay(100);
    }
    throw new Error("Timed out at " + report.stages.at(-1).stage);
  }
  try {
    await record("startup");
    await Zotero.uiReadyPromise;
    await record("waiting for extension");
    await waitFor(() => Zotero.MuPDFCompress?.data.initialized);
    const addon = Zotero.MuPDFCompress;
    await record("initialized");
    if (!addon.snapshot().lockAlive) throw new Error("No session lock");
    const item = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(profile, "résumé test.pdf"), contentType: "application/pdf",
    });
    const path = await item.getFilePathAsync();
    const hash = () => IOUtils.computeHexDigest(path, "sha256");
    report.original = await hash();
    for (const action of ["startCompress", "startRevert"]) {
      await record(action);
      addon[action]([item]);
      await record(action + " queued");
      const queue = Zotero.ProgressQueues.get("mupdf-compress");
      await waitFor(() => queue.getRows()[0]?.status >= 3);
      await record(action + " finished");
      const row = queue.getRows()[0];
      if (row.status !== 4) throw new Error(row.message);
      queue.getDialog().close();
      queue.cancel();
      if (action === "startCompress") {
        report.compressed = await hash();
        if (report.compressed === report.original || addon.snapshot().records[0]?.phase !== "compressed") {
          throw new Error("Expected a changed PDF and recovery record");
        }
      }
    }
    report.restored = await hash();
    if (report.restored !== report.original || addon.snapshot().records.length) {
      throw new Error("Revert did not restore the original and clear recovery state");
    }
    report.passed = true;
  } catch (error) {
    report.error = String(error);
    report.stack = error.stack;
  } finally {
    await record("shutdown");
    Services.startup.quit(Components.interfaces.nsIAppStartup.eAttemptQuit);
  }
}

void startup;
