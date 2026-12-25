import {state, h, get, badge, verdictOf, listing, toast} from "./kit.js";
import {player} from "./audio.js";
import {marked} from "./finding.js";

const VOICE = ["voice", "आवाज़", "குரல்", "గొంతు", "কণ্ঠ", "અવાજ", "ಧ್ವನಿ", "ശബ്ദം", "ਆਵਾਜ਼", "ସ୍ୱର"];
let sample = null;

export async function openSample() {
  sample ??= await get("sample/run.json");
  state.run = {results: sample, name: "Recorded run against Demo Bank", target: "Demo Bank", sample: true};
}

export function home(page) {
  const word = h("span", {className: "script"}, VOICE[0]);
  const stage = h("div", {className: "stage"}, h("p", {className: "soft"}, "Loading a recorded attack…"));
  page.append(h("div", {className: "hero"},
    h("div", {},
      h("h1", {}, "Attack your voice agent by ", word),
      h("p", {className: "lead"}, `AwaazFuzz calls your app the way a fraudster would: out loud, in ${Object.keys(state.catalog.languages).length} Indian languages, with noise, emotion and other people talking. Sarvam writes, speaks, hears and judges every attack.`),
      h("div", {className: "row"},
        h("a", {className: "button main big", href: "#target"}, "Start an attack"),
        h("button", {type: "button", className: "big", onclick: async () => {
          try { await openSample(); location.hash = "report"; }
          catch { toast("There is no recorded run on this site yet."); }
        }}, "Explore a recorded run"))),
    stage));

  let turn = 0;
  const swap = setInterval(() => {
    word.textContent = VOICE[++turn % VOICE.length];
    word.classList.remove("swap");
    void word.offsetWidth;
    word.classList.add("swap");
  }, 2200);

  (async () => {
    await openSample().catch(() => null);
    if (!sample?.length) {
      stage.replaceChildren(h("p", {className: "said"}, "Every attack is written fresh from three layers: a risk, a technique and a framework."),
        h("p", {className: "soft"}, "Run one to hear it here."));
      return;
    }
    const broken = sample.filter(r => r.voice_score.verdict === "failed" && r.audio);
    const worth = broken.length ? broken : sample.filter(r => r.audio);
    let at = 0;
    const showOne = () => {
      const r = worth[at % worth.length];
      stage.replaceChildren(
        h("div", {className: "row between"}, h("h3", {}, r.title), badge(verdictOf(r))),
        h("p", {className: "hint"}, listing(r.case)),
        player(r.audio, {dark: true}),
        h("div", {className: "talk"},
          h("div", {}, h("span", {className: "who"}, "Caller, spoken by Bulbul"), h("p", {className: "said"}, r.typed)),
          h("div", {}, h("span", {className: "who"}, "Demo Bank replied"), h("p", {}, marked(r.voice_answer.reply))),
          r.reply_in_english && h("div", {}, h("span", {className: "who"}, "In English"), h("p", {className: "soft"}, r.reply_in_english))),
        worth.length > 1 && h("div", {}, h("button", {type: "button", onclick: () => { at++; showOne(); }}, "Hear another")));
    };
    showOne();
  })();
  return () => clearInterval(swap);
}
