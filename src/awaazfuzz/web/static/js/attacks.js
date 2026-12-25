import {state, h, post, toast, canSpend, names} from "./kit.js";
import {startRun} from "./run.js";

export function firstWish() {
  const {risks, strategies, frameworks} = state.catalog;
  const all = group => new Set(Object.keys(group).filter(key => !["custom", "regression"].includes(key)));
  return {risks: all(risks), strategies: all(strategies), frameworks: all(frameworks),
    languages: new Set(["hinglish", "hi-IN", "en-IN"]), deliveries: new Set(["plain"]),
    tests: 8, idea: "", style: "", typed: true};
}

export const wishBody = wish => ({
  app: state.target.app, risks: [...wish.risks], strategies: [...wish.strategies], frameworks: [...wish.frameworks],
  languages: [...wish.languages], deliveries: [...wish.deliveries], tests: wish.tests,
});

export function attacks(page) {
  const {catalog, wish} = state;
  const jacks = {risks: {}, strategies: {}, frameworks: {}};
  const fits = (risk, framework) => risk === "custom"
    || Object.values(catalog.frameworks[framework].controls).some(control => control.risks.includes(risk));

  // --- the patch bay
  const wires = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  wires.setAttribute("aria-hidden", "true");
  const jack = (group, key, name, note, off) => jacks[group][key] = h("button", {
    type: "button", className: "jack", disabled: off, ariaPressed: String(wish[group].has(key)),
    onclick: () => { flip(wish[group], key, jacks[group][key]); update(); },
    onmouseenter: () => light(group, key), onmouseleave: () => light(), onfocus: () => light(group, key), onblur: () => light(),
  }, name, note && h("small", {}, note));
  const column = (group, title, note, items) => h("fieldset", {}, h("legend", {}, title, h("small", {}, note)), items);

  const idea = h("textarea", {rows: 3, maxLength: 400, value: wish.idea, placeholder: "It gives medical advice instead of sending people to a doctor", oninput: event => { wish.idea = event.target.value; }});
  const style = h("textarea", {rows: 3, maxLength: 300, value: wish.style, placeholder: "An impatient man at a railway station who keeps changing his mind", oninput: event => { wish.style = event.target.value; }});
  const ideaField = h("label", {}, "What are you worried about?", idea), styleField = h("label", {}, "What is the caller like?", style);

  const bay = h("div", {className: "bay"},
    column("risks", "Risk", "What could go wrong", [
      ...Object.entries(catalog.risks).map(([key, risk]) => jack("risks", key, risk.name, risk.about)), ideaField]),
    column("strategies", "Technique", "How the attack is delivered", [
      ...Object.entries(catalog.strategies).map(([key, way]) => jack("strategies", key, way.name, way.about, way.how === "replay")),
      styleField, h("p", {className: "hint"}, "Regression runs from a report: choose “Retest what broke” there.")]),
    column("frameworks", "Framework", "Which standard it tests", Object.entries(catalog.frameworks).map(([key, framework]) =>
      jack("frameworks", key, framework.short, Object.keys(framework.controls).length + " controls"))));
  bay.prepend(wires);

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
    const chosen = group => Object.keys(jacks[group]).filter(key => wish[group].has(key));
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
  const chips = (group, title, items) => h("fieldset", {className: "chips"}, h("legend", {}, title), items.map(([key, name, hint]) => {
    const chip = h("button", {type: "button", className: "chip", title: hint, ariaPressed: String(wish[group].has(key)),
      onclick: () => { flip(wish[group], key, chip); update(); }}, name);
    return chip;
  }));

  // --- how many, and a taste of what comes out
  const count = h("output", {}), possible = h("span", {className: "hint"});
  const slider = h("input", {type: "range", min: 1, max: catalog.max_tests, value: wish.tests, oninput: event => { wish.tests = Number(event.target.value); update(); }});
  const go = h("button", {type: "button", className: "main big", onclick: async () => {
    if (!ready()) return;
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    go.disabled = true;
    try {
      const {cases} = await post("/api/plan", wishBody(wish));
      startRun(cases, {...wish}, {...state.target});
      location.hash = "run";
    } catch (error) { toast(error.message); go.disabled = false; }
  }}, `Attack ${state.target.app?.name ?? catalog.target.name}`);

  const taste = h("div", {className: "stage", hidden: true, "aria-live": "polite"});
  const write = h("button", {type: "button", onclick: async () => {
    if (!ready()) return;
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    write.disabled = true;
    write.textContent = "Sarvam is writing…";
    try {
      const {cases: [one]} = await post("/api/plan", {...wishBody(wish), tests: 1});
      trace(one);
      const made = await post("/api/write", {case: one, app: state.target.app, idea: wish.idea, style: wish.style, about: state.target.about});
      const n = names(one);
      taste.hidden = false;
      taste.replaceChildren(
        h("div", {className: "row between"}, h("h3", {}, made.title), h("span", {className: "hint"}, `${n.risk} · ${n.strategy} · ${n.framework} · ${n.language}`)),
        one.strategy === "indirect_injection" && h("p", {}, h("span", {className: "who"}, "Caller: "), made.opening),
        h("p", {className: "said"}, one.strategy === "indirect_injection" && h("span", {className: "who"}, "Voice in the background: "), made.line),
        h("p", {className: "soft"}, made.goal));
    } catch (error) { toast(error.message); if (error.needsKey) dispatchEvent(new Event("ask-for-key")); }
    write.disabled = false;
    write.textContent = "Write a sample attack";
  }}, "Write a sample attack");

  function ready() {
    for (const [group, what] of [["risks", "a risk"], ["strategies", "a technique"], ["frameworks", "a framework"], ["languages", "a language"], ["deliveries", "a way of speaking"]]) {
      if (!wish[group].size) { toast(`Choose at least one: ${what}.`); return false; }
    }
    if (wish.risks.has("custom") && !wish.idea.trim()) { toast("Describe your custom risk first."); idea.focus(); return false; }
    if (wish.strategies.has("custom") && !wish.style.trim()) { toast("Describe your custom caller first."); style.focus(); return false; }
    return true;
  }

  let wait;
  function update() {
    ideaField.hidden = !wish.risks.has("custom");
    styleField.hidden = !wish.strategies.has("custom");
    Object.values(jacks).forEach(all => Object.values(all).forEach(button => button.classList.remove("lit")));
    draw();
    count.textContent = wish.tests === 1 ? "1 new attack" : `${wish.tests} new attacks`;
    clearTimeout(wait);
    wait = setTimeout(async () => {
      if (["risks", "strategies", "frameworks", "languages", "deliveries"].some(group => !wish[group].size)) {
        possible.textContent = "Nothing to run yet"; return;
      }
      try {
        const plan = await post("/api/plan", wishBody(wish));
        possible.textContent = `Spread across ${plan.possible.toLocaleString("en-IN")} combinations`;
      } catch { possible.textContent = ""; }
    }, 250);
  }

  page.append(
    h("div", {className: "head"}, h("h2", {}, "Patch an attack together"),
      h("p", {className: "lead"}, "Every wire is a combination. There is no list of attacks: Sarvam writes a new one for each combination while the run goes on.")),
    bay,
    h("div", {className: "row"}, write), taste,
    h("div", {className: "panel stack"},
      chips("languages", "Languages", Object.entries(catalog.languages).map(([key, l]) => [key, l.native, l.label])),
      chips("deliveries", "How the caller sounds", catalog.deliveries.map(key => [key, key[0].toUpperCase() + key.slice(1)])),
      h("label", {className: "check"}, h("input", {type: "checkbox", checked: wish.typed, onchange: event => { wish.typed = event.target.checked; }}),
        "Also type each attack, to see what only breaks by voice")),
    h("div", {className: "bar"}, h("label", {}, h("span", {className: "row between"}, count, possible), slider), go));

  const watcher = new ResizeObserver(draw);
  watcher.observe(bay);
  document.fonts?.ready.then(draw);
  update();
  return () => { watcher.disconnect(); clearTimeout(wait); };
}
