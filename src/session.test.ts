/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { deepEqual, equal, match, ok, rejects } from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { constants, existsSync, lstatSync, readFileSync, realpathSync, statSync, accessSync } from "node:fs";
import { chmod, copyFile, mkdir, mkdtemp, readFile, readdir, rename, rm, rmdir, stat, symlink, unlink, writeFile } from "node:fs/promises";
import { registerHooks } from "node:module";
import { basename, dirname, join } from "node:path";
import { type Readable } from "node:stream";
import { test } from "node:test";
import { appinfo, nativeDirectory, temporary } from "./test-fixtures/native.mjs";
import { queueMessage, resultFromOutcome } from "./queue-view.ts";
import { selectPdfs } from "./target.ts";

// Exercise the extension's session APIs with Node adapters for Gecko host APIs.
const hooks = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (process.platform === "win32" && specifier === "./windows.ts") {
      return nextResolve(new URL("./test-fixtures/windows-node-host.mjs", import.meta.url).href, context);
    }
    if (specifier === "./engine" && context.parentURL?.endsWith("/operation.ts")) {
      // Run the packaged tools directly; native-extraction.test.ts covers installation.
      const source = `export * from ${JSON.stringify(new URL("./engine.ts", import.meta.url).href)};
        export function extractNative(root) {
          return { mutool: root + '/mutool', 'session-lock': root + '/session-lock' };
        }`;
      return nextResolve("data:text/javascript," + encodeURIComponent(source), context);
    }
    if (specifier.startsWith("./") && !specifier.endsWith(".ts")) return nextResolve(specifier + ".ts", context);
    return nextResolve(specifier, context);
  },
});
let session: typeof import("./session.ts");
let operation: typeof import("./operation.ts");
let queue: typeof import("./queue.ts");
let lifecycle: typeof import("./hooks.ts").default;
try {
  session = await import("./session.ts");
  operation = await import("./operation.ts");
  queue = await import("./queue.ts");
  lifecycle = (await import("./hooks.ts")).default;
} finally {
  hooks.deregister();
}
const { cleanSession, initSession, releaseLock } = session;
const helper = join(nativeDirectory, process.platform === "win32" ? "session-lock.exe" : "session-lock");

async function makePrivateDirectory(path: string) {
  if (process.platform === "win32") {
    const { ensureWindowsPrivateDirectory } = await import("./test-fixtures/windows-node-host.mjs");
    ensureWindowsPrivateDirectory(path, { ignoreExisting: false });
  } else await mkdir(path, { mode: 0o700 });
}

class LocalFile {
  path = "";
  initWithPath(path: string) { this.path = path; }
  normalize() { this.path = realpathSync(this.path); }
  get parent(): LocalFile | null {
    const parent = dirname(this.path);
    if (parent === this.path) return null;
    const file = new LocalFile();
    file.initWithPath(parent);
    return file;
  }
  get leafName() { return basename(this.path); }
  get permissions() { return statSync(this.path).mode; }
  exists() { return existsSync(this.path); }
  isSymlink() {
    try { return lstatSync(this.path).isSymbolicLink(); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return false;
      throw error;
    }
  }
  isDirectory() { return statSync(this.path).isDirectory(); }
  isFile() { return statSync(this.path).isFile(); }
  isWritable() {
    try { accessSync(this.path, constants.W_OK); return true; }
    catch { return false; }
  }
}

function pipe(stream: Readable) {
  const iterator = stream[Symbol.asyncIterator]();
  let buffer = "";
  let ended = false;
  return {
    async readString(length = 1): Promise<string | undefined> {
      while (buffer.length < length && !ended) {
        const chunk = await iterator.next();
        if (chunk.done) ended = true;
        else buffer += chunk.value.toString();
      }
      if (!buffer) return undefined;
      const result = buffer.slice(0, length);
      buffer = buffer.slice(length);
      return result;
    },
  };
}

