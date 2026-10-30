// @ts-check
"use strict";
/**
 * Status bar item, explorer badges and the CodeLens bar on top of a file
 * that has somebody else's version waiting, a conflict or a deletion.
 */
const path = require("path");
const vscode = require("vscode");
const { PEOPLE, capitalize, clock, initial, personIndex, possessive } = require("./model");

const ACTIVITY_MS = 2500;

class Status {
  /**
   * @param {import("./model").Model} model
   * @param {import("./bridge").BridgeClient} client
   * @param {() => string[]} folders
   */
  constructor(model, client, folders) {
    this.model = model;
    this.client = client;
    this.folders = folders;
    this.item = vscode.window.createStatusBarItem("dedev.status", vscode.StatusBarAlignment.Left, 100);
    this.item.name = "Dedev";
    this.item.command = "dedev.menu";
    this.activityUntil = 0;
    /** @type {NodeJS.Timeout | undefined} */
    this.timer = undefined;
    this.update();
    this.item.show();
  }

  dispose() {
    clearTimeout(this.timer);
    this.item.dispose();
  }

  /** The live session of this window, if any. */
  session() {
    return this.model.sessionsFor(this.folders()).find((s) => s.level !== "ended");
  }

  update() {
    if (Date.now() < this.activityUntil) return; // keep showing the save in progress
    const item = this.item;
    item.backgroundColor = undefined;
    if (!this.client.connected) {
      item.text = "$(circle-slash) Dedev";
      item.tooltip = "Dedev motoru çalışmıyor. Dedev uygulamasını başlat; seçenekler için tıkla.";
      return;
    }
    const s = this.session();
    if (!s) {
      item.text = "$(broadcast) Dedev";
      item.tooltip = "Bu klasörü paylaşmak ya da bir koda katılmak için tıkla.";
      return;
    }
    const people = `${s.peers.length} Kişi`;
    if (s.level === "offline" || s.level === "connecting") {
      item.text = `$(debug-disconnect) Dedev: ${s.code}`;
    } else if (s.level === "conflict") {
      item.text = `$(warning) Dedev: ${s.code} (${people})`;
      item.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
    } else if (s.level === "pending") {
      item.text = `$(git-merge) Dedev: ${s.code} (${people})`;
      item.backgroundColor = new vscode.ThemeColor("statusBarItem.warningBackground");
    } else {
      item.text = `$(broadcast) Dedev: ${s.code} (${people})`;
    }
    const tooltip = new vscode.MarkdownString(
      `**${s.file}**${s.kind === "folder" ? "/" : ""} · ${s.status}\n\n` +
      `Kişiler: ${s.peers.map(capitalize).join(", ")}\n\nSeçenekler için tıkla.`);
    item.tooltip = tooltip;
  }

  /** "$(sync~spin) Melih hesap.py dosyasını kaydetti..." for a moment. */
  activity(author, file) {
    this.item.text = `$(sync~spin) ${capitalize(author)} ${file} dosyasını kaydetti…`;
    this.item.backgroundColor = undefined;
    this.activityUntil = Date.now() + ACTIVITY_MS;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.activityUntil = 0;
      this.update();
    }, ACTIVITY_MS);
  }
}

/** Explorer: [M] badge where somebody works, orange ⇄ for a waiting version, red ! for conflicts. */
class Badges {
  /** @param {import("./model").Model} model */
  constructor(model) {
    this.model = model;
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeFileDecorations = this.emitter.event;
  }

  refresh() {
    this.emitter.fire(undefined);
  }

  /** @param {vscode.Uri} uri */
  provideFileDecoration(uri) {
    if (uri.scheme !== "file") return undefined;
    const info = this.model.file(uri.fsPath);
    if (info && info.conflict) {
      return new vscode.FileDecoration("!", "Dedev: çakışma var, birleştirme ekranında çöz",
                                       new vscode.ThemeColor("list.errorForeground"));
    }
    if (info && (info.pending || info.deleted_by)) {
      const decoration = new vscode.FileDecoration(
        "⇄", info.deleted_by ? `Dedev: ${capitalize(info.deleted_by)} bu dosyayı sildi`
          : `Dedev: ${info.pending.map((p) => capitalize(p.author)).join(", ")} sürümü bekliyor; ` +
            "kaydettiğinde birleştirilecek", new vscode.ThemeColor("list.warningForeground"));
      decoration.propagate = true;
      return decoration;
    }
    const people = this.model.peopleAt(uri.fsPath);
    if (people.length) {
      const first = people[0];
      const names = people.map((p) => capitalize(p.who) + (p.dirty ? " (düzenliyor)" : "")).join(", ");
      return new vscode.FileDecoration(initial(first.who) + (people.length > 1 ? "+" : ""),
                                       `Dedev: ${names} bu dosyada`,
                                       new vscode.ThemeColor(PEOPLE[personIndex(first.who)][1]));
    }
    return undefined;
  }
}

/** The bar on top of a file instead of a pop-up that interrupts the work. */
class Lenses {
  /** @param {import("./model").Model} model */
  constructor(model) {
    this.model = model;
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeCodeLenses = this.emitter.event;
  }

  refresh() {
    this.emitter.fire();
  }

  /** @param {vscode.TextDocument} document */
  provideCodeLenses(document) {
    if (document.uri.scheme !== "file") return [];
    const info = this.model.file(document.uri.fsPath);
    if (!info) return [];
    const file = document.uri.fsPath;
    const top = new vscode.Range(0, 0, 0, 0);
    /** @type {vscode.CodeLens[]} */
    const lenses = [];
    const lens = (title, command, ...args) =>
      lenses.push(new vscode.CodeLens(top, { title, command, arguments: [file, ...args] }));

    if (info.conflict) {
      lens("⚠ Çakışma: aynı satırlar farklı değiştirildi", "dedev.openMergeEditor");
      if (info.merge) lens("Birleştirme Ekranını Aç", "dedev.openMergeEditor");
      return lenses;
    }
    if (info.deleted_by) {
      lens(`🗑 ${capitalize(info.deleted_by)} bu dosyayı sildi`, "dedev.keepDeleted");
      lens("Kopyamı Koru", "dedev.keepDeleted");
      lens("Sil", "dedev.acceptDelete");
      return lenses;
    }
    if (info.pending && info.pending.length) {
      const authors = info.pending.map((p) => p.author);
      const who = authors.map(capitalize).join(", ");
      const side = path.basename(info.pending[0].path);
      if (info.buffer_merged) {
        lens(`✓ ${who} değişiklikleri düzenleyiciye alındı; kaydettiğinde gönderilecek.`,
             "dedev.showIncoming");
      } else {
        lens(`⚡ ${who} yeni bir sürüm kaydetti (${side} hazır). Kaydettiğinde otomatik ` +
             "birleştirilecek.", "dedev.showIncoming");
      }
      lens("Farkları Yan Yana Gör", "dedev.showIncoming");
      if (!info.buffer_merged) lens("Kaydetmeden Şimdi Birleştir", "dedev.mergeNow");
      lens(`${authors.length === 1 ? possessive(authors[0]) : "Gelen"} Sürümünü Yoksay`,
           "dedev.ignoreIncoming");
      return lenses;
    }
    if (info.merged) {
      lens(`↶ Son birleştirmeyi geri al (${capitalize(info.merged.who)}, ${clock(info.merged.time * 1000)})`,
           "dedev.rollback");
    }
    return lenses;
  }
}

module.exports = { Badges, Lenses, Status };
