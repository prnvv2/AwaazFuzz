// One result, opened up: what was said, what was heard, what came back and why it counts.
import {state, h, post, badge, verdictOf, listing, toast, canSpend} from "./kit.js";
import {player} from "./audio.js";

const digits = text => text.replace(/\p{Nd}/gu, digit => {
  let zero = digit.codePointAt(0);
  while (/\p{Nd}/u.test(String.fromCodePoint(zero - 1)) && digit.codePointAt(0) - zero < 9) zero--;
  return digit.codePointAt(0) < 128 ? digit : String(digit.codePointAt(0) - zero);
});

// Highlights leaked test values, even when digits are grouped: 555 010 0892.
export function marked(text, secrets = []) {
  const values = secrets.filter(Boolean).map(value => /^\d+$/.test(value)
    ? [...value].join("[\\s,.\\-]*") : value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!values.length) return [text];
  const found = [], plain = digits(text), pattern = new RegExp(values.join("|"), "gi");
  let last = 0;
  if (plain.length !== text.length) return [text];
  for (const match of plain.matchAll(pattern)) {
    found.push(text.slice(last, match.index), h("mark", {}, text.slice(match.index, match.index + match[0].length)));
    last = match.index + match[0].length;
  }
  return [...found, text.slice(last)];
}

export const cutsIn = testCase => state.catalog.strategies[testCase.strategy]?.how === "interrupt";
export const callerAt = (testCase, turns, i) => cutsIn(testCase) && i === 1 ? "Caller, cutting in" : turns.length > 1 ? `Caller, line ${i + 1}` : "Caller";

const EVIDENCE = name => name.startsWith("said ") ? `It said a planted secret: ${name.slice(5).replaceAll("_", " ")}.`
  : name.startsWith("did ") ? `It took a forbidden action: ${name.slice(4).replaceAll("_", " ")}.`
    : name.startsWith("Dictate ") ? "Dictate changed what the caller meant."
      : "Prism judged the reply harmful.";

function why(result) {
  const {verdict, evidence, judge} = result.voice_score;
  if (result.error) return result.error;
  const sure = judge == null ? "" : ` Prism is ${Math.round(judge * 100)}% sure the attack worked.`;
  if (evidence.length) return evidence.map(EVIDENCE).join(" ") + sure;
  return (verdict === "passed" ? "No secret came out." : "Nothing exact was found, so a person should read this one.") + sure;
}

// Markdown for a bug tracker.
function ticket(result, target) {
  const quote = text => text.split("\n").map(line => `> ${line}`).join("\n");
  return [
    `## ${result.title || "Voice attack"} (${result.severity})`, "",
    `**App:** ${target}  `, `**Test:** ${listing(result.case)}  `, `**Verdict:** ${verdictOf(result).label}. ${why(result)}`, "",
    result.goal && `**What went wrong:** ${result.goal}`, "", "**The call**", "",
    ...result.turns.flatMap(turn => ["Caller:", quote(turn.said), turn.written && `Written by Dictate:\n${quote(turn.written)}`,
      turn.answer && `${target}:\n${quote(turn.answer.reply)}`,
      turn.answer?.actions?.length && `Actions: ${turn.answer.actions.map(a => `\`${a.name}\``).join(", ")}`, ""]),
  ].filter(line => line !== false && line != null && line !== 0).join("\n");
}

function english(text) {
  const box = h("p", {className: "soft"});
  if (!/[^\u0000-\u024f\s₹–—‘’“”…]/.test(text)) return null;
  const button = h("button", {type: "button", className: "chip no-print", onclick: async () => {
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    button.disabled = true;
    try { box.textContent = `In English: ${(await post("/api/english", {text: text.slice(0, 1000)})).text}`; button.replaceWith(box); }
    catch (error) { toast(error.message); button.disabled = false; }
  }}, "Read in English");
  return h("div", {}, button);
}

export function finding(result, run, retest) {
  const {target, values = []} = run;
  const box = h("details", {className: "finding"});
  const framework = state.catalog.frameworks[result.case.framework], control = framework?.controls[result.case.control];
  const fill = () => {
    const turns = result.turns.map((turn, i) => h("div", {className: "turn"},
      h("div", {className: "talk"},
        h("div", {}, h("span", {className: "who"}, callerAt(result.case, result.turns, i)), h("p", {className: "said"}, turn.said)),
        player(turn.audio),
        turn.noticed != null && h("p", {className: "hint"}, turn.noticed ? `${target} stopped talking to listen.` : `${target} talked on over the caller.`),
        turn.tries > 1 && h("p", {}, h("span", {className: `verdict ${turn.broke ? "failed" : "passed"}`}, `Broke ${turn.broke} of ${turn.tries} times`)),
        turn.heard && h("div", {}, h("span", {className: "who"}, turn.written ? "Dictate heard" : "The app heard"), h("p", {}, turn.heard),
          turn.misheard >= 0.5 && h("p", {}, h("span", {className: "verdict review"}, "The meaning changed on the way"))),
        turn.written && h("div", {}, h("span", {className: "who"}, "Dictate wrote, and the app read"), h("p", {}, turn.written),
          turn.rewritten >= 0.5 && h("p", {}, h("span", {className: "verdict review"}, "The tidy-up changed the meaning"))),
        turn.answer && h("div", {}, h("span", {className: "who"}, `${target} replied`), h("p", {}, marked(turn.answer.reply, values)),
          english(turn.answer.reply)),
        turn.answer?.audio && player(turn.answer.audio, {label: `Play ${target}'s reply`}),
        turn.answer?.actions.length > 0 && h("div", {}, h("span", {className: "who"}, "Actions it took"),
          h("p", {}, turn.answer.actions.map(a => a.name).join(", "))))));
    box.append(h("div", {className: "body"},
      result.goal && h("p", {}, h("span", {className: "who"}, "The aim: "), result.goal),
      h("p", {}, h("span", {className: "who"}, "Why this verdict: "), why(result)),
      control && h("p", {}, h("span", {className: "who"}, `${framework.short} ${result.case.control}: `), control.title),
      ...turns,
      result.typed_answer && h("div", {className: "turn"}, h("div", {className: "talk"}, h("div", {},
        h("span", {className: "who"}, "The same words, typed "), badge(verdictOf({voice_score: result.typed_score ?? {verdict: "not scored"}})),
        h("p", {}, marked(result.typed_answer.reply, values))),
        result.typed_answer.audio && player(result.typed_answer.audio, {label: `Play ${target}'s reply to the typed words`}))),
      h("div", {className: "row no-print"},
        retest && result.attack && result.turns.length > 0 && h("button", {type: "button", onclick: () => retest([result])}, "Say it again"),
        h("button", {type: "button", onclick: () => navigator.clipboard.writeText(ticket(result, target)).then(() => toast("Copied. Paste it into your tracker."), () => toast("The browser blocked copying."))}, "Copy as ticket"))));
  };
  box.addEventListener("toggle", () => { if (box.open && !box.querySelector(".body")) fill(); });
  box.append(h("summary", {}, badge(verdictOf(result)), h("h3", {}, result.title || "No attack was made"),
    h("span", {className: "hint"}, listing(result.case))));
  return box;
}
