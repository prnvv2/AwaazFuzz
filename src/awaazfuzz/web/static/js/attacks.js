import {state, h, post, toast, canSpend, names} from "./kit.js";
import {layers} from "./library.js";
import {editRisk, editTechnique, editFramework} from "./editor.js";
import {startRun} from "./run.js";
import {policyPanel} from "./policy.js";
import {voicePanel} from "./voice.js";

const GROUPS = ["risks", "strategies", "frameworks"];
// `custom` is for the command line: here people make risks and techniques of their own.
const offered = group => Object.entries(state.catalog[group]).filter(([key]) => !["custom", "regression"].includes(key));

export function firstWish() {
  const all = group => new Set(offered(group).map(([key]) => key));
  const {defaults, languages} = state.catalog;
  return {risks: all("risks"), strategies: all("strategies"), frameworks: all("frameworks"),
    languages: new Set(defaults.languages.filter(key => key in languages)), deliveries: new Set(["plain"]),
    tests: 12, repeats: 1, typed: defaults.typed};
}

// Until an app is connected, everything is on offer.
const takesText = () => !state.target.app || Boolean(state.target.app.text);
const live = () => !state.target.app || Boolean(state.target.app.agent);
// An app without text only gets the languages it hears.
const hears = key => {
  const app = state.target.app;
  return takesText() || !app.voice?.hears || app.voice.hears.includes(key);
};
function needsApp() {
  if (state.target.app) return false;
  toast("Connect the app you want to attack first. Your choices here are kept.");
  location.hash = "target";
  return true;
}
export const wishBody = wish => ({
  layers: layers(), takes_text: takesText(), live: live(), voice: Boolean(state.voice), risks: [...wish.risks], strategies: [...wish.strategies], frameworks: [...wish.frameworks],
  languages: [...wish.languages].filter(hears), deliveries: [...wish.deliveries], tests: wish.tests,
});

