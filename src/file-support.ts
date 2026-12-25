/* SPDX-License-Identifier: AGPL-3.0-or-later */

export function fail(code: string, checkedPath?: string): never {
  const error = new Error(code) as Error & { safeCode?: string; checkedPath?: string };
  error.safeCode = code;
  if (checkedPath !== undefined) error.checkedPath = checkedPath;
  throw error;
}

export function uuid(): string {
  return Services.uuid.generateUUID().toString().slice(1, -1);
}
