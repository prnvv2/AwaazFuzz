import {state, h, get, toast} from "./kit.js";
import {quiet} from "./audio.js";
import {home} from "./home.js";
import {target} from "./target.js";
import {attacks, firstWish} from "./attacks.js";
import {running} from "./run.js";
import {report} from "./report.js";

const PAGES = {home, target, attacks, run: running, report};
const view = document.getElementById("view");
let leave = null;

function show() {
  const name = location.hash.slice(1) in PAGES ? location.hash.slice(1) : "home";
  leave?.();
  quiet();
  const section = h("section");
  leave = PAGES[name](section) ?? null;
  view.replaceChildren(section);
  for (const link of document.querySelectorAll(".top nav a")) {
    if (link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
}

const dialog = document.getElementById("key-dialog"), form = dialog.querySelector("form");
export function askForKey() {
  const {has_key, needs_code} = state.catalog;
  document.getElementById("code-field").hidden = !needs_code;
  document.getElementById("key-note").textContent = needs_code
    ? "Enter the access code to use this site's key, or bring your own."
    : has_key ? "This site already has a key, so you can start right away. Add your own to go past its hourly limit."
      : "Tests use Sarvam to write, speak, hear and judge. Add a key to run them. The recorded run works without one.";
  form.key.value = sessionStorage.getItem("sarvamKey") ?? "";
  form.code.value = sessionStorage.getItem("accessCode") ?? "";
  dialog.showModal();
}
dialog.addEventListener("close", () => {
  if (dialog.returnValue !== "save") return;
  for (const [name, value] of [["sarvamKey", form.key.value.trim()], ["accessCode", form.code.value.trim()]]) {
    if (value) sessionStorage.setItem(name, value); else sessionStorage.removeItem(name);
  }
  toast("Saved for this tab.");
});
document.getElementById("key").addEventListener("click", askForKey);
addEventListener("ask-for-key", askForKey);

try {
  state.catalog = await get("/api/catalog");
  state.wish = firstWish();
  addEventListener("hashchange", show);
  show();
} catch (error) {
  view.replaceChildren(h("p", {className: "loading"}, `AwaazFuzz didn't load. ${error.message} Refresh to try again.`));
}
