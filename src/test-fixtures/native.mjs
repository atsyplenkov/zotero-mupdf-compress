/* SPDX-License-Identifier: AGPL-3.0-or-later */
import { realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const windows = process.platform === "win32";
const mac = process.platform === "darwin";
const arm = mac && process.arch === "arm64";
export const platformId = windows ? "windows-x86_64" : arm ? "macos-arm64" : mac ? "macos-x86_64" : "linux-x86_64";
export const appinfo = {
  OS: windows ? "WINNT" : mac ? "Darwin" : "Linux",
  XPCOMABI: windows ? "x86_64-msvc" : arm ? "aarch64-gcc3" : "x86_64-gcc3",
};
export const nativeDirectory = resolve(process.env.MUPDF_NATIVE_DIR ||
  fileURLToPath(new URL(`../../addon/native/${platformId}`, import.meta.url)));
export const temporary = mac ? realpathSync(tmpdir()) : tmpdir();
