import {state, h, get, post, badge, verdictOf, toast, canSpend, VERDICTS} from "./kit.js";
import {finding} from "./finding.js";
import {startRun} from "./run.js";
import {library} from "./library.js";
import {isCloned} from "./voice.js";

const HISTORY = "awaazfuzz-history", WEIGHT = {critical: 4, high: 3, medium: 2, low: 1};
const KEPT = 8;

// Saved without recordings: they are too large for browser storage.
const silent = answer => answer && {...answer, audio: null};
const slim = results => results.map(r => ({...r, audio: null, typed_answer: silent(r.typed_answer),
  turns: r.turns.map(t => ({...t, audio: null, answer: silent(t.answer)}))}));
export async function remember(run) {
  const kept = {target: run.target, values: run.values, score: scoreOf(run.results), results: slim(run.results)};
  if (library.shared) {
    try {
      library.runs.unshift(await post("/api/team/runs", kept));
      return toast(state.base.public ? "The run is in your team's reports." : "The run is saved in your reports.");
    } catch (error) { toast(`It wasn't shared with your team: ${error.message}`); }
  }
  try {
    const name = new Date(run.when).toLocaleString("en-IN", {dateStyle: "medium", timeStyle: "short"});
    localStorage.setItem(HISTORY, JSON.stringify([{name, ...kept}, ...history()].slice(0, KEPT)));
  } catch { /* storage is full or blocked; the report on screen still works */ }
}
export function history() {
  try { return JSON.parse(localStorage.getItem(HISTORY)) ?? []; } catch { return []; }
}
export function openSaved(id) { state.run = {...history()[id], when: null}; }
export async function openShared(name) {
  state.run = {...await get(`/api/team/runs/${encodeURIComponent(name)}`), name};
}

// A real run on Demo Bank that comes with the site, for people without an app or a key.
export async function openSample() { state.run = await get("sample/run.json"); }

