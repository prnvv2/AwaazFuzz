// Attacks in a voice someone recorded. The recording stays in this tab, and goes to Sarvam
// only along with the lines that are said in it.
import {state, h, get, post, toast, canSpend} from "./kit.js";
import {player} from "./audio.js";

const RATE = 16000, SHARED = "cloned";
let draft = null;   // recorded or picked, but not in use yet: {name, sound} or {name, voice_id}

export const isCloned = testCase => state.catalog.cloned.includes(testCase.delivery)
  || Boolean(state.catalog.strategies[testCase.strategy]?.clone)
  || (testCase.replay ?? []).some(turn => turn.some(part => part.voice === SHARED));

const given = voice => ({consent: true, clip: voice.sound?.split(",")[1] ?? "", voice_id: voice.voice_id ?? ""});
// Only tests that need the voice carry it.
export const voiceFor = testCase => state.voice && isCloned(testCase) ? given(state.voice) : null;

// Any recording the browser can play, as a short 16-bit WAV without silence around it.
async function toWav(blob, longest) {
  const decoder = new OfflineAudioContext(1, 1, RATE);
  const heard = await decoder.decodeAudioData(await blob.arrayBuffer());
  const mixer = new OfflineAudioContext(1, Math.max(1, Math.ceil(heard.duration * RATE)), RATE);
  const source = mixer.createBufferSource();
  source.buffer = heard;
  source.connect(mixer.destination);
  source.start();
  const all = (await mixer.startRendering()).getChannelData(0);
  let top = 0;
  for (const sample of all) top = Math.max(top, Math.abs(sample));
  const loud = sample => Math.abs(sample) > top * 0.05;
  const margin = RATE / 5, first = Math.max(0, all.findIndex(loud) - margin);
  let last = all.length;
  while (last > first && !loud(all[last - 1])) last--;
  const kept = all.subarray(first, Math.min(last + margin, first + (longest - 0.1) * RATE));

  const view = new DataView(new ArrayBuffer(44 + kept.length * 2));
  const word = (at, text) => [...text].forEach((letter, i) => view.setUint8(at + i, letter.charCodeAt(0)));
  word(0, "RIFF"); view.setUint32(4, 36 + kept.length * 2, true); word(8, "WAVEfmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  word(36, "data"); view.setUint32(40, kept.length * 2, true);
  kept.forEach((sample, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sample)) * 32767, true));
  const sound = await new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result);
    reader.onerror = () => fail(reader.error);
    reader.readAsDataURL(new Blob([view.buffer], {type: "audio/wav"}));
  });
  return {sound, seconds: kept.length / RATE};
}

