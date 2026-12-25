/* SPDX-License-Identifier: AGPL-3.0-or-later */

import { fail, uuid } from "./file-support.ts";

// All Windows operations here fail closed if Gecko's js-ctypes is unavailable.
// A drive path is required; device namespaces, UNC paths, streams, and Win32
// aliases are deliberately not accepted by the session and extraction code.
export function windowsParts(path: string): string[] {
  if (!/^[a-zA-Z]:\\/.test(path)) fail("unsafe-path");
  const parts = path.slice(3).split("\\");
  if (parts.length === 1 && !parts[0]) return [];
  for (const part of parts) {
    if (!part || /[. ]$/.test(part) || /[<>:"/|?*]/.test(part) ||
        Array.from(part).some((character) => character.charCodeAt(0) < 32) ||
        /^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)/i.test(part)) {
      fail("unsafe-path");
    }
  }
  return parts;
}

type Defer = (release: () => void) => void;

function native<T>(action: (ctypes: any, kernel: any, security: any, defer: Defer) => T): T {
  const releases: (() => void)[] = [];
  const defer: Defer = release => releases.push(release);
  const cleanup = () => {
    let failed = false;
    for (const release of releases.reverse()) {
      try { release(); } catch { failed = true; }
    }
    if (failed) fail("windows-security-unavailable");
  };
  const unavailable = (error: unknown): never => {
    if ((error as { safeCode?: string })?.safeCode) throw error;
    return fail("windows-security-unavailable");
  };
  let result: T;
  try {
    const { ctypes } = ChromeUtils.importESModule("resource://gre/modules/ctypes.sys.mjs");
    const kernel = ctypes.open("kernel32.dll");
    defer(() => kernel.close());
    const security = ctypes.open("advapi32.dll");
    defer(() => security.close());
    result = action(ctypes, kernel, security, defer);
  } catch (error) {
    cleanup();
    return unavailable(error);
  }
  if (result instanceof Promise) return result.catch(unavailable).finally(cleanup) as T;
  cleanup();
  return result;
}

function fileBindings(ctypes: any, kernel: any, defer: Defer) {
  const { voidptr_t: ptr, uint32_t: dword, int32_t: bool, winapi_abi: abi } = ctypes;
  const filetime = ctypes.StructType("FILETIME", [{ low: dword }, { high: dword }]);
  const fileInfo = ctypes.StructType("BY_HANDLE_FILE_INFORMATION", [
    { attributes: dword }, { creation: filetime }, { access: filetime }, { write: filetime },
    { volume: dword }, { sizeHigh: dword }, { sizeLow: dword }, { links: dword },
    { indexHigh: dword }, { indexLow: dword },
  ]);
  const create = kernel.declare("CreateFileW", abi, ptr, ctypes.jschar.ptr, dword, dword, ptr, dword, dword, ptr);
  const info = kernel.declare("GetFileInformationByHandle", abi, bool, ptr, fileInfo.ptr);
  const close = kernel.declare("CloseHandle", abi, bool, ptr);
  const invalid = ctypes.cast(ctypes.intptr_t(-1), ptr).toString();
  function own(handle: any) {
    defer(() => { if (!close(handle)) fail("windows-security-unavailable"); });
    return handle;
  }
  function open(path: string, access: number, share: number, attributes: any, disposition: number, code: string) {
    const handle = create(path, access, share, attributes, disposition, 0x00200000, null);
    if (handle.toString() === invalid) fail(code);
    return own(handle);
  }
  function stat(handle: any) {
    const value = fileInfo();
    if (!info(handle, value.address()) || (Number(value.attributes) & (0x400 | 0x10)) || Number(value.links) !== 1) {
      fail("unsafe-path");
    }
    return value;
  }
  return { open, stat, own };
}

export function checkWindowsPath(path: string, allowMissing: boolean): string | undefined {
  const parts = windowsParts(path);
  return native((ctypes, kernel, _security, defer) => {
    const attributes = kernel.declare("GetFileAttributesW", ctypes.winapi_abi, ctypes.uint32_t, ctypes.jschar.ptr);
    const files = fileBindings(ctypes, kernel, defer);
    let current = path.slice(0, 3);
    for (const part of ["", ...parts]) {
      if (part) current += (current.endsWith("\\") ? "" : "\\") + part;
      const value = Number(attributes(current));
      if (value === 0xffffffff) {
        const error = Number(ctypes.winLastError);
        if (allowMissing && (error === 2 || error === 3)) return;
        if (error === 2 || error === 3) fail("missing-path");
        fail("unsafe-path");
      }
      if (value & 0x400) fail("symlink-path"); // FILE_ATTRIBUTE_REPARSE_POINT, including junctions
      if (!(value & 0x10)) {
        const stat = files.stat(files.open(current, 0x80, 7, null, 3, "unsafe-path"));
        if (current === path) return `${stat.volume}:${stat.indexHigh}:${stat.indexLow}`;
      }
    }
  });
}

