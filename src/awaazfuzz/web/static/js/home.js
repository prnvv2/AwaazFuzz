import {state, h, toast} from "./kit.js";
import {library} from "./library.js";
import {editApp} from "./target.js";
import {history, openSaved, openShared, openSample} from "./report.js";

const VOICE = ["voice", "आवाज़", "குரல்", "గొంతు", "কণ্ঠ", "અવાજ", "ಧ್ವನಿ", "ശബ്ദം", "ਆਵਾਜ਼", "ସ୍ୱର"];
const STEPS = [
  ["Connect your agent", "Any voice or chat app with a web address. Test the connection and click its reply."],
  ["Say what must never happen", "Plant test secrets, forbid actions, and let Sarvam suggest risks for your app."],
  ["Attack it", "Every attack is written new, spoken by Bulbul and judged by Prism."],
  ["Fix and retest", "Replay exactly what broke, by hand or in your build."],
];

const LAYERS = [
  ["risks", "Layer 1: Risk", "What could go wrong"],
  ["strategies", "Layer 2: Technique", "How the attack is delivered"],
  ["frameworks", "Layer 3: Framework", "Which standard it tests"],
];

export function home(page) {
  const word = h("span", {className: "script"}, VOICE[0]);
  const {catalog} = state, count = group => Object.keys(catalog[group]).filter(k => !["custom", "regression"].includes(k)).length;
  const apps = Object.entries(library.items.targets);
  const recent = library.shared ? library.runs.slice(0, 5).map(run => ({...run, open: () => openShared(run.name)}))
    : history().slice(0, 5).map((run, i) => ({name: i, target: run.target, when: run.name, score: run.score, tests: run.results.length, open: () => openSaved(i)}));
  const day = when => /^\d{4}-/.test(when) ? new Date(when).toLocaleString("en-IN", {dateStyle: "medium", timeStyle: "short"}) : when;

  const stage = h("div", {className: "stage"}, recent.length
    ? [h("h3", {}, "Latest runs"), h("div", {className: "runs"}, recent.map(run => h("button", {type: "button", onclick: async () => {
      try { await run.open(); location.hash = "report"; } catch (error) { toast(error.message); }
    }}, h("b", {className: "grade"}, run.score ?? "–"), h("span", {}, h("strong", {}, run.target), h("small", {}, `${day(run.when)}, ${run.tests} tests`)))))]
    : h("ol", {className: "steps"}, STEPS.map(([title, note]) => h("li", {}, h("b", {}, title), h("span", {className: "soft"}, note)))));

  page.append(
    h("div", {className: "hero"},
      h("div", {},
        h("h1", {}, "Attack your voice agent by ", word),
        h("p", {className: "lead"}, `AwaazFuzz calls your app the way a fraudster would: out loud, in ${count("languages")} Indian languages, with noise, emotion and other people talking. Find what breaks before your customers do.`),
        h("div", {className: "row"},
          h("a", {className: "button main big", href: "#target"}, apps.length ? "Start an attack" : "Connect your agent"),
          h("button", {type: "button", className: "big", onclick: async () => {
            try { await openSample(); location.hash = "report"; } catch (error) { toast(error.message); }
          }}, "Hear a real report"),
          h("a", {className: "button big", href: "#library"}, "Open the library"))),
      stage),
    h("div", {className: "stack"},
      h("div", {className: "row between"}, h("div", {className: "head"}, h("h2", {}, "Three layers make every attack"),
        h("p", {className: "soft"}, "Pick from each layer, or add your own. Sarvam writes a new attack for every combination.")),
      h("a", {className: "button", href: "#attacks"}, "Choose your layers")),
      h("div", {className: "layers"}, LAYERS.map(([group, title, note]) => h("article", {className: "panel stack"},
        h("div", {}, h("h3", {}, `${title} (${count(group)})`), h("p", {className: "hint"}, note)),
        h("ul", {}, Object.entries(catalog[group]).filter(([key]) => !["custom", "regression"].includes(key))
          .map(([, item]) => h("li", {title: item.about ?? item.name}, item.short ?? item.name))))))),
    apps.length ? h("div", {className: "stack"}, h("h2", {}, "Your apps"), h("div", {className: "cards"}, apps.map(([key, app]) =>
      h("article", {className: "card"}, h("div", {}, h("h3", {}, app.name), h("p", {className: "hint"}, app.about || "")),
        h("button", {type: "button", className: "small main", onclick: () => { editApp(key); location.hash = state.target.missing.length ? "target" : "attacks"; }}, "Attack"))))) : "");

  let turn = 0;
  const swap = setInterval(() => {
    word.textContent = VOICE[++turn % VOICE.length];
    word.classList.remove("swap");
    void word.offsetWidth;
    word.classList.add("swap");
  }, 2200);
  return () => clearInterval(swap);
}