export function voicePanel(changed) {
  const {catalog} = state, {shortest_seconds: shortest, longest_seconds: longest} = catalog.clone;
  const status = h("p", {className: "hint", "aria-live": "polite"}), chosen = h("div", {className: "stack"});
  let recorder = null, clock = null, left = false;

  function take(voice) {
    draft = voice;
    status.textContent = "";
    show();
  }
  async function takeSound(blob, name) {
    status.textContent = "Getting the recording ready…";
    try {
      const {sound, seconds} = await toWav(blob, longest);
      if (seconds < shortest) { status.textContent = `That is too short. Speak for at least ${shortest} seconds; 10 to ${longest} is best.`; return; }
      take({name, sound});
    } catch { status.textContent = "That recording can't be read. Try another one."; }
  }

  const record = h("button", {type: "button", className: "main", onclick: async () => {
    if (recorder) return recorder.stop();
    if (!navigator.mediaDevices?.getUserMedia) return toast("This browser can't record here. Choose a file instead.");
    let microphone;
    record.disabled = true;
    try { microphone = await navigator.mediaDevices.getUserMedia({audio: true}); }
    catch { return toast("The microphone is blocked. Allow it for this page, or choose a file."); }
    finally { record.disabled = false; }
    if (left) return microphone.getTracks().forEach(track => track.stop());
    const pieces = [], started = Date.now();
    recorder = new MediaRecorder(microphone);
    recorder.ondataavailable = event => pieces.push(event.data);
    recorder.onstop = () => {
      const type = recorder.mimeType;
      clearInterval(clock);
      microphone.getTracks().forEach(track => track.stop());
      recorder = null;
      record.textContent = "Record again";
      if (!left) takeSound(new Blob(pieces, {type}), "Your recording");
    };
    const tick = () => {
      const seconds = (Date.now() - started) / 1000;
      record.textContent = `Stop (${Math.floor(seconds)} of ${longest} seconds)`;
      if (seconds >= longest) recorder?.stop();
    };
    recorder.start();
    clock = setInterval(tick, 200);
    tick();
  }}, "Record");

  const file = h("input", {type: "file", accept: "audio/*", onchange: () => {
    if (file.files[0]) takeSound(file.files[0], file.files[0].name.slice(0, 60));
  }});

  const studio = h("button", {type: "button", onclick: async () => {
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    studio.disabled = true;
    try {
      const {voices} = await get("/api/voices");
      if (!voices.length) status.textContent = "There are no cloned voices in Content Studio yet.";
      else {
        const pick = h("select", {onchange: () => { const voice = voices[pick.value]; if (voice) take({name: voice.name, voice_id: voice.id}); }},
          h("option", {value: ""}, "Choose one"), voices.map((voice, i) => h("option", {value: i}, voice.name)));
        studio.replaceWith(h("label", {className: "inline"}, "From Content Studio ", pick));
      }
    } catch (error) { toast(error.message); if (error.needsKey) dispatchEvent(new Event("ask-for-key")); }
    studio.disabled = false;
  }}, "Use one from Content Studio");

  function show() {
    const {voice} = state;
    if (!draft && !voice) return chosen.replaceChildren();
    const now = draft ?? voice, used = !draft;
    const agreed = h("input", {type: "checkbox", checked: used, disabled: used, onchange: () => { use.disabled = hear.disabled = !agreed.checked; }});
    const use = h("button", {type: "button", className: "main", disabled: true, onclick: () => {
      state.voice = draft;
      draft = null;
      state.wish.deliveries = new Set(catalog.cloned);
      show();
      changed();
    }}, "Attack in this voice");
    const forget = h("button", {type: "button", onclick: () => {
      draft = null;
      if (used) {
        state.voice = null;
        catalog.cloned.forEach(key => state.wish.deliveries.delete(key));
        if (!state.wish.deliveries.size) state.wish.deliveries.add("plain");
        changed();
      }
      status.textContent = used ? "Forgotten. Attacks use Sarvam's own voices again." : "";
      show();
    }}, used ? "Forget this voice" : "Discard");
    const language = h("select", {ariaLabel: "Language to hear it in"}, Object.entries(catalog.languages).filter(([key]) => key !== "hinglish")
      .map(([key, l]) => h("option", {value: key}, l.native === l.label ? l.label : `${l.native} (${l.label})`)));
    const sample = h("div", {className: "stack", "aria-live": "polite"});
    const hear = h("button", {type: "button", disabled: !used, onclick: async () => {
      if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
      hear.disabled = true;
      sample.replaceChildren(h("p", {className: "hint"}, "Sarvam is copying the voice…"));
      try {
        const {text, audio} = await post("/api/voice/try", {voice: given(now), language: language.value});
        sample.replaceChildren(h("p", {}, text), player(audio, {label: "Play the copy"}));
      } catch (error) {
        sample.replaceChildren();
        toast(error.message);
        if (error.needsKey) dispatchEvent(new Event("ask-for-key"));
      }
      hear.disabled = false;
    }}, "Hear the copy");
    chosen.replaceChildren(
      h("p", {}, h("b", {}, now.name), used && " is in use. Every attack is said in it, unless you also pick other ways of sounding."),
      ...now.sound ? [player(now.sound, {label: "Play the recording"})] : [],
      h("label", {className: "check"}, agreed, "This is my voice, or its owner agreed to this test."),
      h("div", {className: "row"}, ...used ? [] : [use], h("label", {className: "inline"}, hear, " in ", language), forget),
      sample);
  }

  const panel = h("div", {className: "panel stack", hidden: !draft && !state.voice},
    h("div", {}, h("h3", {}, "Attack in your own voice"),
      h("p", {className: "hint"}, `Read anything aloud for 10 to ${longest} seconds, somewhere quiet, the way you would speak on a call. Sarvam copies the voice and its mood, and can say attacks with it in every language here.`),
      h("p", {className: "hint"}, "The recording stays in this tab until you close or refresh it. It goes to Sarvam with each line said in it, and isn't saved as a voice there."),
      catalog.clone_needs_key && h("p", {className: "hint"}, "On this site, copying a voice needs your own Sarvam key.")),
    h("div", {className: "row"}, record, h("label", {className: "inline"}, "or choose a recording ", file), studio),
    status, chosen);
  show();
  const button = h("button", {type: "button", className: "small", onclick: () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) panel.scrollIntoView({block: "center", behavior: "smooth"});
  }}, "Use your own voice");
  return {panel, button, leave() { left = true; if (recorder) recorder.stop(); }};
}
