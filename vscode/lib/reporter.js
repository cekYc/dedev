// @ts-check
"use strict";
/**
 * Tells the engine exactly which files are open, which have unsaved changes
 * and where the cursor is, so it never has to guess from window titles.
 */
const vscode = require("vscode");

const MAX_FILES = 200;

class Reporter {
  /** @param {import("./bridge").BridgeClient} client */
  constructor(client) {
    this.client = client;
    /** @type {NodeJS.Timeout | undefined} */
    this.timer = undefined;
    this.last = "";
  }

  dispose() {
    clearTimeout(this.timer);
  }

  schedule(delay = 150) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.send(), delay);
  }

  /** @returns {Map<string, {path: string, dirty: boolean, active: boolean, lines: number[][]}>} */
  collect() {
    const files = new Map();
    const add = (/** @type {vscode.Uri} */ uri, dirty = false) => {
      if (uri.scheme !== "file") return;
      const known = files.get(uri.fsPath);
      if (known) known.dirty = known.dirty || dirty;
      else files.set(uri.fsPath, { path: uri.fsPath, dirty, active: false, lines: [] });
    };
    const MergeInput = /** @type {any} */ (vscode).TabInputTextMerge; // VS Code 1.79+
    for (const group of vscode.window.tabGroups.all) {
      for (const tab of group.tabs) {
        const input = /** @type {any} */ (tab.input);
        if (input instanceof vscode.TabInputText) add(input.uri, tab.isDirty);
        else if (input instanceof vscode.TabInputTextDiff) add(input.modified, tab.isDirty);
        else if (MergeInput && input instanceof MergeInput) add(input.result, tab.isDirty);
      }
    }
    for (const doc of vscode.workspace.textDocuments) {
      if (doc.isDirty) add(doc.uri, true);
    }
    const editor = vscode.window.activeTextEditor;
    if (editor && editor.document.uri.scheme === "file") {
      add(editor.document.uri, editor.document.isDirty);
      const active = files.get(editor.document.uri.fsPath);
      active.active = true;
      active.dirty = editor.document.isDirty;
      active.lines = editor.selections.slice(0, 10).map((s) => [s.start.line, s.end.line]);
    }
    return files;
  }

  send(force = false) {
    clearTimeout(this.timer);
    const msg = { t: "editors", files: [...this.collect().values()].slice(0, MAX_FILES) };
    const text = JSON.stringify(msg);
    if (!force && text === this.last) return;
    this.last = text;
    this.client.send(msg);
  }
}

module.exports = { Reporter };