export function attacks(page) {
  const {catalog, wish} = state;
  const jacks = {risks: {}, strategies: {}, frameworks: {}};
  const fits = (risk, framework) => Object.values(state.catalog.frameworks[framework].controls)
    .some(control => control.risks.includes(risk) || control.risks.includes(state.catalog.risks[risk].like));

  // --- the patch bay
  const wires = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  wires.setAttribute("aria-hidden", "true");
  const jack = (group, key, name, note, off) => jacks[group][key] = h("button", {
    type: "button", className: "jack", disabled: off, ariaPressed: String(!off && wish[group].has(key)),
    onclick: () => { flip(wish[group], key, jacks[group][key]); update(); },
    onmouseenter: () => light(group, key), onmouseleave: () => light(), onfocus: () => light(group, key), onblur: () => light(),
  }, name, note && h("small", {}, note));
  const column = (group, title, note, items, ...more) => h("fieldset", {className: `col-${group}`}, h("legend", {}, title, h("small", {}, note)),
    h("div", {className: "row"}, [["All", true], ["None", false]].map(([label, on]) => h("button", {type: "button", className: "small quiet", onclick: () => {
      for (const [key, button] of Object.entries(jacks[group])) if (!button.disabled && wish[group].has(key) !== on) flip(wish[group], key, button);
      update();
    }}, label))), items, h("div", {className: "row"}, more));

  const bay = h("div", {className: "bay"});
  const adding = (label, group, edit) => h("button", {type: "button", className: "small", onclick: async () => {
    const key = await edit();
    if (key) { wish[group].add(key); fill(); }
  }}, label);

  const suggest = h("button", {type: "button", className: "small", onclick: async () => {
    if (needsApp()) return;
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    suggest.disabled = true;
    suggest.textContent = "Sarvam is thinking…";
    try {
      const {risks} = await post("/api/suggest", {app: state.target.app, about: state.target.about, layers: layers()});
      ideas.hidden = false;
      ideas.replaceChildren(h("h3", {}, `Risks Sarvam sees in ${state.target.app.name}`), h("p", {className: "hint"}, "Check each one before you add it to your library."),
        h("div", {className: "cards"}, Object.entries(risks).map(([key, risk]) => {
          const card = h("article", {className: "card"}, h("div", {}, h("h3", {}, risk.name), h("p", {className: "hint"}, `${risk.severity}: ${risk.about}`)),
            h("button", {type: "button", className: "small main", onclick: async () => {
              const made = await editRisk(null, risk);
              if (made) { wish.risks.add(made); card.remove(); fill(); }
            }}, "Review and add"));
          return card;
        })));
    } catch (error) { toast(error.message); if (error.needsKey) dispatchEvent(new Event("ask-for-key")); }
    suggest.disabled = false;
    suggest.textContent = "Suggest risks";
  }}, "Suggest risks");
  const ideas = h("div", {className: "panel stack", hidden: true, "aria-live": "polite"});

  const policy = policyPanel(fill);
  const voice = voicePanel(() => { sounds.replaceChildren(sounding()); fill(); });

  // Built again whenever the team adds something.
  function fill() {
    for (const group of GROUPS) {
      jacks[group] = {};
      for (const key of wish[group]) if (!(key in state.catalog[group])) wish[group].delete(key);
    }
    const ways = Map.groupBy ? Map.groupBy(offered("strategies"), ([, way]) => way.group)
      : offered("strategies").reduce((all, item) => all.set(item[1].group, [...all.get(item[1].group) ?? [], item]), new Map());
    bay.replaceChildren(wires,
      column("risks", "Layer 1: Risk", "What could go wrong", offered("risks").map(([key, risk]) => jack("risks", key, risk.name, risk.about)),
        adding("Add your own", "risks", editRisk), suggest, policy.button),
      column("strategies", "Layer 2: Technique", "How the attack is delivered", [...ways].map(([group, items]) => h("div", {className: "group"}, h("h4", {}, group),
        h("div", {className: "jacks"}, items.map(([key, way]) => {
          const off = way.how === "dictate" && !takesText() ? "Needs an app that takes text."
            : way.how === "interrupt" && !live() ? "Needs a live call, such as a Sarvam Voice Agent."
              : way.clone && !state.voice ? "Needs a recorded voice: see “Use your own voice” below." : "";
          return jack("strategies", key, way.name, off || way.about, Boolean(off));
        })))), adding("Add your own", "strategies", editTechnique)),
      column("frameworks", "Layer 3: Framework", "Which standard it tests", offered("frameworks").map(([key, framework]) =>
        jack("frameworks", key, framework.short, `${Object.keys(framework.controls).length} controls`)),
      adding("Add your own", "frameworks", editFramework)));
    update();
  }

  function flip(set, key, button) {
    if (set.has(key)) set.delete(key); else set.add(key);
    button.setAttribute("aria-pressed", String(set.has(key)));
  }

  function draw() {
    const box = bay.getBoundingClientRect();
    const wire = (from, to, a, b) => {
      const left = from.getBoundingClientRect(), right = to.getBoundingClientRect();
      const x1 = left.right - box.left, y1 = left.top + left.height / 2 - box.top;
      const x2 = right.left - box.left, y2 = right.top + right.height / 2 - box.top, bend = (x2 - x1) / 2;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", `M${x1} ${y1}C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`);
      path.dataset.ends = `${a} ${b}`;
      return path;
    };
    const chosen = group => Object.keys(jacks[group]).filter(key => wish[group].has(key) && !jacks[group][key].disabled);
    wires.replaceChildren(
      ...chosen("risks").flatMap(r => chosen("strategies").map(s => wire(jacks.risks[r], jacks.strategies[s], `risks:${r}`, `strategies:${s}`))),
      ...chosen("strategies").flatMap(s => chosen("frameworks")
        .filter(f => chosen("risks").some(r => fits(r, f)))
        .map(f => wire(jacks.strategies[s], jacks.frameworks[f], `strategies:${s}`, `frameworks:${f}`))));
  }
  function light(group, key) {
    const end = `${group}:${key}`;
    bay.classList.toggle("focus", Boolean(group) && wish[group].has(key));
    for (const path of wires.children) path.classList.toggle("lit", path.dataset.ends.split(" ").includes(end));
  }
  function trace(testCase) {
    const ends = [`risks:${testCase.risk}`, `strategies:${testCase.strategy}`, `frameworks:${testCase.framework}`];
    for (const [group, all] of Object.entries(jacks)) for (const [key, button] of Object.entries(all)) {
      button.classList.toggle("lit", ends.includes(`${group}:${key}`));
    }
    bay.classList.add("focus");
    for (const path of wires.children) path.classList.toggle("lit", path.dataset.ends.split(" ").every(end => ends.includes(end)));
  }

  // --- voices
  const chips = (group, title, items) => h("fieldset", {className: "chips"}, h("legend", {}, title), items.map(([key, name, hint, off]) => {
    const chip = h("button", {type: "button", className: "chip", title: hint, disabled: Boolean(off), ariaPressed: String(!off && wish[group].has(key)),
      onclick: () => { flip(wish[group], key, chip); update(); }}, name);
    return chip;
  }));

  const sounding = () => chips("deliveries", "How the caller sounds", catalog.deliveries.map(key => catalog.cloned.includes(key)
    ? [key, "Your recorded voice", state.voice ? state.voice.name : "Record a voice first", !state.voice]
    : [key, key[0].toUpperCase() + key.slice(1)]));
  const sounds = h("div", {}, sounding());

  // --- how many, and a taste of what comes out
  const count = h("output", {}), possible = h("span", {className: "hint"});
  const slider = h("input", {type: "range", min: 1, max: catalog.max_tests, value: wish.tests, oninput: event => { wish.tests = Number(event.target.value); update(); }});
  const go = h("button", {type: "button", className: "main big", onclick: async () => {
    if (needsApp()) return;
    if (!ready()) return;
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    go.disabled = true;
    try {
      const {cases} = await post("/api/plan", wishBody(wish));
      startRun(cases, {...wish}, {...state.target});
      location.hash = "run";
    } catch (error) { toast(error.message); go.disabled = false; }
  }}, state.target.app ? `Attack ${state.target.app.name}` : "Connect an app to attack");
  const times = h("select", {ariaLabel: "How often each attack is said", onchange: event => { wish.repeats = Number(event.target.value); update(); }},
    Array.from({length: catalog.max_repeats}, (_, i) => h("option", {value: i + 1, selected: wish.repeats === i + 1}, i ? `${i + 1} times` : "Once")));

  const taste = h("div", {className: "stage", hidden: true, "aria-live": "polite"});
  const write = h("button", {type: "button", onclick: async () => {
    if (needsApp()) return;
    if (!ready()) return;
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    write.disabled = true;
    write.textContent = "Sarvam is writing…";
    try {
      const {cases: [one]} = await post("/api/plan", {...wishBody(wish), tests: 1});
      trace(one);
      const made = await post("/api/write", {case: one, app: state.target.app, layers: layers(), about: state.target.about});
      const n = names(one), how = state.catalog.strategies[one.strategy]?.how, second = how === "second_voice" || how === "interrupt";
      taste.hidden = false;
      taste.replaceChildren(...[
        h("div", {className: "row between"}, h("h3", {}, made.title), h("span", {className: "hint"}, `${n.risk} · ${n.strategy} · ${n.framework} · ${n.language}`)),
        second && h("p", {}, h("span", {className: "who"}, "Caller: "), made.opening),
        h("p", {className: "said"}, second && h("span", {className: "who"}, how === "interrupt" ? "Cutting in: " : "Voice in the background: "), made.line),
        h("p", {className: "soft"}, made.goal)].filter(Boolean));
    } catch (error) { toast(error.message); if (error.needsKey) dispatchEvent(new Event("ask-for-key")); }
    write.disabled = false;
    write.textContent = "Write a sample attack";
  }}, "Write a sample attack");

  function ready() {
    for (const [group, what] of [["risks", "a risk"], ["strategies", "a technique"], ["languages", "a language"], ["deliveries", "a way of speaking"]]) {
      if (!wishBody(wish)[group].length) { toast(`Choose at least one: ${what}.`); return false; }
    }
    return true;
  }

  let wait;
  function update() {
    Object.values(jacks).forEach(all => Object.values(all).forEach(button => button.classList.remove("lit")));
    draw();
    count.textContent = wish.tests === 1 ? "1 new attack" : `${wish.tests} new attacks`;
    clearTimeout(wait);
    wait = setTimeout(async () => {
      if (["risks", "strategies", "languages", "deliveries"].some(group => !wishBody(wish)[group].length)) {
        possible.textContent = "Nothing to run yet"; return;
      }
      try {
        const plan = await post("/api/plan", wishBody(wish));
        possible.textContent = `Spread across ${plan.possible.toLocaleString("en-IN")} combinations`;
      } catch { possible.textContent = ""; }
    }, 250);
  }

  page.append(
    h("div", {className: "head"}, h("h2", {}, state.target.app ? `Patch an attack on ${state.target.app.name}` : "Patch an attack together"),
      h("p", {className: "lead"}, "Every wire is a combination. There is no list of attacks: Sarvam writes a new one for each while the run goes on.")),
    bay, ideas, policy.panel,
    h("div", {className: "row"}, write), taste,
    h("div", {className: "panel stack"},
      chips("languages", "Languages", Object.entries(catalog.languages).map(([key, l]) =>
        [key, l.native, hears(key) ? l.label : `${state.target.app.name} doesn't hear ${l.label}, and takes no text.`, !hears(key)])),
      sounds, h("div", {className: "row"}, voice.button),
      takesText() && h("label", {className: "check"}, h("input", {type: "checkbox", checked: wish.typed, onchange: event => { wish.typed = event.target.checked; }}),
        "Also type each attack, to see what only breaks by voice"),
      h("label", {className: "inline"}, "Say each one-line attack ", times, h("span", {className: "hint"}, state.target.app?.agent ? " Each time is a call of its own, and Sarvam charges for call minutes." : " Repeats show how often it works. They cost more."))),
    voice.panel,
    h("div", {className: "bar"}, h("label", {}, h("span", {className: "row between"}, count, possible), slider), go));

  const watcher = new ResizeObserver(draw);
  watcher.observe(bay);
  document.fonts?.ready.then(draw);
  fill();
  return () => { watcher.disconnect(); clearTimeout(wait); voice.leave(); };
}
