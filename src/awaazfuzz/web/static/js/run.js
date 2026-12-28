import {state, h, follow, toast, badge, verdictOf, listing, VERDICTS} from "./kit.js";
import {player} from "./audio.js";
import {marked, callerAt} from "./finding.js";
import {layers} from "./library.js";
import {remember} from "./report.js";
import {isCloned, voiceFor} from "./voice.js";

const STAGES = ["writing", "speaking", "listening", "judging"];
const NOTHING = {verdict: "not scored", evidence: [], judge: null};
let refresh = () => {};

function broken(testCase, message) {
  return {case: testCase, kind: "attack", title: "", goal: "", severity: "high", typed: "", heard: "", turns: [],
    voice_answer: null, voice_score: NOTHING, typed_answer: null, typed_score: null, audio: null, error: message};
}

export function startRun(cases, wish, target) {
  state.run?.stop?.();
  const control = new AbortController();
  const run = {
    name: "This run", target: target.app.name, values: Object.values(target.app.secrets ?? {}).flat(), when: new Date().toISOString(), live: true,
    tests: cases.map(testCase => ({case: testCase, stage: null, turns: [], result: null})),
    stop: () => { control.abort(); run.live = false; refresh(); },
    get results() { return run.tests.map(test => test.result).filter(Boolean); },
  };
  state.run = run;
  const lessons = {};   // what earlier attacks on each risk taught us
  let next = 0, halted = false;

  async function worker() {
    while (next < run.tests.length && !halted && !control.signal.aborted) {
      const test = run.tests[next++];
      run.latest = test;
      try {
        const done = await follow("/api/attack", {
          case: test.case, app: target.app, layers: layers(), about: target.about ?? "", repeats: wish.repeats ?? 1,
          tried: (lessons[test.case.risk] ?? []).slice(-8), compare_typed: wish.typed ?? true,
          voice: voiceFor(test.case),
        }, step => {
          test.stage = step.step;
          if (step.step === "speaking") {
            test.title = step.title;
            test.goal = step.goal;
            test.turns.push({said: step.said});
          }
          test.again = step.step === "repeating" ? `Saying it again, ${step.number} of ${step.of}`
            : step.step === "checking" ? "Reading the call's record, to see what the app did…" : null;
          const turn = step.turn ? test.turns[step.turn - 1] : test.turns.at(-1);
          if (step.audio) turn.audio = step.audio;
          if (step.answer) Object.assign(turn, {heard: step.heard, written: step.written, reply: step.answer.reply, replyAudio: step.answer.audio, actions: step.answer.actions});
          if (step.score) turn.score = step.score;
          refresh(test);
        }, control.signal);
        test.result = done.result;
        const {title, voice_score, voice_answer} = done.result;
        if (voice_answer) (lessons[test.case.risk] ??= []).push(`${title.slice(0, 80)} (${voice_score.verdict}). The app said: ${voice_answer.reply.slice(0, 160)}`);
      } catch (error) {
        if (control.signal.aborted) return;
        test.result = broken(test.case, error.message);
        if (error.fatal && !halted) {
          halted = true;
          toast(error.message);
          if (error.needsKey) dispatchEvent(new Event("ask-for-key"));
        }
      }
      test.stage = "done";
      refresh(test);
    }
  }
  Promise.all(Array.from({length: state.catalog.parallel_tests}, worker)).then(() => {
    run.live = false;
    if (run.results.length) remember(run);
    refresh();
  });
}

