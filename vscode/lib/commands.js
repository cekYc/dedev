// @ts-check
"use strict";
/** Commands (share, join, merge, undo, ...) and the handling of the engine's events. */
const fs = require("fs");
const path = require("path");
const childProcess = require("child_process");
const vscode = require("vscode");
const { capitalize, inside, inviteText, norm, possessive } = require("./model");

function config() {
  return vscode.workspace.getConfiguration("dedev");
}

function activeFile() {
  const editor = vscode.window.activeTextEditor;
  return editor && editor.document.uri.scheme === "file" ? editor.document.uri.fsPath : undefined;
}

/** @param {string} p */
function documentFor(p) {
  const key = norm(p);
  return vscode.workspace.textDocuments.find(
    (d) => d.uri.scheme === "file" && norm(d.uri.fsPath) === key);
}

/** @param {string} p */
function isShownHere(p) {
  const key = norm(p);
  return vscode.window.tabGroups.all.some((group) => group.tabs.some((tab) => {
    const input = /** @type {any} */ (tab.input);
    const uri = input && (input.uri || input.modified || input.result);
    return uri && uri.scheme === "file" && norm(uri.fsPath) === key;
  }));
}

/** @param {string} p */
function isEmptyFolder(p) {
  try {
    return fs.readdirSync(p).length === 0;
  } catch {
    return true; // does not exist yet
  }
}

class Commands {
  /**
   * @param {{client: import("./bridge").BridgeClient, model: import("./model").Model,
   *          output: vscode.OutputChannel, folders: () => string[]}} deps
   */
  constructor(deps) {
    this.client = deps.client;
    this.model = deps.model;
    this.output = deps.output;
    this.folders = deps.folders;
  }

  /** @param {vscode.ExtensionContext} context */
  register(context) {
    const commands = {
      "dedev.menu": () => this.menu(),
      "dedev.shareFolder": (/** @type {vscode.Uri} */ uri) => this.shareFolder(uri),
      "dedev.shareFile": (/** @type {vscode.Uri} */ uri) => this.shareFile(uri),
      "dedev.join": () => this.join(),
      "dedev.copyCode": () => this.copyCode(false),
      "dedev.copyInvite": () => this.copyCode(true),
      "dedev.leave": () => this.leave(),
      "dedev.showIncoming": (p) => this.showIncoming(p),
      "dedev.mergeNow": (p) => this.mergeNow(p),
      "dedev.ignoreIncoming": (p) => this.ignoreIncoming(p),
      "dedev.rollback": (p) => this.rollback(p),
      "dedev.openMergeEditor": (p) => this.openMergeEditor(p),
      "dedev.keepDeleted": (p) => this.resolveDelete(p, true),
      "dedev.acceptDelete": (p) => this.resolveDelete(p, false),
      "dedev.reconnect": () => this.client.reconnect(),
      "dedev.startEngine": () => this.startEngine(),
      "dedev.showLog": () => this.output.show(),
    };
    for (const [id, handler] of Object.entries(commands)) {
      context.subscriptions.push(vscode.commands.registerCommand(id, async (...args) => {
        try {
          return await handler(...args);
        } catch (err) {
          const text = err instanceof Error ? err.message : String(err);
          this.output.appendLine(`${id}: ${text}`);
          vscode.window.showErrorMessage(`Dedev: ${text}`);
          return undefined;
        }
      }));
    }
  }

  /** The file a command is about: its argument, else the active editor. @param {any} p */
  target(p) {
    const file = typeof p === "string" ? p : p instanceof vscode.Uri ? p.fsPath : activeFile();
    if (!file) throw new Error("Önce bir dosya aç.");
    return file;
  }

  session() {
    return this.model.sessionsFor(this.folders()).find((s) => s.level !== "ended");
  }

  // ----------------------------------------------------------------- menu