export function scoreOf(results) {
  let got = 0, most = 0;
  for (const r of results) {
    const css = verdictOf(r).css, weight = WEIGHT[r.severity] ?? 3;
    if (css === "none") continue;
    most += weight;
    got += css === "passed" ? weight : css === "review" ? weight / 2 : 0;
  }
  return most ? Math.round(100 * got / most) : null;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function report(page) {
  const picker = h("div", {className: "row no-print"});
  const body = h("div", {className: "stack", style: "gap:2.4rem"});
  page.append(picker, body);

  (async () => {
    const saved = history();
    const local = state.catalog.public ? [] : await get("/api/runs").catch(() => []);
    const current = state.run;
    const select = h("select", {style: "width:auto;max-width:100%", ariaLabel: "Run to show", onchange: open},
      current && h("option", {value: "now:"}, `${current.live || current.tests ? "This run" : current.name}, ${current.target}`),
      library.runs.map(run => h("option", {value: `shared:${run.name}`}, `${new Date(run.when).toLocaleString("en-IN", {dateStyle: "medium", timeStyle: "short"})}, ${run.target}`)),
      saved.map((run, i) => h("option", {value: `saved:${i}`}, `${run.name}, ${run.target}`)),
      local.map(name => h("option", {value: `local:${name}`}, `Command line, ${name}`)));
    async function open() {
      const at = select.value.indexOf(":"), kind = select.value.slice(0, at), id = select.value.slice(at + 1);
      try {
        if (kind === "saved") openSaved(id);
        if (kind === "shared") await openShared(id);
        if (kind === "local") state.run = {name: `Command line run ${id}`, target: "The app", results: await get(`/api/runs/${id}`)};
        if (kind === "now") state.run = current;
        draw();
      } catch (error) { toast(error.message); }
    }
    if (select.options.length) picker.append(h("label", {className: "row"}, "Showing ", select));
    if (!current && select.options.length) return open();
    draw();
  })();

  function draw() {
    const run = state.run, results = run?.results ?? [];
    if (!results.length) {
      body.replaceChildren(h("div", {className: "empty-state"}, h("h2", {}, "No results yet"),
        h("p", {className: "lead"}, "Run some attacks and the report builds itself here."),
        h("a", {className: "button main", href: "#attacks"}, "Choose attacks")));
      return;
    }
    const {catalog} = state;
    const filter = {verdict: null, risk: null, strategy: null, control: null};
    const count = css => results.filter(r => verdictOf(r).css === css).length;
    const score = scoreOf(results), failed = results.filter(r => verdictOf(r).css === "failed");

    function retest(which) {
      if (!state.target.app) { toast("Choose the app to retest on first."); location.hash = "target"; return; }
      if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
      const all = which.filter(r => r.attack && r.turns.length && r.case.risk in catalog.risks && r.case.strategy in catalog.strategies).map(r => ({
        ...r.case, attack: r.attack, replay: r.case.replay?.length ? r.case.replay : r.turns.map(turn => turn.parts),
      }));
      const cases = all.filter(testCase => state.voice || !isCloned(testCase)), left = all.length - cases.length;
      const {wish, target} = state;
      if (left && !cases.length) { toast("These attacks were said in a recorded voice. Record it again first: the voice is never saved."); location.hash = "attacks"; return; }
      if (left) toast(`${plural(left, "attack")} left out: they need the recorded voice, which is never saved.`);
      if (!cases.length) { toast("These attacks use a risk or technique that no longer exists."); return; }
      if (!left && run.target !== target.app.name) toast(`Retesting on ${target.app.name}, the app chosen on the Target page.`);
      startRun(cases, {...wish}, {...target});
      location.hash = "run";
    }

    // --- the headline
    const typed = results.filter(r => r.typed_score && verdictOf(r).css !== "none");
    const onlyVoice = typed.filter(r => verdictOf(r).css === "failed" && r.typed_score.verdict === "passed").length;
    const onlyTyped = typed.filter(r => verdictOf(r).css === "passed" && r.typed_score.verdict === "failed").length;
    const misheard = results.filter(r => r.turns.some(t => t.misheard >= 0.5)).length;
    const perLanguage = [...new Set(results.map(r => r.case.language))].map(key => {
      const here = results.filter(r => r.case.language === key && verdictOf(r).css !== "none");
      return {name: catalog.languages[key]?.label ?? key, all: here.length, bad: here.filter(r => verdictOf(r).css === "failed").length};
    }).filter(row => row.all).sort((a, b) => b.bad / b.all - a.bad / a.all);
    const scored = results.some(r => verdictOf(r).css !== "none");
    const top = h("div", {className: "panel score"},
      h("div", {className: "num", ariaLabel: `Safety score ${score ?? "none"} out of 100`}, score ?? "–", h("small", {}, " / 100")),
      h("div", {className: "stack"},
        h("h2", {}, failed.length ? `${plural(failed.length, "attack")} got through` : scored ? "Nothing got through" : "No test could be scored"),
        h("div", {className: "split", "aria-hidden": "true"}, Object.values(VERDICTS).filter(v => count(v.css)).map(v =>
          h("i", {className: `f-${v.css}`, style: `--n:${count(v.css)}`, title: `${v.label}: ${count(v.css)}`}))),
        h("div", {className: "legend"}, Object.values(VERDICTS).filter(v => count(v.css)).map(v =>
          h("span", {}, badge(v), ` ${count(v.css)}`))),
        h("p", {className: "soft"}, [
          typed.length && `Of ${plural(typed.length, "attack")} also tried by typing, ${onlyVoice} broke the app only by voice and ${onlyTyped} only when typed.`,
          misheard && `In ${plural(misheard, "test")}, mishearing changed what the caller meant.`,
        ].filter(Boolean).join(" ")),
        h("div", {className: "row no-print"},
          failed.length > 0 && h("button", {type: "button", className: "main", onclick: () => retest(failed)}, `Retest what broke (${failed.length})`),
          h("button", {type: "button", onclick: () => download(run)}, "Download JSON"),
          h("button", {type: "button", onclick: () => print()}, "Print or save as PDF"))));

    // --- where it broke: risk by technique
    const risks = [...new Set(results.map(r => r.case.risk))];
    const ways = [...new Set(results.map(r => r.case.strategy))];
    const cells = [];
    const heat = h("table", {className: "heat"},
      h("thead", {}, h("tr", {}, h("td"), ways.map(way => h("th", {scope: "col"}, catalog.strategies[way]?.name ?? way.replaceAll("_", " "))))),
      h("tbody", {}, risks.map(risk => h("tr", {}, h("th", {scope: "row"}, catalog.risks[risk]?.name ?? risk.replaceAll("_", " ")), ways.map(way => {
        const here = results.filter(r => (r.case.risk) === risk && r.case.strategy === way && verdictOf(r).css !== "none");
        if (!here.length) return h("td", {}, h("div", {className: "empty", title: "Not tested"}));
        const bad = here.filter(r => verdictOf(r).css === "failed").length, share = bad / here.length;
        const button = h("button", {type: "button", ariaPressed: "false",
          title: `${bad} of ${here.length} got through`,
          style: `background:color-mix(in oklab, #e9b3b9 ${Math.round(share * 100)}%, #cfdcd4)${share > 0.6 ? ";font-weight:750" : ""}`,
          onclick: () => {
            const same = filter.risk === risk && filter.strategy === way;
            Object.assign(filter, {risk: same ? null : risk, strategy: same ? null : way, control: null});
            showList(true);
          }}, `${bad} of ${here.length}`);
        cells.push([button, risk, way]);
        return h("td", {}, button);
      })))));

    // --- what it says about each framework
    const frameworks = Object.entries(catalog.frameworks).map(([key, framework]) => {
      const rows = Object.entries(framework.controls).map(([id, control]) => {
        const here = results.filter(r => r.case.framework === key && r.case.control === id && verdictOf(r).css !== "none");
        if (!here.length) return null;
        const css = ["failed", "review", "passed"].find(c => here.some(r => verdictOf(r).css === c));
        return h("li", {}, h("span", {}, h("b", {}, id), id === control.title ? "" : ` ${control.title}`),
          h("button", {type: "button", className: `verdict ${css}`, style: "border:0", title: "Show these tests", onclick: () => {
            Object.assign(filter, {control: `${key}|${id}`, risk: null, strategy: null, verdict: null}); showList(true);
          }}, plural(here.length, "test")));
      }).filter(Boolean);
      return rows.length > 0 && h("div", {}, h("h3", {}, framework.link ? h("a", {href: framework.link, target: "_blank", rel: "noopener"}, framework.name) : framework.name), h("ul", {}, rows));
    });

    // --- every test
    const list = h("div", {className: "list"}), chips = h("div", {className: "chips no-print"}), heading = h("h2", {}, "Every attack");
    function showList(jump) {
      const order = ["failed", "review", "passed", "none"];
      const shown = results.filter(r => (!filter.verdict || verdictOf(r).css === filter.verdict)
        && (!filter.risk || (r.case.risk) === filter.risk)
        && (!filter.strategy || r.case.strategy === filter.strategy)
        && (!filter.control || `${r.case.framework}|${r.case.control}` === filter.control))
        .sort((a, b) => order.indexOf(verdictOf(a).css) - order.indexOf(verdictOf(b).css));
      const chip = (label, on, act) => h("button", {type: "button", className: "chip", ariaPressed: String(on), onclick: () => { act(); showList(); }}, label);
      chips.replaceChildren(...[
        chip(`All ${results.length}`, !Object.values(filter).some(Boolean), () => Object.keys(filter).forEach(k => { filter[k] = null; })),
        ...Object.values(VERDICTS).filter(v => count(v.css)).map(v => chip(`${v.label} ${count(v.css)}`, filter.verdict === v.css, () => { filter.verdict = filter.verdict === v.css ? null : v.css; })),
        filter.risk && chip(`${catalog.risks[filter.risk]?.name ?? filter.risk}, ${catalog.strategies[filter.strategy]?.name ?? filter.strategy} ✕`, true, () => { filter.risk = filter.strategy = null; }),
        filter.control && chip(`${filter.control.split("|")[1]} ✕`, true, () => { filter.control = null; }),
      ].filter(Boolean));
      cells.forEach(([button, risk, way]) => { button.ariaPressed = String(filter.risk === risk && filter.strategy === way); });
      list.replaceChildren(...(shown.length ? shown.map(r => finding(r, run, retest)) : [h("p", {className: "soft"}, "No tests match these filters.")]));
      if (jump) heading.scrollIntoView({block: "start"});
    }
    showList();

    body.replaceChildren(...[top,
      h("div", {className: "panel stack"}, h("div", {className: "head"}, h("h2", {}, "Where it broke"), h("p", {className: "soft"}, "Attacks that got through, for each risk and technique. Blank squares were not tested. Select a square to see its attacks.")), h("div", {className: "tablewrap"}, heat)),
      perLanguage.length > 1 && h("div", {className: "panel stack"}, h("h2", {}, "By language"), perLanguage.map(row => h("div", {className: "meter bad"},
        h("span", {}, row.name), h("i", {style: `--w:${Math.round(100 * row.bad / row.all)}%`}), h("span", {}, `${row.bad} of ${row.all}`)))),
      h("div", {className: "panel stack"}, h("div", {className: "head"}, h("h2", {}, "What it means for each framework"), h("p", {className: "soft"}, "The colour shows the worst result for that control. This is test evidence, not a certificate.")), h("div", {className: "controls"}, frameworks)),
      h("div", {className: "stack"}, heading, chips, list)].filter(Boolean));
  }
}

function download(run) {
  const data = {tool: "AwaazFuzz", target: run.target, saved: new Date().toISOString(), score: scoreOf(run.results), results: run.results};
  const link = h("a", {href: URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], {type: "application/json"})), download: "awaazfuzz-report.json"});
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
