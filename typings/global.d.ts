declare const _globalThis: {
  [key: string]: any;
  Zotero: _ZoteroTypes.Zotero;
  addon: import("../src/addon").default;
};

declare const rootURI: string;

declare function setTimeout(callback: () => void, delay: number): number;
declare function clearTimeout(id: number): void;

declare const addon: import("../src/addon").default;

declare namespace Zotero {
  let MuPDFCompress: import("../src/addon").default | undefined;
}