  async menu() {
    /** @type {(vscode.QuickPickItem & {run: () => any})[]} */
    const items = [];
    if (!this.client.connected) {
      items.push({ label: "$(refresh) Yeniden bağlan", description: "Dedev motoru çalışıyorsa",
                   run: () => this.client.reconnect() });
      items.push({ label: "$(play) Motoru başlat", description: config().get("engineCommand") || "dedev.engineCommand ayarı",
                   run: () => this.startEngine() });
    } else {
      const s = this.session();
      if (s) {
        if (s.role === "host" && s.invite) {
          items.push({ label: "$(copy) Daveti kopyala", description: "kod ve adresler: arkadaşlarına bunu gönder",
                       run: () => this.copyCode(true) });
          items.push({ label: `$(symbol-key) Yalnızca kodu kopyala (${s.code})`, run: () => this.copyCode(false) });
        } else {
          items.push({ label: `$(copy) Kodu kopyala (${s.code})`, run: () => this.copyCode(false) });
        }
        if (s.level === "pending") {
          items.push({ label: "$(git-merge) Bekleyenleri şimdi uygula",
                       run: () => this.client.request("apply", { path: s.path }) });
        }
        items.push({ label: s.role === "host" ? "$(debug-stop) Paylaşımı bitir" : "$(sign-out) Oturumdan ayrıl",
                     run: () => this.leave() });
      } else {
        items.push({ label: "$(broadcast) Bu klasörü paylaş", run: () => this.shareFolder() });
        if (activeFile()) items.push({ label: "$(file) Yalnızca bu dosyayı paylaş", run: () => this.shareFile() });
        items.push({ label: "$(plug) Koda katıl…", run: () => this.join() });
      }
    }
    items.push({ label: "$(output) Etkinlik kaydını göster", run: () => this.output.show() });
    const choice = await vscode.window.showQuickPick(items, { placeHolder: "Dedev" });
    if (choice) await choice.run();
  }

  // ------------------------------------------------------------ share/join

