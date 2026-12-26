/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { checkNoSymlinks, component, ensurePrivateDirectory, fail, fileHash, join, readResourceBytes } from "./files";

export const MAX_PDF_BYTES = 512 * 1024 * 1024;
const MAX_PAGES = 2_000;
const ENGINE_TIMEOUT_MS = 120_000;

export const CLEAN = [
  "clean", "-ggg", "-z", "-Z", "-f", "-i", "-m", "--structure=keep",
  "--color-image-subsample-dpi=150", "--color-image-recompress-method=jpeg:85",
  "--gray-image-subsample-dpi=150", "--gray-image-recompress-method=jpeg:85",
  "--recompress-images-when=smaller",
];

function bytesHash(bytes: Uint8Array): string {
  const hash = component("@mozilla.org/security/hash;1").createInstance(Components.interfaces.nsICryptoHash);
  hash.init(hash.SHA256);
  hash.update(bytes, bytes.length);
  return Array.from(hash.finish(false), (byte: string) => byte.charCodeAt(0).toString(16).padStart(2, "0")).join("");
}

const runtimes = new Map([
  ["linux-x86_64", ["Linux", "x86_64-gcc3"]],
  ["windows-x86_64", ["WINNT", "x86_64-msvc"]],
  ["macos-x86_64", ["Darwin", "x86_64-gcc3"]],
  ["macos-arm64", ["Darwin", "aarch64-gcc3"]],
]);

export async function extractNative(root: string): Promise<Record<string, string>> {
  const native = JSON.parse(new TextDecoder().decode(await readResourceBytes(root + "native/components.json")));
  if (!native || native.schemaVersion !== 1) fail("native-digest-manifest");
  let os: string | undefined;
  let abi: string | undefined;
  try {
    os = Services.appinfo?.OS;
    abi = Services.appinfo?.XPCOMABI;
  } catch {
    fail("native-unsupported");
  }
  const runtime = [...runtimes.values()].find(([system, architecture]) => system === os && architecture === abi);
  if (!runtime) fail("native-unsupported");
  const suffix = os === "WINNT" ? ".exe" : "";
  if (!native.platforms || typeof native.platforms !== "object" || Array.isArray(native.platforms)) {
    fail("native-digest-manifest");
  }
  const matches = Object.entries(native.platforms as Record<string, {
    os?: string; abi?: string; artifact: string; files: Array<{ name: string; path: string; sha256: string; executable: boolean }>;
  }>).filter(([, candidate]) => candidate?.os === os && candidate?.abi === abi);
  if (matches.length !== 1) fail("native-unsupported");
  const [platformId, platform] = matches[0];
  if (runtimes.has(platformId) && runtimes.get(platformId) !== runtime) fail("native-unsupported");
  if (!/^[a-z0-9][a-z0-9_-]*$/.test(platformId)) fail("native-digest-manifest");
  if (!Array.isArray(platform.files)) fail("native-digest-manifest");
  const names = new Set<string>();
  for (const file of platform.files) {
    if (!file || typeof file.name !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(file.name) ||
        file.path !== `${platformId}/${file.name}` || typeof file.sha256 !== "string" ||
        !/^[a-f0-9]{64}$/.test(file.sha256) || typeof file.executable !== "boolean" ||
        names.has(os === "Linux" ? file.name : file.name.toLowerCase()) ||
        (os === "WINNT" && (file.name.endsWith(".") ||
          /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(file.name)))) {
      fail("native-digest-manifest");
    }
    names.add(os === "Linux" ? file.name : file.name.toLowerCase());
  }
  if (!["mutool", "session-lock"].every((name) =>
    platform.files.some((file) => file.name === name + suffix && file.executable === true),
  )) fail("native-digest-manifest");
  const identity = bytesHash(new TextEncoder().encode(JSON.stringify(platform.files)));
  if (identity !== platform.artifact) fail("native-digest-manifest");
  const profile = Zotero.getProfileDirectory().path;
  const cache = join(profile, "mupdf-compress", platformId, platform.artifact);
  checkNoSymlinks(cache, true);
  await ensurePrivateDirectory(cache, { privateRoot: join(profile, "mupdf-compress") });
  checkNoSymlinks(cache);
  const paths: Record<string, string> = {};
  for (const file of platform.files) {
    const bytes = await readResourceBytes(root + "native/" + file.path);
    if (bytesHash(bytes) !== file.sha256) fail("native-digest-mismatch");
    const path = join(cache, file.name);
    if (!(await IOUtils.exists(path)) || fileHash(path) !== file.sha256) {
      checkNoSymlinks(path, true);
      await IOUtils.write(path, bytes, { mode: "overwrite" });
    }
    if (os !== "WINNT") await IOUtils.setPermissions(path, file.executable ? 0o700 : 0o600);
    if (fileHash(path) !== file.sha256) fail("native-digest-mismatch");
    paths[file.name] = path;
  }
  paths.mutool = paths["mutool" + suffix];
  paths["session-lock"] = paths["session-lock" + suffix];
  return paths;
}

