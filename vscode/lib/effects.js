// @ts-check
"use strict";
/**
 * Inside the editor: a soft highlight pulse on lines somebody else just
 * changed, ghost text after them ("// melih az önce güncelledi (11:58)") and
 * colored strips in the gutter where the others are working right now.
 */
const path = require("path");
const vscode = require("vscode");
const { PEOPLE, capitalize, clock, ghostText, norm, personIndex, shiftMarkers } = require("./model");

const PULSE = [0.38, 0.3, 0.22, 0.15, 0.09, 0.04]; // fades out in PULSE.length * PULSE_STEP ms
const PULSE_STEP = 250;
const GHOST_MS = 3 * 60 * 1000;
const RELOAD_WAIT = 3000; // VS Code reloads a changed file a moment after the engine wrote it

/** @param {vscode.TextDocument} doc @param {number} start @param {number} end */
function lineRange(doc, start, end) {
  if (!doc.lineCount || start >= doc.lineCount) return null;
  return new vscode.Range(Math.max(0, start), 0, Math.min(end, doc.lineCount - 1), 0);
}

function setting(name) {
  return vscode.workspace.getConfiguration("dedev").get(name, true);
}

class Effects {
  /** @param {import("./model").Model} model @param {string} extensionPath */
  constructor(model, extensionPath) {
    this.model = model;
    this.pulseTypes = PULSE.map((alpha, i) => vscode.window.createTextEditorDecorationType({
      backgroundColor: `rgba(56, 189, 248, ${alpha})`,
      isWholeLine: true,
      ...(i === 0 ? { overviewRulerColor: "rgba(56, 189, 248, 0.9)",
                      overviewRulerLane: vscode.OverviewRulerLane.Center } : {}),
    }));
    this.ghostType = vscode.window.createTextEditorDecorationType({
      after: { color: new vscode.ThemeColor("editorCodeLens.foreground"), fontStyle: "italic",
               margin: "0 0 0 3em" },
      rangeBehavior: vscode.DecorationRangeBehavior.ClosedClosed,
    });
    this.peopleTypes = PEOPLE.map(([color], i) => vscode.window.createTextEditorDecorationType({
      gutterIconPath: path.join(extensionPath, "media", `kisi-${i}.svg`),
      gutterIconSize: "cover",
      overviewRulerColor: color,
      overviewRulerLane: vscode.OverviewRulerLane.Left,
      isWholeLine: true,
    }));
    /** @type {Map<string, {line: number, author: string, time: string, until: number}[]>} */
    this.ghosts = new Map();
    /** @type {Map<string, {ranges: number[][], until: number}>} */
    this.waiting = new Map();
    /** @type {Map<vscode.TextEditor, NodeJS.Timeout>} */
    this.animations = new Map();
    /** @type {{path: string, ranges: number[][], at: number} | null} for the tests */
    this.lastFlash = null;
    this.cleanup = setInterval(() => this.expire(), 30000);
  }

  dispose() {
    clearInterval(this.cleanup);
    for (const timer of this.animations.values()) clearTimeout(timer);
    for (const type of [...this.pulseTypes, this.ghostType, ...this.peopleTypes]) type.dispose();
  }

  /** @param {string} key */
  editorsFor(key) {
    return vscode.window.visibleTextEditors.filter(
      (e) => e.document.uri.scheme === "file" && norm(e.document.uri.fsPath) === key);
  }

  /** The engine wrote somebody else's version into a file. @param {any} event */
  remoteChange(event) {
    const key = norm(event.path);
    const now = Date.now();
    const ranges = (event.ranges || []).filter((r) => Array.isArray(r) && r.length === 2);
    this.waiting.set(key, { ranges, until: now + RELOAD_WAIT });
    if (setting("ghostText")) {
      const time = clock(now);
      this.ghosts.set(key, ranges.map(([start]) => ({ line: start, author: event.author, time,
                                                     until: now + GHOST_MS })));
    }
    setTimeout(() => this.flash(key), 350);
  }