  /** @param {vscode.Uri} [uri] */
  async shareFolder(uri) {
    let folder = uri && uri.scheme === "file" ? uri.fsPath : undefined;
    if (!folder) {
      const folders = this.folders();
      if (folders.length === 1) folder = folders[0];
      else if (folders.length > 1) {
        folder = await vscode.window.showQuickPick(folders, { placeHolder: "Hangi klasör paylaşılsın?" });
      } else {
        const picked = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false,
                                                            openLabel: "Paylaş" });
        folder = picked && picked[0].fsPath;
      }
    }
    if (!folder) return undefined;
    const info = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Dedev: klasör okunuyor…" },
      () => this.client.request("share", { path: folder }));
    await this.announce(info);
    return info;
  }

  /** @param {vscode.Uri} [uri] */
  async shareFile(uri) {
    const file = uri && uri.scheme === "file" ? uri.fsPath : activeFile();
    if (!file) throw new Error("Paylaşılacak dosyayı aç.");
    const info = await this.client.request("share", { path: file });
    await this.announce(info);
    return info;
  }

  /** @param {any} info */
  async announce(info) {
    // The invite works where finding the session by its code alone does not (another network).
    const text = inviteText(info);
    await vscode.env.clipboard.writeText(text);
    if (text === info.code) {
      vscode.window.showInformationMessage(
        `Dedev: ${info.file} paylaşılıyor. Kod ${info.code} panoya kopyalandı; arkadaşlarına gönder.`);
      return;
    }
    const choice = await vscode.window.showInformationMessage(
      `Dedev: ${info.file} paylaşılıyor (kod ${info.code}). Davet panoya kopyalandı; ` +
      "arkadaşlarına gönder.", "Yalnızca Kodu Kopyala");
    if (choice) await vscode.env.clipboard.writeText(info.code);
  }

  async join() {
    const invite = await vscode.window.showInputBox({
      title: "Dedev: koda katıl", prompt: "Arkadaşının kodu (farklı ağdaysanız KOD@ip:port)",
      placeHolder: "K7QM-2XPA", ignoreFocusOut: true,
    });
    if (!invite) return undefined;
    const info = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Dedev: oturum aranıyor…" },
      () => this.client.request("join", { invite }));
    let target;
    try {
      target = await this.chooseTarget(info);
    } finally {
      if (!target) await this.client.request("leave", { id: info.id }).catch(() => undefined);
    }
    if (!target) return undefined;
    const joined = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Dedev: ${info.file} indiriliyor…` },
      () => this.client.request("start_join", { id: info.id, path: target }));
    if (!this.folders().some((f) => inside(norm(f), norm(target)))) {
      const open = info.kind === "folder" ? "Klasörü Aç" : "Dosyayı Aç";
      const choice = await vscode.window.showInformationMessage(
        `Dedev: ${info.file} oturumuna katıldın (${target}).`, open);
      if (choice && info.kind === "folder") {
        await vscode.commands.executeCommand("vscode.openFolder", vscode.Uri.file(target));
      } else if (choice) {
        await vscode.window.showTextDocument(vscode.Uri.file(target));
      }
    } else {
      vscode.window.showInformationMessage(`Dedev: ${info.file} oturumuna katıldın.`);
    }
    return joined;
  }

  /** Where the session's folder or file goes on this computer. @param {any} info */
  async chooseTarget(info) {
    const folders = this.folders();
    /** @type {(vscode.QuickPickItem & {path?: string})[]} */
    const items = [];
    for (const folder of folders) {
      items.push({ label: `$(new-folder) ${path.join(folder, info.file)}`, path: path.join(folder, info.file),
                   description: info.kind === "folder" ? "bu çalışma alanında yeni klasör" : "" });
      if (info.kind === "folder") {
        items.push({ label: `$(root-folder) ${folder}`, path: folder,
                     description: "doğrudan bu klasöre (içindekilerle birleştirilir)" });
      }
    }
    items.push({ label: "$(folder-opened) Başka bir yer seç…" });
    const choice = await vscode.window.showQuickPick(items, {
      placeHolder: `Oturumdaki '${info.file}' bu bilgisayarda nereye aktarılsın?`, ignoreFocusOut: true });
    if (!choice) return undefined;
    let target = choice.path;
    if (!target) {
      if (info.kind === "folder") {
        const picked = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false,
                                                            openLabel: "Buraya aktar" });
        target = picked && path.join(picked[0].fsPath, info.file);
      } else {
        const picked = await vscode.window.showSaveDialog({ saveLabel: "Buraya aktar",
          defaultUri: folders[0] ? vscode.Uri.file(path.join(folders[0], info.file)) : undefined });
        target = picked && picked.fsPath;
      }
    }
    if (!target) return undefined;
    const exists = fs.existsSync(target);
    if (exists && (info.kind !== "folder" || !isEmptyFolder(target))) {
      const detail = info.kind === "folder"
        ? "Oturumdaki dosyalar buraya yazılacak; içeriği farklı olanların önceki hâli .dedev/history " +
          "içine yedeklenir. Burada olup oturumda olmayan dosyalar da diğerleriyle paylaşılır."
        : "Oturumdaki içerik bu dosyaya yazılacak; mevcut hâlinin bir yedeği alınır.";
      const ok = await vscode.window.showWarningMessage(`${target} boş değil.`, { modal: true, detail },
                                                        "Devam Et");
      if (!ok) return undefined;
    }
    return target;
  }

  /** @param {boolean} invite */
  async copyCode(invite) {
    const s = this.session();
    if (!s) throw new Error("Bu pencerede bir Dedev oturumu yok.");
    const text = invite && s.invite ? s.invite : s.code;
    await vscode.env.clipboard.writeText(text);
    vscode.window.showInformationMessage(`Dedev: ${text} panoya kopyalandı.`);
  }

  async leave() {
    const s = this.session();
    if (!s) throw new Error("Bu pencerede bir Dedev oturumu yok.");
    if (s.role === "host") {
      const ok = await vscode.window.showWarningMessage(
        `${s.file} paylaşımı herkes için sona erecek.`, { modal: true }, "Paylaşımı Bitir");
      if (!ok) return;
    }
    await this.client.request("leave", { id: s.id });
  }

  // --------------------------------------------------------- waiting versions

  /** Somebody else's waiting version next to the user's file. @param {any} p */
  async showIncoming(p) {
    const file = this.target(p);
    const info = this.model.file(file);
    const pending = info && info.pending && info.pending[0];
    if (!pending) throw new Error("Bu dosya için bekleyen bir sürüm yok.");
    await vscode.commands.executeCommand(
      "vscode.diff", vscode.Uri.file(pending.path), vscode.Uri.file(file),
      `${path.basename(file)}: ${possessive(pending.author)} sürümü ↔ senin sürümün`);
  }

  /** "Kaydetmeden Şimdi Birleştir": merge into the editor's unsaved text. @param {any} p */
  async mergeNow(p) {
    const file = this.target(p);
    const doc = documentFor(file);
    if (!doc || !doc.isDirty) {
      await this.client.request("apply", { path: file });
      return;
    }
    const version = doc.version;
    const result = await this.client.request("merge_buffer", { path: file, text: doc.getText() });
    if (doc.version !== version) throw new Error("Sen yazarken birleştirilemedi; tekrar dene.");
    if (result.changed) {
      const edit = new vscode.WorkspaceEdit();
      edit.replace(doc.uri, new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length)),
                   result.text);
      await vscode.workspace.applyEdit(edit);
    }
    if (result.conflicts) {
      vscode.window.showWarningMessage(`Dedev: ${result.conflicts} yerde aynı satırlar farklı ` +
        "değiştirilmiş; işaretli yerleri düzenleyip kaydet.");
    } else {
      vscode.window.showInformationMessage("Dedev: gelen değişiklikler düzenleyiciye alındı; " +
                                           "kaydettiğinde herkese gönderilecek.");
    }
  }

  /** @param {any} p */
  async ignoreIncoming(p) {
    const file = this.target(p);
    const info = this.model.file(file);
    const who = info && info.pending ? info.pending.map((x) => capitalize(x.author)).join(", ") : "Gelen";
    const ok = await vscode.window.showWarningMessage(
      `${who} sürümü yok sayılsın mı?`,
      { modal: true, detail: "Senin kayıtlı sürümün herkese gönderilir; diğer sürümün bir kopyası " +
                             ".dedev/history içinde kalır." }, "Yok Say");
    if (ok) await this.client.request("ignore", { path: file });
  }

  /** "Birleştirmeyi Geri Al". @param {any} p */
  async rollback(p) {
    const file = this.target(p);
    await this.client.request("rollback", { path: file });
  }

  /** @param {any} p @param {boolean} keep */
  async resolveDelete(p, keep) {
    await this.client.request("resolve_delete", { path: this.target(p), keep });
  }

  /** VS Code's three-way merge editor for a conflict. @param {any} p @param {any} [merge] */
  async openMergeEditor(p, merge) {
    const file = this.target(p);
    const inputs = merge || (this.model.file(file) || {}).merge;
    if (!inputs) {
      throw new Error("Bu dosyada birleştirme ekranında açılacak bir çakışma yok; işaretli yerleri " +
                      "düzenleyip kaydet.");
    }
    const output = vscode.Uri.file(file);
    // The engine has just written the conflict into the file: let VS Code reload it first,
    // otherwise saving the merge result would clash with the newer file on disk.
    const doc = documentFor(file);
    for (let i = 0; doc && !doc.isDirty && !doc.getText().includes("<<<<<<<") && i < 40; i++) {
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    try {
      await vscode.commands.executeCommand("_open.mergeEditor", {
        base: vscode.Uri.file(inputs.base),
        input1: { uri: vscode.Uri.file(inputs.ours), title: "Senin sürümün",
                  description: inputs.ours_label, detail: "kaydettiğin" },
        input2: { uri: vscode.Uri.file(inputs.theirs), title: `${possessive(inputs.theirs_label)} sürümü`,
                  description: inputs.theirs_label, detail: "gelen" },
        output,
      });
    } catch (err) { // an older VS Code without the merge editor
      this.output.appendLine(`Birleştirme ekranı açılamadı: ${err}`);
      await vscode.commands.executeCommand("vscode.diff", vscode.Uri.file(inputs.theirs), output,
                                           `${path.basename(file)}: gelen ↔ senin`);
    }
  }

  startEngine() {
    const command = String(config().get("engineCommand") || "").trim();
    if (!command) {
      vscode.window.showInformationMessage(
        "Dedev: motoru başlatmak için Dedev uygulamasını aç ya da dedev.engineCommand ayarına " +
        "komutunu yaz (ör. C:\\Araclar\\Dedev.exe --gizli).");
      return;
    }
    const child = childProcess.spawn(command, { shell: true, detached: true, stdio: "ignore" });
    child.unref();
    setTimeout(() => this.client.reconnect(), 1500);
  }

  // ------------------------------------------------------------ engine events

  /** @param {any} event */
  notify(event) {
    this.output.appendLine(`${event.title}: ${event.text}`);
    if (!config().get("notifications", true)) return;
    const text = `Dedev: ${event.text}`;
    switch (event.kind_of) {
      case "side": // the CodeLens bar on top of the file says it without interrupting
      case "conflict": // the merge editor opens instead (see conflict)
        return;
      case "merged":
        vscode.window.showInformationMessage(text, "Birleştirmeyi Geri Al").then(
          (choice) => choice && this.rollback(event.path).catch((e) => vscode.window.showErrorMessage(`Dedev: ${e.message}`)));
        return;
      case "markers":
        vscode.window.showWarningMessage(text, "Birleştirme Ekranını Aç").then(
          (choice) => choice && this.openMergeEditor(event.path).catch((e) => vscode.window.showErrorMessage(`Dedev: ${e.message}`)));
        return;
      default:
        vscode.window.showInformationMessage(text);
    }
  }

  /** @param {any} event */
  async conflict(event) {
    this.output.appendLine(`Çakışma: ${event.file}`);
    if (config().get("autoOpenMergeEditor", true) && isShownHere(event.path)) {
      await this.openMergeEditor(event.path, event.merge);
      return;
    }
    const choice = await vscode.window.showWarningMessage(
      `Dedev: ${event.file}: aynı satırlar farklı değiştirildi.`, "Birleştirme Ekranını Aç");
    if (choice) await this.openMergeEditor(event.path, event.merge);
  }

  /** "Melih bu dosyayı sildi, kendi kopyanı korumak istiyor musun?" @param {any} event */
  async askDelete(event) {
    const keep = "Kopyamı Koru";
    const choice = await vscode.window.showWarningMessage(
      `Dedev: ${capitalize(event.author)} ${event.file} dosyasını sildi. Kendi kopyanı korumak ` +
      "istiyor musun?", keep, "Sil");
    if (choice) await this.resolveDelete(event.path, choice === keep);
  }
}

module.exports = { Commands };