export async function drain(pipe: { readString(): Promise<string | undefined> }, keep = false): Promise<string> {
  let text = "";
  for (;;) {
    const chunk = await pipe.readString();
    if (!chunk) break;
    if (keep) {
      text += chunk;
      if (text.length > 4 * 1024 * 1024) fail("engine-output-limit");
    }
  }
  return text;
}

// Each operation runs at most one engine child at a time.
export class EngineTask {
  private cancelled = false;
  private child?: { kill(timeout: number): void };

  cancel(): void {
    this.cancelled = true;
    this.terminate();
  }

  check(): void {
    if (this.cancelled) fail("cancelled");
  }

  attach(child: { kill(timeout: number): void }): void {
    this.child = child;
    this.check();
  }

  terminate(): void {
    try {
      this.child?.kill(0);
    } catch {
      // The child may already have exited. The runner still waits for exit.
    }
    this.detach();
  }

  detach(): void {
    this.child = undefined;
  }
}

export async function nativeRun(
  subprocess: any,
  mutoolPath: string,
  args: string[],
  task = new EngineTask(),
): Promise<string> {
  const result = await run(subprocess, mutoolPath, args, task, false);
  if (result.exitCode !== 0) fail("engine-exit");
  return result.stdout;
}

interface RunResult {
  stdout: string;
  stderr: string;
  exitCode: number;
}

async function closeInput(proc: any, subprocess: any): Promise<void> {
  try {
    await proc.stdin.close();
  } catch (error) {
    // A short-lived child can exit before stdin is closed. Only EOF is benign.
    if ((error as { errorCode?: number }).errorCode !== subprocess.ERROR_END_OF_FILE) throw error;
  }
}

async function run(
  subprocess: any,
  mutoolPath: string,
  args: string[],
  task: EngineTask,
  capture: boolean,
): Promise<RunResult> {
  let proc: any;
  let exit: Promise<{ exitCode: number }> | undefined;
  let timer: number | undefined;
  task.check();
  try {
    // Include launch time, but retain ownership until a late child can be killed and reaped.
    const deadline = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, ENGINE_TIMEOUT_MS);
    });
    proc = await subprocess.call({
      command: mutoolPath,
      arguments: args,
      stderr: "pipe",
      environmentAppend: true,
      environment: {
        LC_ALL: "C", LANG: "C",
        ...(args[0] === "clean" && { MUPDF_COMPRESS_MAX_BYTES: String(MAX_PDF_BYTES) }),
      },
    });
    task.attach(proc);
    exit = Promise.resolve(proc.wait());
    const completed = await Promise.race([
      Promise.all([drain(proc.stdout, capture), drain(proc.stderr, capture), exit, closeInput(proc, subprocess)]),
      deadline,
    ]);
    if (!completed) fail("engine-timeout");
    const [stdout, stderr, result] = completed;
    return { stdout, stderr, exitCode: result.exitCode };
  } catch (error) {
    if (proc) {
      task.terminate();
      await (exit ?? proc.wait());
    }
    return fail((error as { safeCode?: string }).safeCode || "engine-unavailable");
  } finally {
    if (timer !== undefined) clearTimeout(timer);
    task.detach();
    task.check();
  }
}

export async function documentInfo(
  subprocess: any,
  mutoolPath: string,
  path: string,
  failure = "unreadable",
  task = new EngineTask(),
): Promise<number> {
  const result = await run(subprocess, mutoolPath, ["info", "-M", path], task, true);
  if (/cannot authenticate password/i.test(result.stderr)) fail("encrypted");
  if (result.exitCode !== 0) fail(failure);
  if (/Encryption object/i.test(result.stdout)) fail("encrypted");
  const match = result.stdout.match(/^Pages:\s*(\d+)\s*$/m);
  const pages = Number(match?.[1] ?? 0);
  if (pages < 1) fail("validation");
  if (pages > MAX_PAGES) fail("page-limit");
  return pages;
}

async function render(subprocess: any, mutoolPath: string, path: string, task: EngineTask): Promise<void> {
  try {
    const discard = Services.appinfo.OS === "WINNT" ? "NUL" : "/dev/null";
    await nativeRun(subprocess, mutoolPath, ["draw", "-r", "72", "-F", "ppm", "-o", discard, path], task);
  } catch (error) {
    if ((error as { safeCode?: string }).safeCode === "engine-exit") fail("validation");
    throw error;
  }
}

export async function validate(
  subprocess: any,
  mutoolPath: string,
  input: string,
  output: string,
  task = new EngineTask(),
): Promise<void> {
  if (!(await IOUtils.exists(output)) || !(await IOUtils.stat(output)).size) fail("validation");
  if ((await documentInfo(subprocess, mutoolPath, input, "validation", task)) !== (await documentInfo(subprocess, mutoolPath, output, "validation", task))) {
    fail("validation");
  }
  await render(subprocess, mutoolPath, input, task);
  await render(subprocess, mutoolPath, output, task);
}
