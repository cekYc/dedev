// @ts-check
"use strict";
/**
 * The engine's state (sessions, waiting versions, who has which file open)
 * indexed by local path, plus small text helpers. No VS Code APIs here.
 */
const path = require("path");

/** Comment syntax per VS Code language id, for the "ghost text" after changed lines. */
const COMMENTS = {
  python: ["#"], ruby: ["#"], shellscript: ["#"], yaml: ["#"], toml: ["#"], perl: ["#"],
  r: ["#"], powershell: ["#"], dockerfile: ["#"], makefile: ["#"], coffeescript: ["#"],
  elixir: ["#"], julia: ["#"], nim: ["#"], cmake: ["#"], properties: ["#"], dotenv: ["#"],
  sql: ["--"], lua: ["--"], haskell: ["--"], ada: ["--"], vb: ["'"], bat: ["REM"],
  latex: ["%"], tex: ["%"], erlang: ["%"], matlab: ["%"],
  clojure: [";"], lisp: [";"], scheme: [";"], ini: [";"],
  html: ["<!--", "-->"], xml: ["<!--", "-->"], markdown: ["<!--", "-->"], vue: ["<!--", "-->"],
  css: ["/*", "*/"], scss: ["//"], less: ["//"], json: ["//"], jsonc: ["//"],
};

/** Colors of the people in a session: [editor color, theme color for the explorer]. */
const PEOPLE = [
  ["#4F9DDE", "charts.blue"], ["#E5A33B", "charts.orange"], ["#9B6FE3", "charts.purple"],
  ["#3FB37F", "charts.green"], ["#E0607E", "charts.red"], ["#C9B23A", "charts.yellow"],
];

/** @param {string} p */
function norm(p) {
  const resolved = path.resolve(p);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

/** Both normalized. @param {string} folder @param {string} p */
function inside(folder, p) {
  return p === folder || p.startsWith(folder.endsWith(path.sep) ? folder : folder + path.sep);
}

/** @param {string} name */
function personIndex(name) {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  return hash % PEOPLE.length;
}

/** "melih" -> "Melih" (Turkish casing: "i" -> "İ"). @param {string} name */
function capitalize(name) {
  return name ? name.charAt(0).toLocaleUpperCase("tr-TR") + name.slice(1) : name;
}

/** Badge letter for the explorer. @param {string} name */
function initial(name) {
  const letter = [...name].find((ch) => /\p{L}|\p{N}/u.test(ch)) || "?";
  return letter.toLocaleUpperCase("tr-TR");
}

/** Turkish genitive of a name: Melih'in, Eray'ın, Ayşe'nin, Umut'un. @param {string} name */
function possessive(name) {
  const lower = name.toLocaleLowerCase("tr-TR");
  const vowels = [...lower].filter((ch) => "aeıioöuü".includes(ch));
  const last = vowels.length ? vowels[vowels.length - 1] : "e";
  const suffix = { a: "ın", ı: "ın", e: "in", i: "in", o: "un", u: "un", ö: "ün", ü: "ün" }[last];
  const endsWithVowel = "aeıioöuü".includes(lower.slice(-1));
  return `${capitalize(name)}'${endsWithVowel ? "n" : ""}${suffix}`;
}

/** @param {string} languageId @param {string} author @param {string} time */
function ghostText(languageId, author, time) {
  const [open, close] = COMMENTS[languageId] || ["//"];
  return `${open} ${author} az önce güncelledi (${time})${close ? " " + close : ""}`;
}

/**
 * What to send friends for a session: the invite (code plus this computer's addresses:
 * local network, Radmin, Tailscale...) when there is one, else the bare code.
 * @param {{code: string, invite?: string}} info
 */
function inviteText(info) {
  return info.invite || info.code;
}

/** @param {number | Date} when */
function clock(when) {
  const date = when instanceof Date ? when : new Date(when);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

/**
 * Keep line markers on their lines while the user edits; markers on edited lines are dropped.
 * Change ranges refer to the text before the edit (like VS Code's contentChanges).
 * @template {{line: number}} T
 * @param {T[]} markers
 * @param {{startLine: number, endLine: number, newLines: number}[]} changes
 * @returns {T[]}
 */
function shiftMarkers(markers, changes) {
  const result = [];
  for (const marker of markers) {
    let delta = 0;
    let edited = false;
    for (const change of changes) {
      if (marker.line >= change.startLine && marker.line <= change.endLine) {
        edited = true;
        break;
      }
      if (change.endLine < marker.line) delta += change.newLines - (change.endLine - change.startLine);
    }
    if (!edited) result.push({ ...marker, line: marker.line + delta });
  }
  return result;
}

class Model {
  constructor() {
    this.clear();
  }

  clear() {
    this.name = "";
    this.code = "";
    /** @type {any[]} */
    this.sessions = [];
    /** @type {Map<string, any>} */
    this.files = new Map();
    /** @type {Map<string, {who: string, dirty: boolean, active: boolean, lines: number[][]}[]>} */
    this.presence = new Map();
  }

  /** @param {any} state */
  update(state) {
    this.name = state.name || "";
    this.code = state.code || "";
    this.sessions = (state.sessions || []).filter((s) => s.path);
    this.files = new Map();
    this.presence = new Map();
    for (const session of this.sessions) {
      if (session.level === "ended") continue;
      for (const [rel, info] of Object.entries(session.files || {})) {
        if (info && info.path) this.files.set(norm(info.path), { ...info, rel, session });
      }
      for (const [who, items] of Object.entries(session.presence || {})) {
        for (const item of items || []) {
          if (!item.path) continue;
          const key = norm(item.path);
          const list = this.presence.get(key) || [];
          list.push({ who, dirty: !!item.dirty, active: !!item.active, lines: item.lines || [] });
          this.presence.set(key, list);
        }
      }
    }
  }

  /** The live session a local file or folder belongs to. @param {string} p */
  sessionFor(p) {
    const key = norm(p);
    return this.sessions.find((s) => s.level !== "ended" &&
      (s.kind === "folder" ? inside(norm(s.path), key) : norm(s.path) === key));
  }

  /** Sessions of a window: inside its folders or containing one of them. @param {string[]} folders */
  sessionsFor(folders) {
    const keys = folders.map(norm);
    return this.sessions.filter((s) => {
      const root = norm(s.path);
      return keys.some((f) => inside(f, root) || (s.kind === "folder" && inside(root, f)));
    });
  }

  /** What is waiting for a file (pending versions, conflict, deletion, last merge). @param {string} p */
  file(p) {
    return this.files.get(norm(p));
  }

  /** Others who have this file open. @param {string} p */
  peopleAt(p) {
    return this.presence.get(norm(p)) || [];
  }
}

module.exports = {
  Model, PEOPLE, capitalize, clock, ghostText, initial, inside, inviteText, norm, personIndex,
  possessive, shiftMarkers,
};
