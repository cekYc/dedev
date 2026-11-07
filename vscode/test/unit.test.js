// Unit tests of the parts without VS Code APIs: node --test test/unit.test.js
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const { BridgeClient, bridgeFile } = require("../lib/bridge");
const { Model, capitalize, ghostText, initial, inviteText, possessive, shiftMarkers } = require("../lib/model");

test("bridge.json lives where the engine writes it", () => {
  const win = bridgeFile("", { APPDATA: "C:\\Users\\x\\AppData\\Roaming" }, "win32");
  assert.equal(win, path.join("C:\\Users\\x\\AppData\\Roaming", "Dedev", "bridge.json"));
  const linux = bridgeFile("ikinci", { XDG_CONFIG_HOME: "/home/x/.config" }, "linux");
  assert.equal(linux, path.join("/home/x/.config", "dedev", "ikinci", "bridge.json"));
});

test("Turkish names", () => {
  assert.equal(possessive("melih"), "Melih'in");
  assert.equal(possessive("eray"), "Eray'ın");
  assert.equal(possessive("ayşe"), "Ayşe'nin");
  assert.equal(possessive("umut"), "Umut'un");
  assert.equal(possessive("gül"), "Gül'ün");
  assert.equal(possessive("ali"), "Ali'nin");
  assert.equal(capitalize("ilker"), "İlker");
  assert.equal(initial("_melih"), "M");
  assert.equal(initial("ışık"), "I");
});

test("sharing hands out the full invite, the bare code only without one", () => {
  const invite = "K7QM-2XPA@192.168.1.100:47800,26.12.34.56:47800";
  assert.equal(inviteText({ code: "K7QM-2XPA", invite }), invite);
  assert.equal(inviteText({ code: "K7QM-2XPA", invite: "" }), "K7QM-2XPA"); // a guest's session
  assert.equal(inviteText({ code: "K7QM-2XPA" }), "K7QM-2XPA");
});

test("ghost text uses the language's comments", () => {
  assert.equal(ghostText("python", "melih", "11:58"), "# melih az önce güncelledi (11:58)");
  assert.equal(ghostText("typescript", "melih", "11:58"), "// melih az önce güncelledi (11:58)");
  assert.equal(ghostText("html", "ayşe", "09:05"), "<!-- ayşe az önce güncelledi (09:05) -->");
});

test("markers follow edits and vanish on edited lines", () => {
  const markers = [{ line: 2 }, { line: 10 }, { line: 20 }];
  // two lines inserted at line 5, line 20 edited
  const moved = shiftMarkers(markers, [{ startLine: 5, endLine: 5, newLines: 2 },
                                       { startLine: 20, endLine: 20, newLines: 0 }]);
  assert.deepEqual(moved.map((m) => m.line), [2, 12]);
  // lines 3..6 replaced by one line
  assert.deepEqual(shiftMarkers([{ line: 10 }], [{ startLine: 3, endLine: 6, newLines: 0 }])
    .map((m) => m.line), [7]);
});

test("model indexes the engine state by local path", () => {
  const root = path.resolve(os.tmpdir(), "Proje");
  const file = path.join(root, "pkg", "util.py");
  const model = new Model();
  model.update({
    name: "eray", code: "AAAA-BBBB",
    sessions: [
      { id: 1, kind: "folder", path: root, level: "pending", peers: ["eray", "melih"],
        files: { "pkg/util.py": { path: file, pending: [{ author: "melih", path: "x" }] } },
        presence: { melih: [{ p: "pkg/util.py", path: file, dirty: true, active: true, lines: [[3, 4]] }] } },
      { id: 2, kind: "file", path: path.join(os.tmpdir(), "tek.py"), level: "ended", peers: [], files: {} },
    ],
  });
  const upper = process.platform === "win32" ? file.toUpperCase() : file;
  assert.equal(model.file(upper).rel, "pkg/util.py");
  assert.equal(model.sessionFor(path.join(root, "yeni.py")).id, 1);
  assert.equal(model.sessionFor(path.join(os.tmpdir(), "tek.py")), undefined); // ended
  assert.deepEqual(model.peopleAt(file), [{ who: "melih", dirty: true, active: true, lines: [[3, 4]] }]);
  assert.deepEqual(model.sessionsFor([path.dirname(root)]).map((s) => s.id), [1, 2]);
  assert.deepEqual(model.sessionsFor([path.join(root, "pkg")]).map((s) => s.id), [1]);
});

