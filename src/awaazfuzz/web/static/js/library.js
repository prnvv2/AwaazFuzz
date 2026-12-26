// What a team adds for itself: apps, risks, techniques and frameworks. Kept with the team
// when the site has a shared library, and otherwise in this browser.
import {state, get, send, toast} from "./kit.js";

const HERE = "awaazfuzz-library";
export const KINDS = ["targets", "risks", "strategies", "frameworks"];
const empty = () => Object.fromEntries(KINDS.map(kind => [kind, {}]));

export const library = {items: empty(), runs: [], shared: false, locked: false};

export function keyFor(name, taken = {}) {
  let key = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
  // Names in other scripts have no letters left, so they get a short code instead.
  key ||= "item_" + [...name].reduce((sum, c) => (sum * 31 + c.codePointAt(0)) >>> 0, 7).toString(36);
  let unique = key;
  for (let i = 2; unique in taken; i++) unique = `${key}_${i}`;
  return unique;
}

export async function loadLibrary() {
  Object.assign(library, {items: empty(), runs: [], shared: false, locked: false});
  if (state.base.team) {
    try {
      const {runs, ...items} = await get("/api/team");
      Object.assign(library, {items: {...empty(), ...items}, runs, shared: true});
    } catch (error) {
      if (error.needsKey) library.locked = true; else toast(error.message);
    }
  }
  if (!library.shared) {
    try { Object.assign(library.items, JSON.parse(localStorage.getItem(HERE)) ?? {}); } catch { /* start empty */ }
  }
  merge();
}

// The catalog everything else reads: the built-in layers with the team's own on top.
function merge() {
  const {base} = state, {items} = library;
  state.catalog = {...base};
  for (const kind of ["risks", "strategies", "frameworks"]) state.catalog[kind] = {...base[kind], ...items[kind]};
}

function keepHere() {
  try { localStorage.setItem(HERE, JSON.stringify(library.items)); }
  catch { throw new Error("This browser has no room left to save it."); }
}

export async function saveItem(kind, key, value) {
  if (kind === "targets") {
    keepHeaders(key, value.headers ?? {});
    value = {...value, headers: Object.fromEntries(Object.keys(value.headers ?? {}).map(name => [name, blank(key, name)]))};
  }
  if (library.shared) value = await send("PUT", `/api/team/${kind}/${key}`, value);
  library.items[kind][key] = value;
  if (!library.shared) keepHere();
  merge();
}

export async function removeItem(kind, key) {
  if (library.shared) await send("DELETE", `/api/team/${kind}/${key}`);
  delete library.items[kind][key];
  if (!library.shared) keepHere();
  merge();
  if (kind === "targets") {
    sessionStorage.removeItem(`headers:${key}`);
    if (state.target.key === key) state.target = {key: null, app: null, about: "", found: null};
  } else state.wish?.[kind].delete(key);
}

export const layers = () => ({
  risks: library.items.risks, strategies: library.items.strategies, frameworks: library.items.frameworks,
});

// --- login keys never leave this tab, except to go along with a test

const blank = (key, header) => "${" + `${key}_${header}`.replace(/\W+/g, "_").toUpperCase() + "}";
const keepHeaders = (key, headers) => sessionStorage.setItem(`headers:${key}`, JSON.stringify(headers));
export function headersOf(key) {
  const names = library.items.targets[key]?.headers ?? {};
  let typed = {};
  try { typed = JSON.parse(sessionStorage.getItem(`headers:${key}`)) ?? {}; } catch { /* ask again */ }
  return Object.fromEntries(Object.keys(names).map(name => [name, /^\$\{\w+\}$/.test(typed[name] ?? "") ? "" : typed[name] ?? ""]));
}

export function openTarget(key) {
  const app = {...library.items.targets[key], headers: headersOf(key)};
  const missing = Object.keys(app.headers).filter(name => !app.headers[name]);
  state.target = {key, app, about: "", found: null, missing};
}

// --- moving a library between teams, or to the command line

export function exportLibrary() {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(library.items, null, 2)], {type: "application/json"}));
  link.download = "awaazfuzz-library.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export async function importLibrary(file) {
  let data;
  try { data = JSON.parse(await file.text()); } catch { throw new Error("That file isn't JSON."); }
  // Risks first: techniques don't mind, but frameworks point at them.
  const found = ["risks", "strategies", "frameworks", "targets"].flatMap(kind =>
    Object.entries(data?.[kind] ?? {}).map(([key, value]) => [kind, key, value]));
  if (!found.length) throw new Error("There is nothing for the library in that file.");
  for (const [kind, key, value] of found) {
    if (!/^[a-z0-9][a-z0-9_]{0,59}$/.test(key) || typeof value?.name !== "string") throw new Error(`"${key}" can't be imported.`);
    await saveItem(kind, key, value);
  }
  return found.length;
}
