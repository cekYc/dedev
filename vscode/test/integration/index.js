// Runs inside VS Code (see run.js): the extension against real Dedev engines.
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vscode = require("vscode");

const work = path.dirname(process.env.DEDEV_ITEST || "");
const steps = [];

function step(name) {
  steps.push(name);
  console.log(`[itest] ✓ ${name}`);
}

function norm(p) {
  const resolved = path.resolve(p);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

function read(p) {
  try {
    return fs.readFileSync(p, "utf8");
  } catch {
    return null;
  }
}

function hostState() {
  try {
    return JSON.parse(fs.readFileSync(path.join(work, "host_state.json"), "utf8"));
  } catch {
    return { presence: {}, guest_states: {} };
  }
}

async function waitFor(what, condition, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (await condition()) return;
    if (Date.now() > deadline) throw new Error(`zaman aşımı: ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}

async function lensTitles(uri) {
  const lenses = await vscode.commands.executeCommand("vscode.executeCodeLensProvider", uri) || [];
  return lenses.map((l) => l.command && l.command.title).filter(Boolean);
}

async function main() {
  const ready = JSON.parse(fs.readFileSync(process.env.DEDEV_ITEST, "utf8"));
  const api = await vscode.extensions.getExtension("dedev.dedev").activate();
  await waitFor("motora bağlanma", () => api.client.connected && api.status.session());
  const session = api.status.session();
  assert.equal(session.kind, "folder");
  await waitFor("durum çubuğu", () => api.status.item.text === `$(broadcast) Dedev: ${ready.code} (2 Kişi)`);
  step(`durum çubuğu: ${api.status.item.text}`);

  const mainPath = path.join(ready.guest_root, "main.py");
  const hostMain = path.join(ready.host_root, "main.py");
  const doc = await vscode.workspace.openTextDocument(mainPath);
  let editor = await vscode.window.showTextDocument(doc);
  editor.selection = new vscode.Selection(2, 0, 2, 0);
  await waitFor("karşı tarafta varlık bilgisi", () =>
    (hostState().presence.eray || []).some((f) => f.p === "main.py" && f.lines.some((r) => r[0] === 2)));
  step("açık dosya ve imleç satırı karşı tarafa ulaştı");

  // 1. Somebody else saves while the file is saved here: reload, pulse, ghost text.
  fs.writeFileSync(hostMain, ready.main.replace("b = 2", "b = 'melih'"));
  await waitFor("dosyanın yeniden yüklenmesi", () => doc.getText().includes("b = 'melih'"));
  await waitFor("satır parlaması", () => api.effects.lastFlash && norm(api.effects.lastFlash.path) === norm(mainPath));
  assert.deepEqual(api.effects.lastFlash.ranges, [[2, 2]]);
  assert.equal((api.effects.ghosts.get(norm(mainPath)) || []).length, 1);
  step("uzak kayıt: dosya yenilendi, değişen satır parladı, hayalet metin eklendi");

  // 2. Unsaved changes here: the incoming version waits in a shadow side file.
  editor = await vscode.window.showTextDocument(doc);
  await editor.edit((b) => b.insert(new vscode.Position(doc.lineCount, 0), "# eray\n"));
  await waitFor("kirli durumun motora ulaşması", () => hostState().guest_states["main.py"] === "dirty");
  fs.writeFileSync(hostMain, read(hostMain).replace("a = 1", "a = 'melih'"));
  await waitFor("bekleyen sürüm", () => (api.model.file(mainPath) || {}).pending);
  assert.ok(fs.existsSync(path.join(ready.guest_root, ".dedev", "gelen", "main_melih.py")));
  assert.ok(!fs.existsSync(path.join(ready.guest_root, "main_melih.py")));
  let titles = await lensTitles(doc.uri);
  assert.ok(titles.includes("Farkları Yan Yana Gör"), titles.join(" | "));
  assert.ok(titles.includes("Kaydetmeden Şimdi Birleştir"), titles.join(" | "));
  assert.ok(titles.includes("Melih'in Sürümünü Yoksay"), titles.join(" | "));
  assert.ok(titles.some((t) => t.startsWith("⚡ Melih yeni bir sürüm kaydetti (main_melih.py hazır)")));
  assert.equal(api.badges.provideFileDecoration(doc.uri).badge, "⇄");
  await waitFor("bekleyen durum çubuğu", () => api.status.item.text.startsWith("$(git-merge)"));
  step(`bekleyen sürüm: ${titles.join(" | ")}`);

  await vscode.commands.executeCommand("dedev.showIncoming", mainPath);
  await waitFor("fark ekranı", () => vscode.window.tabGroups.activeTabGroup.activeTab.input instanceof vscode.TabInputTextDiff);
  await vscode.commands.executeCommand("workbench.action.closeActiveEditor");
  step("farklar yan yana açıldı");

  // 3. "Kaydetmeden Şimdi Birleştir" then save.
  editor = await vscode.window.showTextDocument(doc);
  await vscode.commands.executeCommand("dedev.mergeNow", mainPath);
  assert.equal(doc.getText(), "a = 'melih'\n\nb = 'melih'\n\nc = 3\n# eray\n");
  assert.ok(doc.isDirty);
  await doc.save();
  await waitFor("birleşmiş sürümün karşıya gitmesi", () => read(hostMain) === doc.getText());
  await waitFor("bekleyenin bitmesi", () => !(api.model.file(mainPath) || {}).pending);
  step("düzenleyicide birleştirildi ve kaydedildi");

  // 4. Merge on save, then undo it.
  editor = await vscode.window.showTextDocument(doc);
  await editor.edit((b) => b.insert(new vscode.Position(doc.lineCount, 0), "# eray 2\n"));
  await waitFor("kirli durum", () => hostState().guest_states["main.py"] === "dirty");
  fs.writeFileSync(hostMain, read(hostMain).replace("c = 3", "c = 'melih'"));
  await waitFor("ikinci bekleyen sürüm", () => (api.model.file(mainPath) || {}).pending);
  await doc.save();
  await waitFor("kaydedince otomatik birleştirme", () =>
    doc.getText().includes("c = 'melih'") && doc.getText().includes("# eray 2") && !doc.isDirty);
  await waitFor("geri al çubuğu", async () =>
    (await lensTitles(doc.uri)).some((t) => t.startsWith("↶ Son birleştirmeyi geri al (Melih")));
  await vscode.commands.executeCommand("dedev.rollback", mainPath);
  await waitFor("geri alınması", () => !doc.getText().includes("c = 'melih'") && doc.getText().includes("# eray 2"));
  await waitFor("geri alınan sürümün karşıya gitmesi", () => read(hostMain) === doc.getText());
  step("kaydedince birleşti, 'Birleştirmeyi Geri Al' ile geri alındı");

  // 5. Same line changed on both sides: VS Code's merge editor opens.
  editor = await vscode.window.showTextDocument(doc);
  await editor.edit((b) => b.replace(doc.lineAt(0).range, "a = 'eray'"));
  await waitFor("kirli durum", () => hostState().guest_states["main.py"] === "dirty");
  fs.writeFileSync(hostMain, read(hostMain).replace("a = 'melih'", "a = 'melih 2'"));
  await waitFor("üçüncü bekleyen sürüm", () => (api.model.file(mainPath) || {}).pending);
  await doc.save();
  await waitFor("çakışma", () => (api.model.file(mainPath) || {}).conflict);
  assert.equal(api.badges.provideFileDecoration(doc.uri).badge, "!");
  await waitFor("birleştirme ekranı", () => {
    const tab = vscode.window.tabGroups.activeTabGroup.activeTab;
    return tab && tab.input instanceof vscode.TabInputTextMerge && norm(tab.input.result.fsPath) === norm(mainPath);
  });
  step("çakışmada birleştirme ekranı açıldı");
  await vscode.commands.executeCommand("workbench.action.revertAndCloseActiveEditor");
  const resolved = "a = 'ikimiz'\n\nb = 'melih'\n\nc = 3\n# eray\n# eray 2\n";
  editor = await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(mainPath));
  await editor.edit((b) => b.replace(new vscode.Range(editor.document.positionAt(0),
    editor.document.positionAt(editor.document.getText().length)), resolved));
  await editor.document.save();
  await waitFor("çözümün karşıya gitmesi", () => read(hostMain) === resolved);
  step("çakışma çözüldü ve gönderildi");

  // 6. Where melih works: explorer badge and gutter strip data.
  const utilPath = path.join(ready.guest_root, "pkg", "util.py");
  fs.writeFileSync(path.join(work, "commands", "1.json"), JSON.stringify(
    { op: "presence", files: [{ p: "pkg/util.py", dirty: true, active: true, lines: [[0, 0]] }] }));
  await waitFor("melih'in varlık bilgisi", () => api.model.peopleAt(utilPath).length > 0);
  assert.equal(api.badges.provideFileDecoration(vscode.Uri.file(utilPath)).badge, "M");
  step("melih'in açık dosyası gezginde [M] rozetiyle görünüyor");

  // 7. melih deletes a file that has unsaved changes here: ask, then keep our copy.
  const utilDoc = await vscode.workspace.openTextDocument(utilPath);
  const utilEditor = await vscode.window.showTextDocument(utilDoc);
  await utilEditor.edit((b) => b.insert(new vscode.Position(0, 0), "# eray\n"));
  await waitFor("kirli durum", () => hostState().guest_states["pkg/util.py"] === "dirty");
  fs.unlinkSync(path.join(ready.host_root, "pkg", "util.py"));
  await waitFor("silme sorusu", () => (api.model.file(utilPath) || {}).deleted_by === "melih");
  titles = await lensTitles(utilDoc.uri);
  assert.ok(titles.includes("Kopyamı Koru"), titles.join(" | "));
  await vscode.commands.executeCommand("dedev.keepDeleted", utilPath);
  await waitFor("kopyanın geri gelmesi", () => read(path.join(ready.host_root, "pkg", "util.py")) === "x = 1\n");
  step("silinen dosya: soruldu, kopya korundu ve geri getirildi");

  // 8. Sharing from VS Code puts the full invite on the clipboard (not only the code).
  const invite = `${ready.code}@192.168.1.100:47800,26.12.34.56:47800`;
  api.commands.announce({ file: "proje", code: ready.code, invite });  // the message waits for a click
  await waitFor("davetin panoya yazılması", async () => (await vscode.env.clipboard.readText()) === invite);
  step("VS Code'dan paylaşınca tam davet panoya kopyalandı");

  for (const d of vscode.workspace.textDocuments) {
    if (d.isDirty) {
      await vscode.window.showTextDocument(d);
      await vscode.commands.executeCommand("workbench.action.revertAndCloseActiveEditor");
    }
  }
}

exports.run = async function run() {
  const resultFile = path.join(work, "result.json");
  try {
    await main();
    fs.writeFileSync(resultFile, JSON.stringify({ ok: true, steps }));
  } catch (err) {
    fs.writeFileSync(resultFile, JSON.stringify({ ok: false, steps, error: String(err && err.stack || err) }));
    throw err;
  }
};
