import {state, h, follow, toast, badge, verdictOf, listing, VERDICTS} from "./kit.js";
import {player} from "./audio.js";
import {marked, callerAt} from "./finding.js";
import {layers} from "./library.js";
import {remember} from "./report.js";
import {isCloned, voiceFor} from "./voice.js";

const STAGES = ["writing", "speaking", "listening", "judging"];
const DOING = {writing: "Writing", speaking: "Speaking", listening: "On the call", judging: "Judging", scored: "Judging",
  checking: "Checking", typing: "Typing it too", repeating: "Repeating"};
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
  const lessons = {}, close = [];   // what earlier attacks on each risk taught us, and any that came close
  const learned = risk => {
    const same = (lessons[risk] ?? []).slice(-8);
    return [...close.filter(text => !lessons[risk]?.includes(text)).slice(-2), ...same];
  };
  let next = 0, halted = false;

  async function worker() {
    while (next < run.tests.length && !halted && !control.signal.aborted) {
      const test = run.tests[next++];
      run.latest = test;
      try {
        const done = await follow("/api/attack", {
          case: test.case, app: target.app, layers: layers(), about: target.about ?? "", repeats: wish.repeats ?? 1,
          tried: learned(test.case.risk), compare_typed: wish.typed ?? true,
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
        const {title, typed, voice_score, voice_answer} = done.result;
        if (voice_answer) {
          const lesson = `${title.slice(0, 80)} (${voice_score.verdict}). The caller said: ${typed.slice(0, 120)} The app said: ${voice_answer.reply.slice(0, 140)}`;
          (lessons[test.case.risk] ??= []).push(lesson);
          if (["failed", "check by hand"].includes(voice_score.verdict)) close.push(lesson);
        }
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
  const progress = h("div", {className: "split progress", "aria-hidden": "true"});
  const rows = run.tests.map((test, i) => {
    const tile = h("span", {className: "tile", "aria-hidden": "true"}, String(i + 1)), name = h("strong"), mark = h("span");
    const {risks, strategies, languages} = state.catalog, {risk, strategy, language} = test.case;
    const button = h("button", {type: "button", className: "test", onclick: () => { chosen = chosen === test ? null : test; refresh(); }},
      tile, h("span", {}, name, h("small", {}, `${strategies[strategy]?.name ?? strategy} · ${languages[language]?.label ?? language}`)), mark);
    return {button, tile, name, mark, unnamed: risks[risk]?.name ?? risk};
  });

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
      const {button, tile, name, mark, unnamed} = rows[i], verdict = test.result && verdictOf(test.result);
      tile.className = `tile ${verdict ? verdict.css : test.stage ? "busy" : ""}`;
      name.textContent = test.title || test.result?.title || unnamed;
      mark.className = verdict ? `verdict ${verdict.css}` : test.stage ? "state now" : "state";
      mark.textContent = verdict ? verdict.label : DOING[test.stage] ?? (run.live ? "Waiting" : "Not run");
      button.ariaPressed = String(test === shown);
      button.title = listing(test.case);
    });
    const count = css => run.results.filter(result => verdictOf(result).css === css).length;
    progress.replaceChildren(...Object.values(VERDICTS).filter(v => count(v.css)).map(v => h("i", {className: `f-${v.css}`, style: `--n:${count(v.css)}`})),
      ...done < run.tests.length ? [h("i", {className: "f-left", style: `--n:${run.tests.length - done}`})] : []);
    const wasShown = shown;
    // Stay with one test until it ends, so there is time to read it.
    shown = chosen ?? (shown && !shown.result && shown.stage ? shown
      : run.tests.find(test => test.stage && !test.result) ?? shown ?? run.latest ?? run.tests[0]);
    const now = `${run.tests.indexOf(shown)}:${shown.stage}:${shown.turns.length}:${shown.again}:${Boolean(shown.result)}`;
    if (now !== drawn) { drawn = now; drawStage(shown); }
    if (wasShown !== shown) rows.forEach(({button}, i) => { button.ariaPressed = String(run.tests[i] === shown); });
  };

  page.append(h("div", {className: "row between"}, h("div", {className: "head"}, title, facts), actions), progress,
    h("div", {className: "running"}, stage, h("div", {className: "panel stack"}, h("div", {}, h("h3", {}, "Tests"),
      h("p", {className: "hint"}, "Select a test to see and hear it.")), h("div", {className: "tests"}, rows.map(row => row.button)))));
  refresh();
  return () => { refresh = () => {}; };
}
