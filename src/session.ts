/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { drain } from "./engine";
import { checkNoSymlinks, ensurePrivateDirectory, fail, join, localFile, log, uuid } from "./files";

const PREF = "extensions.mupdf-compress.temporaryFolder";
const OWNER_MARKER = "MuPDF Compress session v1\n";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export interface Lock {
  directory: string;
  proc: { pid?: number; stdin: { close(): Promise<void> }; wait(): Promise<unknown>; kill(): void };
  alive: boolean;
}

export async function acquireLock(
  subprocess: any,
  lockHelperPath: string,
  directory: string,
): Promise<Lock | null> {
  checkNoSymlinks(directory);
  const sessionDirectory = localFile(directory);
  const windows = Services.appinfo?.OS === "WINNT";
  if (windows && (!sessionDirectory.parent || !UUID.test(sessionDirectory.leafName))) return null;
  // Windows cannot remove a directory while its lock file is open. Keep the
  // lock identity in the parent, and leave it there after the session ends.
  const lockPath = windows
    ? join(sessionDirectory.parent!.path, `${sessionDirectory.leafName}.lock`)
    : join(directory, "session.lock");
  checkNoSymlinks(lockPath, true);
  let proc: any;
  try {
    proc = await subprocess.call({
      command: lockHelperPath,
      arguments: [lockPath],
      stderr: "pipe",
    });
    // Discard helper diagnostics without forwarding document data.
    drain(proc.stderr).catch(() => {});
    if ((await proc.stdout.readString(7)) !== "LOCKED\n") fail("lock-unavailable");
    const held: Lock = { directory, proc, alive: true };
    proc.wait().then(() => {
      held.alive = false;
    });
    return held;
  } catch {
    if (proc) {
      try {
        proc.kill();
      } catch {}
    }
    return null;
  }
}

export async function releaseLock(lock: Lock | null): Promise<void> {
  if (!lock) return;
  try {
    await lock.proc.stdin.close();
    await lock.proc.wait();
  } catch {
    // A failed close does not mean the OS has released ownership.
    lock.alive = false;
    try {
      lock.proc.kill();
    } catch {}
    await lock.proc.wait();
  }
  lock.alive = false;
}

async function recognized(directory: string): Promise<boolean> {
  try {
    checkNoSymlinks(directory);
    const sessionDirectory = localFile(directory);
    if (!sessionDirectory.isDirectory() || !UUID.test(sessionDirectory.leafName)) return false;
    if (Services.appinfo?.OS === "WINNT") {
      if (!sessionDirectory.parent) return false;
      await ensurePrivateDirectory(directory, { privateRoot: sessionDirectory.parent.path, verifyExistingOnly: true });
    }
    const marker = join(directory, "owner.txt");
    checkNoSymlinks(marker);
    const stat = await IOUtils.stat(marker);
    return stat.type === "regular" && stat.size === OWNER_MARKER.length &&
      (await IOUtils.readUTF8(marker)) === OWNER_MARKER;
  } catch {
    return false;
  }
}

export async function cleanSession(directory: string, lock: Lock): Promise<boolean> {
  if (!lock.alive || lock.directory !== directory || !(await recognized(directory))) return false;
  const paths = await IOUtils.getChildren(directory);
  for (const path of paths) {
    checkNoSymlinks(path);
    const name = localFile(path).leafName;
    if (
      !localFile(path).isFile() ||
      !(name === "owner.txt" || name === "session.lock" ||
        (/^[a-f0-9-]{36}\.pdf$/.test(name) && UUID.test(name.slice(0, -4))))
    ) {
      return false;
    }
  }
  for (const path of paths.filter((candidate) => !["owner.txt", "session.lock"].includes(localFile(candidate).leafName))) {
    if (!lock.alive) fail("lock-lost-during-cleanup");
    checkNoSymlinks(path);
    await IOUtils.remove(path);
  }
  if (!lock.alive) fail("lock-lost-during-cleanup");
  const marker = join(directory, "owner.txt");
  checkNoSymlinks(marker);
  await IOUtils.remove(marker);
  try {
    if (!lock.alive) fail("lock-lost-during-cleanup");
    if (Services.appinfo?.OS !== "WINNT") await IOUtils.remove(join(directory, "session.lock"));
    if (!lock.alive) fail("lock-lost-during-cleanup");
    await IOUtils.remove(directory);
  } catch (error) {
    if (lock.alive && (await IOUtils.exists(directory))) {
      try {
        await IOUtils.writeUTF8(marker, OWNER_MARKER, { mode: "create" });
      } catch {
        // Leave partial cleanup state if the marker cannot be restored.
      }
    }
    throw error;
  }
  return true;
}

function temporaryFolder(): string {
  const selected = Zotero.Prefs.get(PREF, true);
  const typed = typeof selected === "string" && selected ? selected : Zotero.getTempDirectory().path;
  // Use the physical macOS system directories without resolving any user-controlled links.
  if (Services.appinfo?.OS === "Darwin" && /^\/(var|tmp)(\/|$)/.test(typed)) return "/private" + typed;
  // Expand only this setting. Unresolved home stays typed and is rejected below.
  if (typed !== "~" && !typed.startsWith("~/")) return typed;
  let home = "";
  try {
    home = (Services.dirsvc.get("Home", Components.interfaces.nsIFile) as nsIFile).path;
  } catch {
    home = "";
  }
  if (typeof home !== "string" || !home.startsWith("/") || home.split("/").includes("..")) return typed;
  if (home.length > 1 && home.endsWith("/")) home = home.slice(0, -1);
  return typed === "~" ? home : home + typed.slice(1);
}

export async function initSession(
  subprocess: any,
  lockHelperPath: string,
): Promise<{ sessionDir: string; lock: Lock }> {
  const selected = temporaryFolder();
  try {
    // A missing folder is a temporary-folder rejection, not missing-path.
    checkNoSymlinks(selected, true);
  } catch (error) {
    const code = (error as { safeCode?: string }).safeCode;
    if (code === "unsafe-path" || code === "missing-path") fail("temporary-folder", selected);
    throw error;
  }
  const folder = localFile(selected);
  if (!folder.exists() || !folder.isDirectory() || !folder.isWritable()) fail("temporary-folder", selected);
  const root = join(selected, "mupdf-compress-v1");
  checkNoSymlinks(root, true);
  await ensurePrivateDirectory(root, { ignoreExisting: true });
  checkNoSymlinks(root);
  if (!localFile(root).isDirectory()) fail("temporary-folder", selected);
  for (const directory of await IOUtils.getChildren(root)) {
    if (!(await recognized(directory))) continue;
    const lock = await acquireLock(subprocess, lockHelperPath, directory);
    if (!lock) continue;
    try {
      await cleanSession(directory, lock);
    } catch {
      log("startup", "cleanup-failed");
    } finally {
      await releaseLock(lock);
    }
  }
  const sessionDir = join(root, uuid());
  await ensurePrivateDirectory(sessionDir, { privateRoot: root, ignoreExisting: false });
  const lock = await acquireLock(subprocess, lockHelperPath, sessionDir);
  if (!lock) {
    try {
      await IOUtils.remove(sessionDir);
    } catch {}
    fail("lock-unavailable");
  }
  try {
    await IOUtils.writeUTF8(join(sessionDir, "owner.txt"), OWNER_MARKER, { mode: "create" });
  } catch (error) {
    await releaseLock(lock);
    try {
      if (Services.appinfo?.OS !== "WINNT") await IOUtils.remove(join(sessionDir, "session.lock"));
      await IOUtils.remove(sessionDir);
    } catch {}
    throw error;
  }
  return { sessionDir, lock };
}
