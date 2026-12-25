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
    if (Zotero.isWin) {
      await record("linked PDF aliases");
      const link = name => Zotero.Attachments.linkFromFile({
        file: PathUtils.join(profile, name), contentType: "application/pdf",
      });
      const owner = await link("résumé test.pdf");
      const alias = await link("résumé TEST.pdf");
      const source = owner.getFilePath();
      if (source === alias.getFilePath()) throw new Error("Expected different linked path spellings");
      const api = addon.operation;
      const expectCode = (result, code) => {
        if (result?.code !== code) throw new Error(`Expected ${code}, got ${result?.code}`);
      };
      const reader = await Zotero.Reader.open(alias.id);
      expectCode(await api.compress(owner), "open");
      reader.close();
      await waitFor(() => !Zotero.Reader._readers.includes(reader));

      let concurrent;
      api.hooks.afterBackup = async () => {
        delete api.hooks.afterBackup;
        concurrent = await api.compress(alias);
      };
      expectCode(await api.compress(owner), "success");
      expectCode(concurrent, "alias-busy");
      await record("linked PDF replaced");
      expectCode(await api.compress(alias), "alias-compressed");
      expectCode(await api.revert(alias), "alias-compressed");
      expectCode(await api.revert(owner), "success");
      if (await IOUtils.computeHexDigest(source, "sha256") !== report.original) {
        throw new Error("Linked PDF was not restored");
      }
      expectCode(await api.compress(alias), "success");
      expectCode(await api.revert(alias), "success");
      await record("linked PDF aliases restored");

      const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
      const descriptor = async path => {
        const proc = await Subprocess.call({
          command: Services.env.get("MUPDF_WINDOWS_TEST_HOST").replaceAll("/", "\\"),
          arguments: ["--test-security-descriptor", path],
        });
        let value = "";
        for (;;) {
          const chunk = await proc.stdout.readString();
          if (!chunk) break;
          value += chunk;
        }
        if ((await proc.wait()).exitCode !== 0 || !value) throw new Error("Cannot read attachment ACL");
        // ReplaceFileW can mark a DACL as auto-inherited. Keep protection and every ACE flag.
        return value.replace(/D:(P?)AI\(/, "D:$1(");
      };
      for (const kind of ["inherited", "protected", "mixed"]) {
        const attachment = await link(`${kind}.pdf`);
        const file = attachment.getFilePath();
        const before = await descriptor(file);
        const inherited = /\(A;[^;]*ID;/.test(before);
        const explicit = /\(A;;/.test(before);
        if (before.includes("D:P") !== (kind === "protected") ||
            inherited !== (kind !== "protected") || explicit !== (kind !== "inherited")) {
          throw new Error(`Unexpected ${kind} ACL: ${before}`);
        }
        for (const action of ["compress", "revert"]) {
          expectCode(await api[action](attachment), "success");
          const after = await descriptor(file);
          if (after !== before) throw new Error(`${action} changed ${kind} ACL: ${before} to ${after}`);
          await record(`${action} preserved ${kind} ACL`);
        }
      }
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