async function withSessionHost(
  run: (folder: string, subprocess: unknown) => Promise<void>,
  windows = process.platform === "win32",
) {
  const folder = await mkdtemp(join(temporary, "mupdf session café 文献-"));
  const children = new Map<ReturnType<typeof spawn>, Promise<void>>();
  const openLocks = new Set<string>();
  const subprocess = {
    async call({ command, arguments: args, environment }: { command: string; arguments: string[]; environment?: NodeJS.ProcessEnv }) {
      const child = spawn(command, args, { stdio: ["pipe", "pipe", "pipe"], env: { ...process.env, ...environment } });
      openLocks.add(args[0]);
      const timer = setTimeout(() => child.kill("SIGKILL"), process.platform === "win32" ? 30000 : 5000);
      const exited = new Promise<void>((resolve) => {
        child.once("error", () => {});
        child.once("close", () => {
          clearTimeout(timer);
          children.delete(child);
          openLocks.delete(args[0]);
          resolve();
        });
      });
      children.set(child, exited);
      child.stdin.on("error", () => {});
      return {
        pid: child.pid,
        stdin: { async close() { child.stdin.end(); } },
        stdout: pipe(child.stdout), stderr: pipe(child.stderr),
        wait: async () => { await exited; return { exitCode: child.exitCode }; },
        kill: () => child.kill("SIGKILL"),
      };
    },
  };
  const globals = {
    Services: { uuid: { generateUUID: () => `{${randomUUID()}}` }, appinfo: { OS: windows ? "WINNT" : appinfo.OS } },
    Zotero: { Prefs: { get: (name: string) => name.endsWith(".testMode") ? true : folder }, debug: () => {} },
    ChromeUtils: { importESModule: () => ({ Subprocess: subprocess }) },
    Components: {
      classes: {
        "@mozilla.org/file/local;1": { createInstance: () => new LocalFile() },
        "@mozilla.org/network/file-input-stream;1": { createInstance: () => ({
          path: "", init(file: LocalFile) { this.path = file.path; }, close() {},
        }) },
        "@mozilla.org/security/hash;1": { createInstance: () => ({
          hash: createHash("sha256"), init() {},
          updateFromStream(stream: { path: string }) { this.hash.update(readFileSync(stream.path)); },
          finish() { return this.hash.digest("latin1"); },
        }) },
      },
      interfaces: { nsIFile: {} },
    },
    IOUtils: {
      copy: (source: string, dest: string) => copyFile(source, dest, constants.COPYFILE_EXCL),
      move: rename,
      setPermissions: chmod,
      makeDirectory: (path: string, options: { permissions: number; ignoreExisting?: boolean }) =>
        mkdir(path, { mode: options.permissions, recursive: options.ignoreExisting }),
      exists: async (path: string) => existsSync(path),
      getChildren: async (path: string) => (await readdir(path)).map((entry) => join(path, entry)),
      stat: async (path: string) => {
        const info = await stat(path);
        return { size: info.size, type: info.isFile() ? "regular" : "other" };
      },
      readUTF8: (path: string) => readFile(path, "utf8"),
      writeUTF8: (path: string, value: string) => writeFile(path, value, { flag: "wx" }),
      remove: async (path: string) => {
        if (windows && openLocks.has(path)) throw new Error("sharing violation");
        if (lstatSync(path).isDirectory()) await rmdir(path);
        else await unlink(path);
      },
    },
  };
  const originals = new Map(Object.keys(globals).map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  for (const [key, value] of Object.entries(globals)) Object.defineProperty(globalThis, key, { configurable: true, value });
  try {
    await run(folder, subprocess);
  } finally {
    const pending = [...children.values()];
    for (const child of children.keys()) child.kill("SIGKILL");
    await Promise.all(pending);
    for (const [key, original] of originals) {
      if (original) Object.defineProperty(globalThis, key, original);
      else Reflect.deleteProperty(globalThis, key);
    }
    await rm(folder, { recursive: true, force: true });
  }
}

test("startup cleanup respects active ownership and removes only recognized abandoned sessions", async () => {
  await withSessionHost(async (folder, subprocess) => {
    const first = await initSession(subprocess, helper);
    const root = join(folder, "mupdf-compress-v1");
    const backupName = `${randomUUID()}.pdf`;
    const activeBackup = join(first.sessionDir, backupName);
    await writeFile(activeBackup, "active original");

    const abandoned = join(root, randomUUID());
    await makePrivateDirectory(abandoned);
    await writeFile(join(abandoned, "owner.txt"), "MuPDF Compress session v1\n");
    await writeFile(join(abandoned, `${randomUUID()}.pdf`), "abandoned original");

    const unrelated = join(root, "unrelated");
    await mkdir(unrelated);
    await writeFile(join(unrelated, "keep"), "unrelated");
    const outside = join(folder, "outside");
    await mkdir(outside);
    const sentinel = join(outside, "keep");
    await writeFile(sentinel, "outside");
    const redirected = join(root, randomUUID());
    await symlink(outside, redirected, process.platform === "win32" ? "junction" : "dir");

    const unsafe = join(root, randomUUID());
    await makePrivateDirectory(unsafe);
    await writeFile(join(unsafe, "owner.txt"), "MuPDF Compress session v1\n");
    const unsafeLink = join(unsafe, `${randomUUID()}.pdf`);
    await symlink(process.platform === "win32" ? outside : sentinel, unsafeLink,
      process.platform === "win32" ? "junction" : "file");

    const second = await initSession(subprocess, helper);
    equal(await readFile(activeBackup, "utf8"), "active original");
    equal(existsSync(abandoned), false);
    equal(await readFile(join(unrelated, "keep"), "utf8"), "unrelated");
    equal(await readFile(sentinel, "utf8"), "outside");
    ok(lstatSync(redirected).isSymbolicLink());
    ok(lstatSync(unsafeLink).isSymbolicLink());

    await releaseLock(first.lock);
    const third = await initSession(subprocess, helper);
    equal(existsSync(first.sessionDir), false);
    equal(await readFile(sentinel, "utf8"), "outside");
    equal(await cleanSession(second.sessionDir, second.lock), true);
    await releaseLock(second.lock);
    equal(await cleanSession(third.sessionDir, third.lock), true);
    await releaseLock(third.lock);
  });
});

test("cleanup refuses a lock owned by another session", async () => {
  await withSessionHost(async (_folder, subprocess) => {
    const first = await initSession(subprocess, helper);
    const second = await initSession(subprocess, helper);
    const backup = join(second.sessionDir, `${randomUUID()}.pdf`);
    await writeFile(backup, "second original");
    try {
      equal(await cleanSession(second.sessionDir, first.lock), false);
      equal(await readFile(backup, "utf8"), "second original");
    } finally {
      await releaseLock(first.lock);
      await releaseLock(second.lock);
    }
  });
});

test("a failed directory removal leaves a recognized session for a safe retry", async () => {
  await withSessionHost(async (_folder, subprocess) => {
    const owned = await initSession(subprocess, helper);
    const marker = join(owned.sessionDir, "owner.txt");
    const backup = join(owned.sessionDir, `${randomUUID()}.pdf`);
    await writeFile(backup, "original");
    const io = (globalThis as any).IOUtils;
    const remove = io.remove;
    let failOnce = true;
    io.remove = async (path: string) => {
      if (path === owned.sessionDir && failOnce) {
        failOnce = false;
        throw new Error("directory busy");
      }
      await remove(path);
    };
    try {
      await rejects(cleanSession(owned.sessionDir, owned.lock), /directory busy/);
      equal(await readFile(marker, "utf8"), "MuPDF Compress session v1\n");
      equal(owned.lock.alive, true);
      equal(await cleanSession(owned.sessionDir, owned.lock), true);
      equal(existsSync(owned.sessionDir), false);
    } finally {
      io.remove = remove;
      await releaseLock(owned.lock);
    }
  }, true);
});

test("Windows cleanup removes session backups while the lock file remains open", async () => {
  await withSessionHost(async (_folder, subprocess) => {
    const owned = await initSession(subprocess, helper);
    const backup = join(owned.sessionDir, `${randomUUID()}.pdf`);
    await writeFile(backup, "original");
    try {
      equal(await cleanSession(owned.sessionDir, owned.lock), true);
      equal(existsSync(owned.sessionDir), false);
      equal(owned.lock.alive, true);
    } finally {
      await releaseLock(owned.lock);
    }
  }, true);
});

test("release waits for a killed lock helper to exit", async () => {
  let finish!: () => void;
  let killed = false;
  let released = false;
  const exited = new Promise<void>((resolve) => { finish = resolve; });
  const lock = {
    directory: "/owned",
    alive: true,
    proc: {
      stdin: { async close() { throw new Error("close failed"); } },
      wait: () => exited,
      kill: () => { killed = true; },
    },
  };
  const pending = releaseLock(lock).then(() => { released = true; });
  await Promise.resolve();
  await Promise.resolve();
  equal(killed, true);
  equal(released, false);
  finish();
  await pending;
  equal(lock.alive, false);
});

test("Windows startup removes its empty session directory if the owner marker cannot be written", async () => {
  await withSessionHost(async (folder, subprocess) => {
    const io = (globalThis as any).IOUtils;
    io.writeUTF8 = async () => { throw new Error("marker write failed"); };
    await rejects(initSession(subprocess, helper), /marker write failed/);
    const entries = await readdir(join(folder, "mupdf-compress-v1"), { withFileTypes: true });
    equal(entries.length, 1);
    equal(entries[0].isFile(), true);
    equal(entries[0].name.endsWith(".lock"), true);
  }, true);
});

test("session startup stops when exclusive ownership cannot be established", async () => {
  await withSessionHost(async (folder, subprocess) => {
    await rejects(initSession(subprocess, join(folder, "missing-helper")), { safeCode: "lock-unavailable" });
    equal((await readdir(join(folder, "mupdf-compress-v1"))).length, 0);
  });
});

test("macOS uses the physical temporary directory and refuses redirected children", { skip: process.platform !== "darwin" }, async () => {
  await withSessionHost(async (_folder, subprocess) => {
    const alias = await mkdtemp("/tmp/mupdf café-");
    try {
      Zotero.Prefs.get = () => alias;
      const active = await initSession(subprocess, helper);
      equal(dirname(dirname(active.sessionDir)), "/private" + alias);
      await releaseLock(active.lock);
      await symlink(alias, join(alias, "redirect"));
      Zotero.Prefs.get = () => join(alias, "redirect");
      await rejects(initSession(subprocess, helper), { safeCode: "symlink-path" });
    } finally {
      await rm(alias, { recursive: true, force: true });
    }
  });
});

test("linked attachments share file protection but only the owner can Revert", { skip: process.platform !== "linux" }, async () => {
  await withSessionHost(async (folder) => {
    const original = Buffer.concat([await readFile(new URL("./test-fixtures/unicode-metadata.pdf", import.meta.url)), Buffer.alloc(4096, 32)]);
    function linked(id: number, path: string) {
      return {
        id, path, libraryID: 1, key: String(id), attachmentContentType: "application/pdf",
        isAttachment: () => true, isStoredFileAttachment: () => false, isLinkedFileAttachment: () => true,
        isEditable: () => true, getFilePath() { return this.path; }, async getFilePathAsync() { return this.path; },
      };
    }
    const owner = linked(1, `${folder}/Paper.pdf`);
    const alias = linked(2, `${folder}/./Paper.pdf`);
    await writeFile(owner.path, original);
    const readers = [{ _item: alias }];
    Object.assign(Zotero, { Reader: { _readers: readers }, Notifier: { trigger: async () => {} } });
    const api = operation.createOperation(nativeDirectory);
    try {
      await api.ready;
      const blocked = await api.compress(owner);
      equal(queueMessage({ kind: "done", result: resultFromOutcome(blocked) }), "Open in reader");
      deepEqual(await readFile(owner.path), original);
      readers.pop();
      let reason = "";
      api.hooks.afterBackup = async () => {
        delete api.hooks.afterBackup;
        const concurrent = await api.compress(alias);
        reason = queueMessage({ kind: "done", result: resultFromOutcome(concurrent) });
      };
      const before = await stat(owner.path, { bigint: true });
      const result = await api.compress(owner);
      equal(reason, "File in use");
      equal(result.code, "success");
      const installed = await stat(alias.path, { bigint: true });
      ok(installed.ino !== before.ino);
      const repeated = await api.compress(alias);
      equal(queueMessage({ kind: "done", result: resultFromOutcome(repeated) }), "File already compressed");
      equal((await api.revert(alias)).code, "alias-compressed");
      deepEqual(api.snapshot().records.map(({ id }) => id), ["1:1"]);

      const distinct = linked(3, `${folder}/paper.pdf`);
      await copyFile(owner.path, distinct.path);
      const path = owner.path;
      owner.path = distinct.path;
      equal((await api.revert(owner)).code, "revert-changed");
      owner.path = path;
      await writeFile(distinct.path, original);
      equal((await api.compress(distinct)).code, "success");
      readers.push({ _item: alias });
      equal((await api.revert(owner)).code, "open");
      readers.pop();
      equal((await api.revert(owner)).code, "success");
      deepEqual(await readFile(alias.path), original);
      equal((await api.compress(alias)).code, "success");
    } finally {
      delete api.hooks.afterBackup;
      await operation.releaseOperation();
    }
  });
});

for (const stored of [true, false]) {
  test(`Revert resumes incomplete work for a ${stored ? "stored" : "linked"} attachment`, { skip: process.platform === "win32" }, async () => {
    await withSessionHost(async (folder) => {
      const original = Buffer.concat([await readFile(new URL("./test-fixtures/unicode-metadata.pdf", import.meta.url)), Buffer.alloc(4096, 32)]);
      const path = join(folder, "paper.pdf");
      await writeFile(path, original);
      const effects: string[] = [];
      let failure = "";
      function attempt(step: string) {
        effects.push(step);
        if (failure === step) throw new Error(step);
      }
      const item = {
        id: 1, libraryID: 1, key: "ABC", attachmentContentType: "application/pdf",
        isAttachment: () => true, isStoredFileAttachment: () => stored, isLinkedFileAttachment: () => !stored,
        isEditable: () => true, getFilePathAsync: async () => path,
        saveTx: async () => attempt("save"),
      };
      Object.assign(Zotero, {
        Reader: { _readers: [] },
        Notifier: { trigger: async () => attempt("refresh") },
      });
      const api = operation.createOperation(nativeDirectory);
      try {
        await api.ready;
        equal((await api.compress(item)).code, "success");
        effects.length = 0;
        let { backupPath } = api.snapshot().records[0];
        const remove = IOUtils.remove;
        IOUtils.move = async (source, dest) => {
          effects.push("move");
          await rename(source, dest);
        };
        IOUtils.remove = async (file) => {
          if (file === backupPath) attempt("remove");
          await remove(file);
        };
        async function incomplete(step: string, message: RegExp, expected: string[]) {
          failure = step;
          const partial = await api.revert(item);
          equal(partial.code, "partial");
          equal(partial.changed, step === (stored ? "save" : "refresh"));
          match(queueMessage({ kind: "done", result: resultFromOutcome(partial) }, "Revert"), message);
          deepEqual(await readFile(path), original);
          deepEqual(await readFile(backupPath), original);
          equal((await api.compress(item)).code, "repeated");
          deepEqual(effects, expected);
        }
        if (stored) await incomplete("save", /metadata/i, ["move", "save"]);
        const notified = stored ? ["move", "save", "save", "refresh"] : ["move", "refresh"];
        await incomplete("refresh", /refresh/i, notified);
        const expected = [...notified, "refresh", "remove"];
        await incomplete("remove", /cleanup.*pending/i, expected);

        failure = "";
        const retry = await api.revert(item);
        equal(retry.code, "success");
        equal(retry.changed, false);
        deepEqual(effects, [...expected, "remove"]);
        deepEqual(await readFile(path), original);
        equal(existsSync(backupPath), false);
        deepEqual(api.snapshot().records, []);
        equal((await api.compress(item)).code, "success");

        backupPath = api.snapshot().records[0].backupPath;
        const compressed = await readFile(path);
        effects.length = 0;
        const stream = Components.classes["@mozilla.org/network/file-input-stream;1"];
        const create = stream.createInstance;
        IOUtils.move = async (source, dest) => {
          effects.push("move");
          await rename(source, dest);
          stream.createInstance = () => { throw new Error("unreadable"); };
          throw new Error("move failed after installation");
        };
        const uncertain = await api.revert(item);
        equal(uncertain.code, "uncertain");
        match(queueMessage({ kind: "done", result: resultFromOutcome(uncertain) }, "Revert"), /could not be verified/i);
        deepEqual(await readFile(path), original);
        equal((await api.revert(item)).code, "uncertain");
        stream.createInstance = create;
        const other = join(folder, "other.pdf");
        await writeFile(other, compressed);
        item.getFilePathAsync = async () => other;
        equal((await api.revert(item)).code, "revert-changed");
        deepEqual(await readFile(other), compressed);
        item.getFilePathAsync = async () => path;
        await writeFile(path, "external edit");
        equal((await api.revert(item)).code, "uncertain");
        equal(await readFile(path, "utf8"), "external edit");
        equal((await api.compress(item)).code, "unresolved");
        deepEqual(await readFile(backupPath), original);
        deepEqual(effects, ["move"]);

        await writeFile(path, original);
        failure = "refresh";
        const reconciled = await api.revert(item);
        equal(reconciled.code, "partial");
        equal(reconciled.changed, false);
        match(queueMessage({ kind: "done", result: resultFromOutcome(reconciled) }, "Revert"), /refresh/i);
        deepEqual(effects, stored ? ["move", "save", "refresh"] : ["move", "refresh"]);
        deepEqual(await readFile(path), original);
        deepEqual(await readFile(backupPath), original);
        failure = "";
        equal((await api.revert(item)).code, "success");
        deepEqual(effects, stored ? ["move", "save", "refresh", "refresh", "remove"] : ["move", "refresh", "refresh", "remove"]);
        deepEqual(await readFile(path), original);
        equal(existsSync(backupPath), false);
        deepEqual(api.snapshot().records, []);
      } finally {
        await operation.releaseOperation();
      }
    });
  });
}

test("queue cancellation protects live PDFs and session ownership", { skip: process.platform === "win32" }, async (t) => {
  await withSessionHost(async (folder, subprocess) => {
    const original = Buffer.concat([await readFile(new URL("./test-fixtures/unicode-metadata.pdf", import.meta.url)), Buffer.alloc(4096, 32)]);
    const effects: string[] = [];
    const items = [1, 2].map((id) => ({
      id, libraryID: 1, key: String(id), attachmentContentType: "application/pdf",
      isAttachment: () => true, isStoredFileAttachment: () => true, isEditable: () => true,
      getFilePathAsync: async () => join(folder, `${id}.pdf`),
      set attachmentSyncState(value: string) { effects.push(`${id}:${value}`); },
      saveTx: async () => { effects.push(`${id}:save`); },
    }));
    for (const item of items) await writeFile(await item.getFilePathAsync(), original);
    const live = await items[0].getFilePathAsync();
    let cancel: () => void;
    let shutdown: () => Promise<void>;
    const messages = new Map<number, string>();
    const progress = {
      addListener(_name, listener) { cancel = listener; },
      getDialog: () => ({ open() {}, isOpen: () => false, showMinimizeButton() {}, setStatus() {} }),
      getRows: () => items, updateRow(id, _status, message) { messages.set(id, message); },
      cancel() { cancel(); },
    };
    Object.assign(Zotero, {
      Items: { get: (id) => items[id - 1] }, Reader: { _readers: [] },
      Notifier: { trigger: async (_event, _type, id) => { effects.push(`${id}:refresh`); } },
      ProgressQueues: { get: () => progress }, getMainWindows: () => [],
      PreferencePanes: { register() {} }, addShutdownListener(listener) { shutdown = listener; },
    });
    const host = { data: { config: {}, mainWindows: new Set() }, operation: null };
    Object.assign(globalThis, { addon: host, rootURI: nativeDirectory });
    await lifecycle.onStartup();
    const api = host.operation;
    try {
      const calls: string[] = [];
      const spawnChild = subprocess.call;
      subprocess.call = async (options) => {
        calls.push(options.arguments[0]);
        return spawnChild(options);
      };
      api.hooks.afterCompress = () => { cancel(); cancel(); };
      queue.startCompress(items);
      await t.waitFor(() => equal(api.snapshot().busy.length, 0));
      deepEqual(calls, ["info", "clean"]);
      deepEqual(await readFile(live), original);
      deepEqual(api.snapshot().records, []);
      deepEqual(effects, []);
      equal(api.snapshot().lockAlive, true);

      delete api.hooks.afterCompress;
      IOUtils.move = async (source, destination) => {
        const moving = rename(source, destination);
        cancel();
        await moving;
      };
      queue.startCompress(items);
      await t.waitFor(() => equal(api.snapshot().busy.length, 0));
      const compressed = await readFile(live);
      ok(compressed.length < original.length);
      deepEqual(effects, ["1:to_upload", "1:save", "1:refresh"]);
      const { records } = api.snapshot();
      equal(records.length, 1);
      equal(records[0].phase, "compressed");
      deepEqual(await readFile(records[0].backupPath), original);

      IOUtils.move = rename;
      IOUtils.setPermissions = async (path, mode) => {
        await chmod(path, mode);
        if (basename(path) === "output.pdf") cancel();
      };
      effects.length = 0;
      queue.startRevert(items);
      await t.waitFor(() => equal(api.snapshot().busy.length, 0));
      deepEqual(await readFile(live), compressed);
      deepEqual(api.snapshot().records, records);
      deepEqual(await readFile(records[0].backupPath), original);
      deepEqual(effects, []);

      IOUtils.setPermissions = chmod;
      const running = Promise.withResolvers<void>();
      const exited = Promise.withResolvers<void>();
      const acknowledge = Promise.withResolvers<void>();
      let kills = 0;
      let backup = "";
      let output = "";
      subprocess.call = async (options) => {
        if (options.arguments[0] !== "clean") return spawnChild(options);
        [backup, output] = options.arguments.slice(-2);
        await writeFile(output, "unfinished");
        const child = await spawnChild({ command: process.execPath, arguments: ["-e", "setInterval(() => {}, 1000)"] });
        return {
          ...child,
          kill() { kills++; child.kill(); },
          async wait() {
            running.resolve();
            const result = await child.wait();
            exited.resolve();
            await acknowledge.promise;
            return result;
          },
        };
      };
      queue.startCompress([items[1], items[0]]);
      await running.promise;
      const stopping = Promise.all([shutdown(), lifecycle.onShutdown()]);
      try {
        await exited.promise;
        equal(kills, 1);
        equal(api.snapshot().lockAlive, true);
        deepEqual(await readFile(backup), original);
        equal(await readFile(output, "utf8"), "unfinished");
        deepEqual(await readFile(records[0].backupPath), original);
        equal((await api.revert(items[0])).code, "stopped");
      } finally {
        acknowledge.resolve();
        await stopping;
      }
      equal(messages.get(2), "Cancelled");
      equal(messages.get(1), "Shutting down");
      deepEqual(await readFile(await items[1].getFilePathAsync()), original);
      deepEqual(effects, []);
      equal(existsSync(dirname(output)), false);
      equal(existsSync(dirname(backup)), false);
      equal(api.snapshot().lockAlive, false);
      deepEqual(api.snapshot().busy, []);
      deepEqual(api.snapshot().records, []);
    } finally {
      delete api.hooks.afterCompress;
      await lifecycle.onShutdown();
      Reflect.deleteProperty(globalThis, "addon");
      Reflect.deleteProperty(globalThis, "rootURI");
    }
  });
});

test("Compress and Revert respect file limits and Zotero file-edit permissions", { skip: process.platform === "win32" }, async (t) => {
  await withSessionHost(async (folder, subprocess) => {
    const original = Buffer.concat([await readFile(new URL("./test-fixtures/unicode-metadata.pdf", import.meta.url)), Buffer.alloc(4096, 32)]);
    const effects: string[] = [];
    function attachment(id: number, stored: boolean) {
      const path = join(folder, `${id}.pdf`);
      return {
        id, path, libraryID: 1, key: String(id), attachmentContentType: "application/pdf",
        isAttachment: () => true, isStoredFileAttachment: () => stored, isLinkedFileAttachment: () => !stored,
        isEditable: () => true, getFilePathAsync: async () => path,
        set attachmentSyncState(value: string) { effects.push(`${id}:${value}`); },
        saveTx: async () => { effects.push(`${id}:save`); },
      };
    }
    const stored = attachment(1, true);
    stored.isEditable = () => false;
    const linked = attachment(2, false);
    for (const item of [stored, linked]) await writeFile(item.path, original);
    Object.assign(Zotero, {
      Items: { get: () => [stored, linked] }, Reader: { _readers: [] },
      Notifier: { trigger: async (_event, _type, id) => { effects.push(`${id}:refresh`); } },
    });
    const api = operation.createOperation(nativeDirectory);
    try {
      await api.ready;
      equal(api.snapshot().ready, true);
      await t.test("Compress checks size before backup and removes working files on output overflow", async (t) => {
        const measure = IOUtils.stat;
        const copy = t.mock.method(IOUtils, "copy");
        let size: number | undefined = 536870913;
        let grew = false;
        t.mock.method(IOUtils, "stat", async (path) => path === linked.path ? { size } : grew ? { size: 536870913 } : measure(path));
        equal((await api.compress(linked)).code, "input-limit");
        size = undefined;
        equal((await api.compress(linked)).code, "backup");
        equal(copy.mock.callCount(), 0);
        size = 536870912;
        grew = true;
        equal((await api.compress(linked)).code, "input-limit");
        grew = false;
        let backup = "", output = "";
        const launch = subprocess.call;
        t.mock.method(subprocess, "call", (options) => {
          if (options.arguments[0] === "clean") {
            [backup, output] = options.arguments.slice(-2);
            options.environment.MUPDF_COMPRESS_MAX_BYTES = "1";
          }
          return launch(options);
        });
        equal((await api.compress(linked)).code, "engine");
        ok(backup && output);
        equal(existsSync(backup), false);
        equal(existsSync(dirname(output)), false);
        deepEqual(await readFile(linked.path), original);
        deepEqual(api.snapshot().records, []);
      });
      api.hooks.afterBackup = ({ item }) => { effects.push(`${item.id}:backup`); };
      const parent = { isAttachment: () => false, isRegularItem: () => true, getAttachments: () => [1, 2] };
      const [first, second] = selectPdfs([parent]);
      const blocked = await api.compress(first);
      deepEqual(await readFile(stored.path), original);
      deepEqual(api.snapshot().records, []);
      deepEqual(effects, []);
      match(queueMessage({ kind: "done", result: resultFromOutcome(blocked) }), /check.*permission/i);
      equal((await api.compress(second)).code, "success");
      equal((await api.revert(second)).code, "success");
      deepEqual(await readFile(linked.path), original);
      deepEqual(effects, ["2:backup", "2:refresh", "2:refresh"]);

      await t.test("an unavailable permission check blocks preparation", async () => {
        effects.length = 0;
        stored.isEditable = () => { throw new Error("Library unavailable"); };
        equal((await api.compress(stored)).code, "file-permission");
        deepEqual(effects, []);
      });

      await t.test("losing access after backup leaves the original in place and removes the unused backup", async (t) => {
        stored.isEditable = () => true;
        let backup = "";
        const afterBackup = api.hooks.afterBackup;
        t.after(() => { api.hooks.afterBackup = afterBackup; });
        api.hooks.afterBackup = ({ backupPath }) => {
          backup = backupPath;
          stored.isEditable = () => false;
        };
        equal((await api.compress(stored)).code, "file-permission");
        ok(backup);
        equal(existsSync(backup), false);
        deepEqual(await readFile(stored.path), original);
        deepEqual(api.snapshot().records, []);
        deepEqual(effects, []);
      });

      await t.test("permission loss while setting output permissions blocks Compress", async () => {
        stored.isEditable = () => true;
        IOUtils.setPermissions = async (path, mode) => {
          await chmod(path, mode);
          if (basename(path) === "output.pdf") stored.isEditable = () => false;
        };
        const result = await api.compress(stored);
        IOUtils.setPermissions = chmod;
        equal(result.code, "file-permission");
        deepEqual(await readFile(stored.path), original);
        deepEqual(api.snapshot().records, []);
        deepEqual(effects, ["1:backup"]);
      });

      await t.test("blocked Revert keeps the verified backup for retry after access returns", async () => {
        effects.length = 0;
        stored.isEditable = () => true;
        equal((await api.compress(stored)).code, "success");
        deepEqual(effects, ["1:backup", "1:to_upload", "1:save", "1:refresh"]);
        effects.length = 0;
        const compressed = await readFile(stored.path);
        ok(compressed.length < original.length);
        const { records } = api.snapshot();
        equal(records.length, 1);
        const { backupPath } = records[0];

        stored.isEditable = () => false;
        equal((await api.revert(stored)).code, "file-permission");
        stored.isEditable = () => true;
        api.hooks.duringReplace = () => { stored.isEditable = () => false; };
        equal((await api.revert(stored)).code, "file-permission");
        delete api.hooks.duringReplace;
        deepEqual(await readFile(stored.path), compressed);
        deepEqual(api.snapshot().records, records);
        deepEqual(await readFile(backupPath), original);
        deepEqual(effects, []);

        stored.isEditable = () => true;
        equal((await api.revert(stored)).code, "success");
        deepEqual(await readFile(stored.path), original);
        deepEqual(effects, ["1:to_upload", "1:save", "1:refresh"]);
        deepEqual(api.snapshot().records, []);
        equal(existsSync(backupPath), false);
      });
      await t.test("lock loss before replacement leaves the original and defers backup cleanup", async () => {
        let backup = "";
        api.hooks.afterBackup = ({ backupPath }) => { backup = backupPath; };
        IOUtils.setPermissions = async (path, mode) => {
          await chmod(path, mode);
          if (basename(path) !== "output.pdf") return;
          process.kill(api.snapshot().lockPid!, "SIGKILL");
          await t.waitFor(() => equal(api.snapshot().lockAlive, false));
        };
        equal((await api.compress(stored)).code, "lock-unavailable");
        deepEqual(await readFile(stored.path), original);
        deepEqual(api.snapshot().records, []);
        deepEqual(await readFile(backup), original);
        const next = await initSession(subprocess, helper);
        equal(existsSync(dirname(backup)), false);
        await releaseLock(next.lock);
      });
    } finally {
      delete api.hooks.afterBackup;
      delete api.hooks.duringReplace;
      await operation.releaseOperation();
    }
  });
});