function privateSecurity(ctypes: any, kernel: any, security: any, defer: Defer, purpose: "directory" | "backup" | "restore") {
  const { voidptr_t: ptr, uint32_t: dword, int32_t: bool, winapi_abi: abi } = ctypes;
  const files = fileBindings(ctypes, kernel, defer);
  const sidAttributes = ctypes.StructType("SID_AND_ATTRIBUTES", [{ Sid: ptr }, { Attributes: dword }]);
  const tokenUser = ctypes.StructType("TOKEN_USER", [{ User: sidAttributes }]);
  const tokenOwner = ctypes.StructType("TOKEN_OWNER", [{ Owner: ptr }]);
  const securityAttributes = ctypes.StructType("SECURITY_ATTRIBUTES", [
    { nLength: dword }, { lpSecurityDescriptor: ptr }, { bInheritHandle: bool },
  ]);
  const currentProcess = kernel.declare("GetCurrentProcess", abi, ptr);
  const openToken = security.declare("OpenProcessToken", abi, bool, ptr, dword, ptr.ptr);
  const tokenInfo = security.declare("GetTokenInformation", abi, bool, ptr, dword, ptr, dword, dword.ptr);
  const sidString = security.declare("ConvertSidToStringSidW", abi, bool, ptr, ctypes.jschar.ptr.ptr);
  const parseDescriptor = security.declare("ConvertStringSecurityDescriptorToSecurityDescriptorW", abi,
    bool, ctypes.jschar.ptr, dword, ptr.ptr, dword.ptr);
  const localFree = kernel.declare("LocalFree", abi, ptr, ptr);
  function free(value: any) {
    if (!value.isNull() && !localFree(ctypes.cast(value, ptr)).isNull()) fail("windows-security-unavailable");
  }
  const token = ptr();
  if (!openToken(currentProcess(), 8, token.address())) fail("windows-security-unavailable");
  files.own(token);
  function tokenSid(kind: "user" | "owner"): string {
    const infoClass = kind === "user" ? 1 : 4;
    const size = dword();
    tokenInfo(token, infoClass, null, 0, size.address());
    if (!size.value) fail("windows-security-unavailable");
    const bytes = ctypes.ArrayType(ctypes.uint8_t, Number(size.value))();
    if (!tokenInfo(token, infoClass, bytes, size.value, size.address())) fail("windows-security-unavailable");
    const value = kind === "user" ? ctypes.cast(bytes.address(), tokenUser.ptr).contents.User.Sid
      : ctypes.cast(bytes.address(), tokenOwner.ptr).contents.Owner;
    const text = ctypes.jschar.ptr();
    defer(() => free(text));
    if (!sidString(value, text.address())) fail("windows-security-unavailable");
    return text.readString();
  }
  const sid = tokenSid("user");
  // Match the engine-created PDF's token owner on Revert. A different owner
  // can cause ReplaceFileW to add an explicit grant for the previous owner.
  const owner = purpose === "restore" ? tokenSid("owner") : sid;
  const inheritance = purpose === "directory" ? "OICI" : "";
  const descriptor = ptr();
  defer(() => free(descriptor));
  if (!parseDescriptor(`O:${owner}D:P(A;${inheritance};FA;;;${sid})`, 1, descriptor.address(), null) ||
      descriptor.isNull()) fail("windows-security-unavailable");
  const attributes = securityAttributes();
  attributes.nLength = securityAttributes.size;
  attributes.lpSecurityDescriptor = descriptor;
  attributes.bInheritHandle = 0;
  return { files, attributes, securityAttributes, descriptor, free };
}

export interface WindowsPrivateOptions {
  privateRoot?: string;
  ignoreExisting?: boolean;
  verifyExistingOnly?: boolean;
}

