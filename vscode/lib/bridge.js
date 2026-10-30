// @ts-check
"use strict";
/**
 * Connection to the Dedev engine (the tray app) over its local bridge:
 * newline-delimited JSON on 127.0.0.1, see dedev/bridge.py. The engine writes
 * the port and a token to bridge.json; we reconnect whenever it restarts.
 * No VS Code APIs here, so it can be tested with plain Node.
 */
const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");
const { EventEmitter } = require("events");

const REQUEST_TIMEOUT = 10 * 60 * 1000; // joining a big folder can take a while

/** Where the engine writes bridge.json (same folder as dedev.config.app_dir). */
function bridgeFile(profile = "", env = process.env, platform = process.platform) {
  const base = platform === "win32"
    ? path.join(env.APPDATA || path.join(os.homedir(), "AppData", "Roaming"), "Dedev")
    : path.join(env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config"), "dedev");
  return path.join(profile ? path.join(base, profile) : base, "bridge.json");
}

class BridgeClient extends EventEmitter {
  /**
   * @param {{file: () => string, app: string, folders: () => string[], retryMs?: number,
   *          log?: (text: string) => void}} options
   * Events: connected(welcome), disconnected(), state(state), event(event)
   */
  constructor(options) {
    super();
    this.options = options;
    /** @type {net.Socket | null} */
    this.socket = null;
    this.connected = false;
    this.buffer = "";
    /** @type {Map<number, {resolve: (v: any) => void, reject: (e: Error) => void, timer: NodeJS.Timeout}>} */
    this.pending = new Map();
    this.nextId = 1;
    /** @type {NodeJS.Timeout | null} */
    this.timer = null;
    this.stopped = true;
    this.retryMs = options.retryMs || 2000;
    this.lastProblem = "";
  }

  start() {
    this.stopped = false;
    this._connect();
  }

  stop() {
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this._drop();
  }

  /** Try again now (e.g. after the user started the engine or changed the profile). */
  reconnect() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this._drop();
    this._connect();
  }

  /** Forget the current connection; events of its socket are ignored from now on. */
  _drop() {
    const socket = this.socket;
    if (!socket) return;
    this.socket = null;
    socket.destroy();
    this._closed();
  }

  _closed() {
    const was = this.connected;
    this.connected = false;
    this.buffer = "";
    for (const entry of this.pending.values()) {
      clearTimeout(entry.timer);
      entry.reject(new Error("Dedev motoruyla bağlantı koptu."));
    }
    this.pending.clear();
    if (was) this.emit("disconnected");
  }

  /** Logged once per kind of problem, not on every retry. @param {string} text */
  _problem(text) {
    if (text !== this.lastProblem && this.options.log) this.options.log(text);
    this.lastProblem = text;
  }

  _schedule() {
    if (this.stopped || this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this._connect();
    }, this.retryMs);
  }

  _connect() {
    if (this.stopped || this.socket) return;
    const file = this.options.file();
    let info;
    try {
      info = JSON.parse(fs.readFileSync(file, "utf8"));
    } catch {
      this._problem(`Dedev motoru bekleniyor (${file} yok).`);
      this._schedule(); // the engine is not running (yet)
      return;
    }
    const socket = net.connect({ host: "127.0.0.1", port: Number(info.port) });
    this.socket = socket;
    socket.setEncoding("utf8");
    socket.setNoDelay(true);
    // No welcome in time (an engine that hangs, or another program on the port): try again.
    socket.setTimeout(10000, () => socket.destroy());
    socket.on("connect", () => {
      socket.write(JSON.stringify({ t: "hello", token: String(info.token || ""), app: this.options.app,
                                    folders: this.options.folders() }) + "\n");
    });
    socket.on("data", (chunk) => {
      if (this.socket === socket) this._onData(String(chunk));
    });
    socket.on("error", (err) => this._problem(`Dedev motoruna bağlanılamadı: ${err.message}`));
    socket.on("close", () => {
      if (this.socket !== socket) return; // replaced by a newer connection
      this.socket = null;
      this._closed();
      this._schedule();
    });
  }

  /** @param {string} chunk */
  _onData(chunk) {
    this.buffer += chunk;
    let index;
    while ((index = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 1);
      if (!line.trim()) continue;
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        continue;
      }
      this._handle(msg);
    }
  }

  /** @param {any} msg */
  _handle(msg) {
    if (!msg || typeof msg !== "object") return;
    if (msg.t === "welcome") {
      this.connected = true;
      this.lastProblem = "";
      if (this.socket) this.socket.setTimeout(0); // idle is fine once connected
      this.emit("connected", msg);
    } else if (msg.t === "state") {
      this.emit("state", msg);
    } else if (msg.t === "event") {
      this.emit("event", msg);
    } else if (msg.t === "res") {
      const entry = this.pending.get(msg.id);
      if (!entry) return;
      this.pending.delete(msg.id);
      clearTimeout(entry.timer);
      if (msg.ok) entry.resolve(msg.data);
      else entry.reject(new Error(msg.error || "İstek başarısız oldu."));
    }
  }

  /** @param {object} msg */
  _write(msg) {
    if (this.socket && !this.socket.destroyed) this.socket.write(JSON.stringify(msg) + "\n");
  }

  /** Fire and forget (editor state, save hints). @param {object} msg */
  send(msg) {
    if (this.connected) this._write(msg);
  }

  /**
   * @param {string} op
   * @param {object} [fields]
   * @returns {Promise<any>}
   */
  request(op, fields = {}, timeoutMs = REQUEST_TIMEOUT) {
    if (!this.connected) {
      return Promise.reject(new Error("Dedev motoru çalışmıyor. Önce Dedev uygulamasını başlat."));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error("Dedev motoru yanıt vermedi."));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this._write({ ...fields, t: "req", id, op });
    });
  }
}

module.exports = { BridgeClient, bridgeFile };