  /** @param {vscode.TextDocumentChangeEvent} event */
  documentChanged(event) {
    if (event.document.uri.scheme !== "file") return;
    const key = norm(event.document.uri.fsPath);
    if (!event.document.isDirty) { // reloaded from disk: the new text is the one the ranges belong to
      if ((this.waiting.get(key)?.until || 0) > Date.now()) this.flash(key);
      this.waiting.delete(key);
      this.renderGhosts(key);
      return;
    }
    const ghosts = this.ghosts.get(key);
    if (ghosts && ghosts.length && event.contentChanges.length) {
      this.ghosts.set(key, shiftMarkers(ghosts, event.contentChanges.map((c) => ({
        startLine: c.range.start.line, endLine: c.range.end.line,
        newLines: (c.text.match(/\n/g) || []).length,
      }))));
      this.renderGhosts(key);
    }
  }

  /** @param {string} key */
  flash(key) {
    const waiting = this.waiting.get(key);
    if (!waiting || !setting("highlightChanges")) return;
    for (const editor of this.editorsFor(key)) this.animate(editor, waiting.ranges);
    this.renderGhosts(key);
  }

  /** @param {vscode.TextEditor} editor @param {number[][]} ranges */
  animate(editor, ranges) {
    const lines = /** @type {vscode.Range[]} */ (
      ranges.map(([s, e]) => lineRange(editor.document, s, e)).filter(Boolean));
    const running = this.animations.get(editor);
    if (running) clearTimeout(running);
    for (const type of this.pulseTypes) editor.setDecorations(type, []);
    this.lastFlash = { path: editor.document.uri.fsPath, ranges, at: Date.now() };
    let step = 0;
    const tick = () => {
      if (step > 0) editor.setDecorations(this.pulseTypes[step - 1], []);
      if (step < this.pulseTypes.length) {
        editor.setDecorations(this.pulseTypes[step], lines);
        step += 1;
        this.animations.set(editor, setTimeout(tick, PULSE_STEP));
      } else {
        this.animations.delete(editor);
      }
    };
    tick();
  }

  /** @param {string} key */
  renderGhosts(key) {
    const now = Date.now();
    const ghosts = (this.ghosts.get(key) || []).filter((g) => g.until > now);
    for (const editor of this.editorsFor(key)) {
      const doc = editor.document;
      editor.setDecorations(this.ghostType, ghosts.filter((g) => g.line < doc.lineCount).map((g) => {
        const end = doc.lineAt(g.line).range.end;
        return { range: new vscode.Range(end, end),
                 renderOptions: { after: { contentText: ghostText(doc.languageId, g.author, g.time) } } };
      }));
    }
  }

  /** Strips in the gutter where the others are working (from their cursors). */
  renderPeople() {
    const show = setting("showPresence");
    for (const editor of vscode.window.visibleTextEditors) {
      if (editor.document.uri.scheme !== "file") continue;
      /** @type {vscode.DecorationOptions[][]} */
      const groups = this.peopleTypes.map(() => []);
      for (const person of show ? this.model.peopleAt(editor.document.uri.fsPath) : []) {
        const hover = `${capitalize(person.who)} burada çalışıyor` +
          (person.dirty ? " (kaydedilmemiş değişiklikleri var)" : "");
        for (const [start, end] of person.lines) {
          const range = lineRange(editor.document, start, end);
          if (range) groups[personIndex(person.who)].push({ range, hoverMessage: hover });
        }
      }
      this.peopleTypes.forEach((type, i) => editor.setDecorations(type, groups[i]));
    }
  }

  refresh() {
    this.renderPeople();
    for (const editor of vscode.window.visibleTextEditors) {
      if (editor.document.uri.scheme === "file") this.renderGhosts(norm(editor.document.uri.fsPath));
    }
  }

  expire() {
    const now = Date.now();
    for (const [key, ghosts] of this.ghosts) {
      const alive = ghosts.filter((g) => g.until > now);
      if (alive.length !== ghosts.length) {
        if (alive.length) this.ghosts.set(key, alive);
        else this.ghosts.delete(key);
        this.renderGhosts(key);
      }
    }
  }
}

module.exports = { Effects };