/** A fake engine speaking the bridge protocol. */
function fakeEngine(dir, token, onMessage) {
  return new Promise((resolve) => {
    const server = net.createServer((socket) => {
      let buffer = "";
      socket.setEncoding("utf8");
      socket.on("data", (chunk) => {
        buffer += chunk;
        let index;
        while ((index = buffer.indexOf("\n")) >= 0) {
          const msg = JSON.parse(buffer.slice(0, index));
          buffer = buffer.slice(index + 1);
          if (msg.t === "hello") {
            if (msg.token !== token) return socket.destroy();
            socket.write(JSON.stringify({ t: "welcome", version: "2.0.0", name: "eray" }) + "\n");
            socket.write(JSON.stringify({ t: "state", name: "eray", code: "X", sessions: [] }) + "\n");
          } else {
            onMessage(msg, socket);
          }
        }
      });
    });
    server.listen(0, "127.0.0.1", () => {
      fs.writeFileSync(path.join(dir, "bridge.json"),
                       JSON.stringify({ port: server.address().port, token }));
      resolve(server);
    });
  });
}

function once(emitter, name) {
  return new Promise((resolve) => emitter.once(name, resolve));
}

test("bridge client: hello, requests, events and reconnecting", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "dedev-bridge-"));
  const seen = [];
  const handler = (msg, socket) => {
    seen.push(msg);
    if (msg.t === "req" && msg.op === "share") {
      socket.write(JSON.stringify({ t: "res", id: msg.id, ok: true, data: { code: "K7QM-2XPA" } }) + "\n");
      // a message split over two writes, with Turkish text
      const event = JSON.stringify({ t: "event", kind: "notify", text: "Çakışma çözüldü" }) + "\n";
      socket.write(event.slice(0, 10));
      setTimeout(() => socket.write(event.slice(10)), 20);
    } else if (msg.t === "req") {
      socket.write(JSON.stringify({ t: "res", id: msg.id, ok: false, error: "olmadı" }) + "\n");
    }
  };
  let server = await fakeEngine(dir, "gizli", handler);
  const client = new BridgeClient({ file: () => path.join(dir, "bridge.json"), app: "Test",
                                    folders: () => ["/proje"], retryMs: 50 });
  const connected = once(client, "connected");
  const state = once(client, "state");
  client.start();
  await connected;
  assert.equal((await state).code, "X");

  const event = once(client, "event");
  assert.deepEqual(await client.request("share", { path: "/proje" }), { code: "K7QM-2XPA" });
  assert.equal((await event).text, "Çakışma çözüldü");
  await assert.rejects(client.request("leave", { id: 1 }), /olmadı/);
  client.send({ t: "editors", files: [] });
  await new Promise((r) => setTimeout(r, 50));
  assert.ok(seen.some((m) => m.t === "editors"));

  // The engine restarts with a new token: the client follows.
  const lost = once(client, "disconnected");
  const closed = new Promise((resolve) => server.close(resolve));
  client.socket.destroy();
  await Promise.all([lost, closed]);
  await assert.rejects(client.request("share", {}), /çalışmıyor/);
  server = await fakeEngine(dir, "yeni", handler);
  await once(client, "connected");
  assert.equal(client.connected, true);

  // Reconnecting twice in a row: the old sockets' close events must not break the new one.
  const again = once(client, "connected");
  client.reconnect();
  client.reconnect();
  await again;
  await new Promise((r) => setTimeout(r, 100));
  assert.equal(client.connected, true);
  assert.deepEqual(await client.request("share", {}), { code: "K7QM-2XPA" });
  client.stop();
  server.close();
});
