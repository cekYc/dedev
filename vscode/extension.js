// @ts-check
"use strict";
/**
 * Dedev for VS Code: the visual side of Dedev's live P2P sessions. The
 * Dedev engine (tray app) does the syncing; this extension reports the exact
 * editor state to it over the local bridge and shows what happens: who is in
 * which file, incoming changes, waiting versions, conflicts and undo.
 */
const path = require("path");
const vscode = require("vscode");
const { BridgeClient, bridgeFile } = require("./lib/bridge");
const { Commands } = require("./lib/commands");
const { Effects } = require("./lib/effects");
const { Model } = require("./lib/model");
const { Reporter } = require("./lib/reporter");
const { Badges, Lenses, Status } = require("./lib/views");

/** @param {vscode.ExtensionContext} context */
function activate(context) {
  const output = vscode.window.createOutputChannel("Dedev");
  const model = new Model();
  const folders = () => (vscode.workspace.workspaceFolders || [])
    .filter((f) => f.uri.scheme === "file").map((f) => f.uri.fsPath);
  const profile = () => String(vscode.workspace.getConfiguration("dedev").get("profile") || "");
  let connectedProfile = profile();
  const client = new BridgeClient({
    file: () => bridgeFile(profile()),
    app: vscode.env.appName,
    folders,
    log: (text) => output.appendLine(text),
  });
  const status = new Status(model, client, folders);
  const badges = new Badges(model);
  const lenses = new Lenses(model);
  const effects = new Effects(model, context.extensionPath);
  const reporter = new Reporter(client);
  const commands = new Commands({ client, model, output, folders });
  commands.register(context);

  const refresh = () => {
    status.update();
    badges.refresh();
    lenses.refresh();
    effects.renderPeople();
  };
  const report = (/** @type {Promise<any>} */ promise) => promise.catch((err) => {
    output.appendLine(String(err && err.message ? err.message : err));
    vscode.window.showErrorMessage(`Dedev: ${err && err.message ? err.message : err}`);
  });

  client.on("connected", (welcome) => {
    output.appendLine(`Dedev motoruna bağlanıldı (sürüm ${welcome.version}).`);
    reporter.send(true);
    status.update();
  });
  client.on("disconnected", () => {
    output.appendLine("Dedev motoruyla bağlantı koptu; yeniden bağlanılacak.");
    model.clear();
    refresh();
  });
  client.on("state", (state) => {
    model.update(state);
    refresh();
  });
  client.on("event", (event) => {
    switch (event.kind) {
      case "activity":
        status.activity(event.author, path.basename(String(event.file || event.path)));
        break;
      case "remote":
        effects.remoteChange(event);
        break;
      case "notify":
        commands.notify(event);
        break;
      case "conflict":
        report(commands.conflict(event));
        break;
      case "ask_delete":
        report(commands.askDelete(event));
        break;
      default:
        break;
    }
  });

  context.subscriptions.push(
    output, status, effects, reporter,
    vscode.window.registerFileDecorationProvider(badges),
    vscode.languages.registerCodeLensProvider({ scheme: "file" }, lenses),
    vscode.workspace.onDidChangeTextDocument((event) => {
      effects.documentChanged(event);
      if (event.document.uri.scheme === "file") reporter.schedule();
    }),
    vscode.workspace.onDidSaveTextDocument((doc) => {
      if (doc.uri.scheme === "file") client.send({ t: "saved", path: doc.uri.fsPath });
      reporter.schedule(50);
    }),
    vscode.workspace.onDidOpenTextDocument(() => reporter.schedule()),
    vscode.workspace.onDidCloseTextDocument(() => reporter.schedule()),
    vscode.window.tabGroups.onDidChangeTabs(() => reporter.schedule()),
    vscode.window.onDidChangeActiveTextEditor(() => reporter.schedule(50)),
    vscode.window.onDidChangeTextEditorSelection(() => reporter.schedule(300)),
    vscode.window.onDidChangeVisibleTextEditors(() => effects.refresh()),
    vscode.workspace.onDidChangeWorkspaceFolders(() => {
      client.send({ t: "folders", folders: folders() });
      status.update();
    }),
    vscode.workspace.onDidChangeConfiguration((event) => {
      // VS Code also reports changes when it rewrites settings.json (migrations): only a
      // different profile means another engine.
      if (event.affectsConfiguration("dedev.profile") && profile() !== connectedProfile) {
        connectedProfile = profile();
        client.reconnect();
      }
      if (event.affectsConfiguration("dedev")) refresh();
    }),
    { dispose: () => client.stop() },
  );
  client.start();
  // Used by the integration tests.
  return { client, model, status, badges, lenses, effects, reporter, commands };
}

function deactivate() {}

module.exports = { activate, deactivate };