// Create each private directory with its ACL at creation time. Existing
// directories must already have exactly this protected, owner-only ACL.
export function ensureWindowsPrivateDirectory(path: string, options: WindowsPrivateOptions): void {
  const root = options.privateRoot || path;
  const rootParts = windowsParts(root);
  const parts = windowsParts(path);
  if (root.slice(0, 2).toLowerCase() !== path.slice(0, 2).toLowerCase() ||
      rootParts.length > parts.length ||
      rootParts.some((part, index) => part.toLowerCase() !== parts[index].toLowerCase())) fail("unsafe-path");
  if (!rootParts.length) fail("unsafe-path");
  const parent = rootParts.length === 1 ? root.slice(0, 3) : root.slice(0, root.lastIndexOf("\\"));
  checkWindowsPath(parent, false);
  native((ctypes, kernel, security, defer) => {
    const ptr = ctypes.voidptr_t;
    const dword = ctypes.uint32_t;
    const winapi = ctypes.winapi_abi;
    const BOOL = ctypes.int32_t;
    const { attributes, securityAttributes, descriptor, free } = privateSecurity(ctypes, kernel, security, defer, "directory");
    const stringDescriptor = security.declare("ConvertSecurityDescriptorToStringSecurityDescriptorW", winapi,
      BOOL, ptr, dword, dword, ctypes.jschar.ptr.ptr, dword.ptr);
    const getSecurity = security.declare("GetNamedSecurityInfoW", winapi, dword,
      ctypes.jschar.ptr, dword, dword, ptr.ptr, ptr.ptr, ptr.ptr, ptr.ptr, ptr.ptr);
    const createDirectory = kernel.declare("CreateDirectoryW", winapi, BOOL,
      ctypes.jschar.ptr, securityAttributes.ptr);
    const toString = (sd: any): string => {
      const out = ctypes.jschar.ptr();
      try {
        if (!stringDescriptor(sd, 1, 5, out.address(), null)) fail("windows-security-unavailable");
        return out.readString().replace("D:PAI", "D:P");
      } finally { free(out); }
    };
    const expected = toString(descriptor);
    let current = root;
    for (let index = rootParts.length; index <= parts.length; index++) {
      if (index > rootParts.length) current += "\\" + parts[index - 1];
      if (!options.verifyExistingOnly) {
        const created = Number(createDirectory(current, attributes.address())) !== 0;
        if (!created && Number(ctypes.winLastError) !== 183) fail("windows-private-directory");
        if (!created && index === parts.length && options.ignoreExisting === false) fail("windows-private-directory");
      }
      if (checkWindowsPath(current, false) !== undefined) fail("windows-private-directory");
      const owner = ptr();
      const dacl = ptr();
      const actual = ptr();
      try {
        if (Number(getSecurity(current, 1, 5, owner.address(), null, dacl.address(), null, actual.address())) !== 0) {
          fail("windows-private-directory");
        }
        if (owner.isNull() || dacl.isNull() || toString(actual) !== expected) fail("windows-private-directory");
      } finally { free(actual); }
    }
  });
}

// A backup is created with its final ACL before any document bytes are written.
// The source and destination stay open without write/delete sharing during copy.
export async function copyWindowsPrivateFile(source: string, destination: string, purpose: "backup" | "restore"): Promise<void> {
  checkWindowsPath(source, false);
  checkWindowsPath(destination, true);
  const parent = destination.slice(0, destination.lastIndexOf("\\"));
  ensureWindowsPrivateDirectory(parent, { verifyExistingOnly: true });
  await native(async (ctypes, kernel, security, defer) => {
    const ptr = ctypes.voidptr_t;
    const dword = ctypes.uint32_t;
    const bool = ctypes.int32_t;
    const abi = ctypes.winapi_abi;
    const { files, attributes } = privateSecurity(ctypes, kernel, security, defer, purpose);
    const read = kernel.declare("ReadFile", abi, bool, ptr, ptr, dword, dword.ptr, ptr);
    const write = kernel.declare("WriteFile", abi, bool, ptr, ptr, dword, dword.ptr, ptr);
    const input = files.open(source, 0x80000000, 1, null, 3, "backup");
    files.stat(input);
    const output = files.open(destination, 0x40000000, 0, attributes.address(), 1, "backup");
    const buffer = ctypes.ArrayType(ctypes.uint8_t, 1024 * 1024)();
    for (;;) {
      const received = dword();
      if (!read(input, buffer, buffer.length, received.address(), null)) fail("backup");
      if (!received.value) break;
      const written = dword();
      if (!write(output, buffer, received.value, written.address(), null) || written.value !== received.value) {
        fail("backup");
      }
      await Zotero.Promise.delay(0);
    }
  });
}

// Merging from a private parent can replace the attachment's inherited ACEs.
// Move the private file beside the attachment without overwriting a collision,
// then merge security metadata without ignoring ACL errors.
export function replaceWindowsFile(output: string, original: string): void {
  checkWindowsPath(original, false);
  checkWindowsPath(output, false);
  const staged = original.slice(0, original.lastIndexOf("\\") + 1) + `.mupdf-compress-${uuid()}.pdf`;
  checkWindowsPath(staged, true);
  native((ctypes, kernel) => {
    const move = kernel.declare("MoveFileExW", ctypes.winapi_abi, ctypes.int32_t,
      ctypes.jschar.ptr, ctypes.jschar.ptr, ctypes.uint32_t);
    const remove = kernel.declare("DeleteFileW", ctypes.winapi_abi, ctypes.int32_t, ctypes.jschar.ptr);
    const replace = kernel.declare("ReplaceFileW", ctypes.winapi_abi, ctypes.int32_t,
      ctypes.jschar.ptr, ctypes.jschar.ptr, ctypes.jschar.ptr, ctypes.uint32_t,
      ctypes.voidptr_t, ctypes.voidptr_t);
    if (!move(output, staged, 0)) fail("replacement");
    let installed = false;
    try {
      if (!replace(original, staged, null, 0, null, null)) fail("replacement");
      installed = true;
    } finally {
      if (!installed) remove(staged);
    }
  });
}