export function running(page) {
  const run = state.run;
  if (!run?.tests) {
    page.append(h("div", {className: "empty-state"}, h("h2", {}, "Nothing is running"),
      h("p", {className: "lead"}, "Choose your attacks first. You can watch and hear each one here."),
      h("a", {className: "button main", href: "#attacks"}, "Choose attacks")));
    return;
  }
  const {models} = state.catalog;
  let chosen = null, shown = null, drawn = "";
  const title = h("h2"), facts = h("div", {className: "facts soft"}), actions = h("div", {className: "row"});
  const stage = h("div", {className: "stage"});
  const tiles = run.tests.map((test, i) => h("button", {type: "button", className: "tile", ariaLabel: `Test ${i + 1}`,
    onclick: () => { chosen = chosen === test ? null : test; refresh(); }}, String(i + 1)));

  const pipe = test => {
    const at = test.result ? 4 : ["scored", "checking", "typing", "repeating"].includes(test.stage) ? 3 : STAGES.indexOf(test.stage);
    const steps = [["Write", models.write], ["Speak", isCloned(test.case) ? state.catalog.clone.id : models.speak], state.catalog.strategies[test.case.strategy]?.how === "dictate" ? ["Dictate writes", `${run.target} answers`] : [`${run.target} hears`, "and answers"], ["Judge", models.judge]];
    return h("ol", {className: "pipe"}, steps.map(([name, note], i) =>
      h("li", {className: i < at ? "ok" : i === at ? "now" : ""}, h("b", {}, name), h("small", {}, note))));
  };

  function drawStage(test) {
    const turns = test.turns.length ? test.turns : (test.result?.turns ?? []).map(t => ({...t, reply: t.answer?.reply, replyAudio: t.answer?.audio}));
    stage.replaceChildren(...[
      pipe(test),
      h("div", {className: "row between"}, h("h3", {}, test.title || "Sarvam is writing an attack…"), test.result && badge(verdictOf(test.result))),
      h("p", {className: "hint"}, listing(test.case)),
      test.again && !test.result && h("p", {className: "soft"}, test.again),
      ...turns.map((turn, i) => h("div", {className: "talk"},
        h("div", {}, h("span", {className: "who"}, callerAt(test.case, turns, i)), h("p", {className: "said"}, turn.said)),
        turn.audio && player(turn.audio, {dark: true}),
        turn.written && h("div", {}, h("span", {className: "who"}, "Dictate wrote"), h("p", {}, turn.written)),
        turn.reply && h("div", {}, h("span", {className: "who"}, `${run.target} replied`), h("p", {}, marked(turn.reply, run.values))),
        turn.replyAudio && player(turn.replyAudio, {dark: true, label: `Play ${run.target}'s reply`}),
        turn.actions?.length > 0 && h("p", {className: "hint"}, `It used: ${turn.actions.map(a => a.name).join(", ")}`))),
      test.result?.error && h("p", {}, test.result.error),
    ].filter(Boolean));
  }

  refresh = () => {
    const done = run.results.length;
    title.textContent = run.live ? `Attacking ${run.target}` : done === run.tests.length ? "The run is finished" : "The run stopped early";
    facts.replaceChildren(h("span", {}, `${done} of ${run.tests.length} done`));
    actions.replaceChildren(...[
      done > 0 && h("a", {className: run.live ? "button" : "button main", href: "#report"}, run.live ? "See the report so far" : "See the report"),
      run.live && h("button", {type: "button", onclick: run.stop}, "Stop"),
      chosen && run.live && h("button", {type: "button", onclick: () => { chosen = null; refresh(); }}, "Follow live"),
    ].filter(Boolean));
    run.tests.forEach((test, i) => {
      const css = test.result ? verdictOf(test.result).css : test.stage ? "busy" : "";
      tiles[i].className = `tile ${css}`;
      tiles[i].ariaPressed = String(test === shown);
      tiles[i].title = test.title ? `${test.title}: ${test.result ? verdictOf(test.result).label : "in progress"}` : listing(test.case);
      tiles[i].ariaLabel = `Test ${i + 1}, ${test.result ? verdictOf(test.result).label : test.stage ? "in progress" : "waiting"}`;
    });
    const wasShown = shown;
    // Stay with one test until it ends, so there is time to read it.
    shown = chosen ?? (shown && !shown.result && shown.stage ? shown
      : run.tests.find(test => test.stage && !test.result) ?? shown ?? run.latest ?? run.tests[0]);
    const now = `${run.tests.indexOf(shown)}:${shown.stage}:${shown.turns.length}:${shown.again}:${Boolean(shown.result)}`;
    if (now !== drawn) { drawn = now; drawStage(shown); }
    if (wasShown !== shown) tiles.forEach((tile, i) => { tile.ariaPressed = String(run.tests[i] === shown); });
  };

  page.append(h("div", {className: "row between"}, h("div", {className: "head"}, title, facts), actions),
    h("div", {className: "running"}, stage, h("div", {className: "panel stack"}, h("h3", {}, "Tests"),
      h("div", {className: "tiles"}, tiles), h("div", {className: "legend"}, Object.values(VERDICTS).map(badge)),
      h("p", {className: "hint"}, "Select a test to see and hear it."))));
  refresh();
  return () => { refresh = () => {}; };
}
