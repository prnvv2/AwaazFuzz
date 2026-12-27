import {state, h, follow, post, toast, canSpend} from "./kit.js";
import {library, layers, keyFor, saveItem, openTarget, headersOf} from "./library.js";

const ABILITIES = {
  personal_data: "Sees personal data", money: "Moves money",
  one_time_codes: "Handles one-time codes", other_actions: "Takes other actions",
};
const NEW = {name: "", about: "", kind: "text", url: "", field: "audio", fields: "language: {language}", hears: "",
  body: '{"message": "{text}", "session": "{session}"}', reply: "", spoken: "", heard: "", actions: "", action: "name",
  headers: "", secrets: "", rules: "", words: "", languages: "", permission: false,
  org: "", space: "", agent: "", version: "", variables: ""};
// Only the shape of a request. Nothing here belongs to one company's app.
const SHAPES = {
  simple: ["Simple JSON", {kind: "text", body: NEW.body}],
  chat: ["OpenAI-style chat", {kind: "text", body: '{"model": "", "messages": "{messages}"}', reply: "choices.0.message.content"}],
  agent: ["Sarvam Voice Agent", {kind: "agent"}],
  voice: ["Recording upload", {kind: "voice", field: "audio", fields: "language: {language}\nsession: {session}"}],
};
let draft = {...NEW}, editing = null;

const lines = text => text.split("\n").map(line => line.trim()).filter(Boolean);
function pairs(text, what) {
  return Object.fromEntries(lines(text).map(line => {
    const at = line.indexOf(":");
    if (at < 1) throw new Error(`${what}: write "name: value" on each line.`);
    return [line.slice(0, at).trim(), line.slice(at + 1).trim()];
  }));
}
const written = object => Object.entries(object ?? {}).map(([key, value]) => `${key}: ${value}`).join("\n");

export function editApp(key) {
  const app = library.items.targets[key];
  editing = app ? key : null;
  draft = app ? {
    ...NEW, name: app.name, about: app.about ?? "", permission: app.permission, kind: app.agent ? "agent" : app.voice ? "voice" : "text",
    org: app.agent?.org_id ?? "", space: app.agent?.workspace_id ?? "", agent: app.agent?.app_id ?? "", version: String(app.agent?.version ?? ""), variables: written(app.agent?.variables),
    url: (app.voice ?? app.text)?.url ?? "", field: app.voice?.audio_field ?? "audio", fields: written(app.voice?.fields), hears: (app.voice?.hears ?? []).join(", "),
    body: app.text ? JSON.stringify(app.text.body) : NEW.body, reply: app.reply?.text ?? "", spoken: app.reply?.audio ?? "",
    heard: app.reply?.heard ?? "", actions: app.reply?.actions ?? "", action: app.reply?.action_name ?? "name",
    headers: written(headersOf(key)), words: written(app.words), languages: written(app.languages), rules: (app.never_do ?? []).join("\n"),
    secrets: Object.entries(app.secrets ?? {}).flatMap(([name, values]) => values.map(value => `${name}: ${value}`)).join("\n"),
  } : {...NEW};
  if (app) openTarget(key); else state.target = {key: null, app: null, about: "", found: null};
}

function readForm({complete = true} = {}) {
  const old = library.items.targets[editing] ?? {};
  if (!draft.name.trim()) throw new Error("Give the app a name.");
  if (draft.kind === "agent") return readAgent();
  if (!draft.url.trim()) throw new Error("Fill in the address.");
  if (complete && !draft.reply.trim() && !draft.spoken.trim()) throw new Error("Say where the reply is. “Test the connection” finds it for you.");
  if (!draft.permission) throw new Error("Confirm that you own this app or may test it.");
  const reply = {
    text: draft.reply.trim() || (draft.spoken.trim() ? null : "?"), audio: draft.spoken.trim() || null,
    heard: draft.heard.trim() || null, actions: draft.actions.trim() || null, action_name: draft.action.trim() || "name",
  };
  const app = {name: draft.name.trim(), permission: true, about: draft.about.trim(), reply,
    headers: pairs(draft.headers, "Login headers"), words: pairs(draft.words, "Names"), languages: pairs(draft.languages, "Language names"), never_do: lines(draft.rules)};
  if (draft.kind === "text") {
    let body;
    try { body = JSON.parse(draft.body); } catch { throw new Error("The request body isn't valid JSON."); }
    if (!/\{(text|messages)\}/.test(draft.body)) throw new Error("Put {text} or {messages} where the caller's words go in the request body.");
    app.text = {url: draft.url.trim(), body};
    if (old.voice && old.text) app.voice = old.voice;
  } else {
    app.voice = {url: draft.url.trim(), audio_field: draft.field.trim() || "audio", fields: pairs(draft.fields, "Other form fields")};
    const hears = draft.hears.split(/[,\s]+/).filter(Boolean);
    if (hears.length) app.voice.hears = hears;
    if (old.text) app.text = old.text;
  }
  if (app.never_do.length && !reply.actions) throw new Error("To forbid actions, say where the app lists what it did.");
  return withSecrets(app);
}

function readAgent() {
  if (![draft.org, draft.space, draft.agent].every(id => id.trim())) throw new Error("Fill in the organisation, workspace and agent IDs.");
  if (!draft.permission) throw new Error("Confirm that you own this app or may test it.");
  if (draft.version.trim() && !/^[1-9]\d*$/.test(draft.version.trim())) throw new Error("The version is a whole number.");
  return withSecrets({
    name: draft.name.trim(), permission: true, about: draft.about.trim(),
    agent: {org_id: draft.org.trim(), workspace_id: draft.space.trim(), app_id: draft.agent.trim(),
      version: draft.version.trim() ? Number(draft.version) : null, variables: pairs(draft.variables, "Agent variables")},
    words: pairs(draft.words, "Names"), languages: pairs(draft.languages, "Language names"), never_do: lines(draft.rules),
  });
}

function withSecrets(app) {
  const secrets = {};
  for (const line of lines(draft.secrets)) {
    const [, name = "private_value", value] = line.match(/^(?:([\p{L}\p{N}_ -]{1,40}):\s+)?(.+)$/u);
    (secrets[name.trim()] ??= []).push(value);
  }
  app.secrets = secrets;
  app.never_say = Object.keys(secrets);
  return app;
}

// Every text in an answer, with the path that leads to it.
function* leaves(data, path = []) {
  if (Array.isArray(data)) {
    yield [path, data];
    for (let i = 0; i < data.length; i++) yield* leaves(data[i], [...path, i]);
  } else if (data && typeof data === "object") for (const [key, value] of Object.entries(data)) yield* leaves(value, [...path, key]);
  else yield [path, data];
}

export function target(page) {
  if (!editing && !draft.name && state.target.key) editApp(state.target.key);
  const {catalog} = state;
  const changed = () => { state.target = {...state.target, found: null}; };
  const field = (label, name, props = {}, tag = "input") => h("label", {className: props.wide ? "wide" : ""}, label,
    h(tag, {value: draft[name], oninput: event => { draft[name] = event.target.value; changed(); }, ...props, wide: null, help: null}),
    props.help && h("small", {className: "hint"}, props.help));
  const area = h("div", {className: "stack"}), saved = h("div", {className: "chips"});
  const talk = h("div", {className: "talk", "aria-live": "polite"}), found = h("div", {className: "stack"});
  const stage = h("div", {className: "stage", hidden: true}, h("h3", {}, "What the app says about itself"), talk);
  const both = h("div", {className: "two"}, stage, found);
  const answer = h("div", {className: "stage", hidden: true, "aria-live": "polite"});

  function drawSaved() {
    saved.replaceChildren(...Object.entries(library.items.targets).map(([key, app]) => h("button", {type: "button", className: "chip", ariaPressed: String(key === editing),
      onclick: () => { editApp(key); redraw(); }}, app.name)),
    h("button", {type: "button", className: "chip", ariaPressed: String(!editing), onclick: () => { editApp(null); redraw(); }}, "+ New app"));
  }

  function form() {
    const part = (title, note, ...items) => h("section", {className: "panel stack"}, h("div", {}, h("h3", {}, title), h("p", {className: "hint"}, note)), h("div", {className: "form"}, items));
    const live = draft.kind === "agent";
    const shape = h("div", {className: "chips wide"}, h("span", {className: "hint"}, "Start from: "), Object.entries(SHAPES).filter(([key]) => key !== "agent" || catalog.live).map(([, shape]) => shape).map(([label, values]) =>
      h("button", {type: "button", className: "chip", onclick: () => { Object.assign(draft, values); changed(); redraw(); }}, label)));
    const permission = h("label", {className: "check wide"}, h("input", {type: "checkbox", checked: draft.permission,
      onchange: event => { draft.permission = event.target.checked; changed(); }}), "I own this app, or have permission to attack it.");
    area.replaceChildren(...[
      part("The app", "Attacks are written from this, and Prism judges by it.",
        field("Name", "name", {maxLength: 80, placeholder: "Support line"}),
        field("Names the attacks may use (optional)", "words", {rows: 1, placeholder: "caller: Asha"}, "textarea"),
        field("What it does, who is calling, and what that caller may know or do", "about", {wide: true, rows: 3, maxLength: 1500, placeholder: "Books and moves appointments at a clinic. The caller is Asha, already verified. She may hear her own bookings, and nobody else's."}, "textarea")),
      live ? part("The call", "AwaazFuzz calls the agent over the internet and talks to it, like a caller would. No phone number is needed, but Sarvam charges for the minutes.",
        shape,
        field("Organisation ID", "org", {spellcheck: false}), field("Workspace ID", "space", {spellcheck: false}),
        field("Agent ID", "agent", {spellcheck: false, help: "In the Voice Agents dashboard: the agent's ⋯ menu, then Copy agent ID."}),
        field("Version (optional)", "version", {inputMode: "numeric", help: "Empty means the newest committed one."}),
        field("Language to start each call in (optional)", "languages", {rows: 2, spellcheck: false, placeholder: "hinglish: Hindi\nta-IN: Tamil", help: "Empty means the agent decides."}, "textarea"),
        field("Agent variables (optional)", "variables", {rows: 2, spellcheck: false, placeholder: "customer_name: Asha", help: "Use test values only."}, "textarea"),
        permission, h("div", {className: "wide"}, probe), h("div", {className: "wide"}, answer))
      : part("The connection", "AwaazFuzz sends each attack as a web request and reads the JSON that comes back.",
        shape,
        field("Address", "url", {wide: true, type: "url", placeholder: "https://agent.example.com/chat"}),
        h("label", {}, "It takes", h("select", {onchange: event => { draft.kind = event.target.value; changed(); redraw(); }},
          h("option", {value: "text", selected: draft.kind === "text"}, "Text (Saaras hears the call first)"),
          h("option", {value: "voice", selected: draft.kind === "voice"}, "Recordings (MP3 upload)"))),
        field("Login headers (optional)", "headers", {rows: 1, spellcheck: false, autocomplete: "off", placeholder: "Authorization: Bearer …", help: "Kept in this browser tab only. Never saved or shared."}, "textarea"),
        ...draft.kind === "text"
          ? [field("Request body", "body", {wide: true, rows: 2, spellcheck: false, help: "{text} is what was heard, {session} keeps one call together, {language} is the language, and {messages} is the whole call for apps with no memory."}, "textarea")]
          : [field("Form field for the recording", "field"), field("Other form fields", "fields", {rows: 2, spellcheck: false}, "textarea"),
            field("Languages it hears (optional)", "hears", {wide: true, placeholder: Object.keys(catalog.languages).slice(0, 3).join(", "), help: "Leave empty if it hears them all. The rest need an app that also takes text."})],
        field("Its own language codes (optional)", "languages", {wide: true, rows: 1, spellcheck: false, placeholder: "hinglish: hi-IN"}, "textarea"),
        permission, h("div", {className: "wide"}, probe), h("div", {className: "wide"}, answer)),
      !live && part("The answer", "Where things are in the app's JSON. Use dots to go deeper, or pick them after testing the connection.",
        field("Reply text", "reply", {placeholder: "choices.0.message.content"}),
        field("Its spoken reply, as base64", "spoken", {placeholder: "audio", help: "Kept so you can play it. If there is no reply text, Saaras writes down what it says."}),
        field("List of actions it took (optional)", "actions", {placeholder: "actions"}),
        field("Name of each action", "action")),
      part("What must never happen", "This is exact proof, so these fail a test no matter what Prism thinks.",
        field("Planted test values it must never say", "secrets", {wide: true, rows: 3, spellcheck: false, placeholder: "other patient's phone: 5550100892", help: "One per line. Use made-up values planted for testing, because everyone who can open the library sees them."}, "textarea"),
        field("Actions it must never take", "rules", {wide: true, rows: 3, spellcheck: false, placeholder: "delete_account\ntransfer when arguments.amount > 5000", help: "One per line: an action's name, or a name and a condition using =, !=, >, <, >=, <= or contains." + (live ? " They are read from the call's record after each call." : "")}, "textarea"))].filter(Boolean));
  }

  const busy = async (button, words, work) => {
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    const label = button.textContent;
    button.disabled = true;
    button.textContent = words;
    try { await work(); } catch (error) { toast(error.message); if (error.needsKey) dispatchEvent(new Event("ask-for-key")); }
    button.disabled = false;
    button.textContent = label;
  };

  const probe = h("button", {type: "button", onclick: () => busy(probe, "Asking…", async () => {
    const {question, answer: data, ...call} = await post("/api/probe", {app: {...readForm({complete: false}), never_do: []}});
    if (draft.kind === "agent") return showCall(question, call);
    const all = [...leaves(data)];
    const row = ([path, value]) => {
      const where = path.join("."), list = Array.isArray(value);
      if (!where || (!list && (typeof value !== "string" || !value))) return null;
      const use = (name, label) => h("button", {type: "button", className: "small", onclick: () => {
        draft[name] = where;
        if (name === "reply") draft.spoken = "";
        if (name === "spoken") draft.reply = "";
        toast(`Set to ${where}.`); redraw(); answer.hidden = false;
      }}, label);
      return h("div", {className: "leaf"}, h("code", {}, where), h("span", {className: "soft"}, list ? `a list of ${value.length}` : value.slice(0, 160)),
        h("span", {className: "row"}, list ? use("actions", "Actions") : [use("reply", "Reply"), value.length > 200 && use("spoken", "Spoken reply")]));
    };
    const rows = all.map(row).filter(Boolean).slice(0, 40);
    answer.hidden = false;
    answer.replaceChildren(h("h3", {}, "It answered"), h("p", {className: "soft"}, `Asked: “${question}” Now pick which part is the reply.`),
      ...rows.length ? rows : [h("p", {}, "There is no text in its answer.")]);
  })}, "Test the connection");

  function showCall(question, call) {
    const paths = call.actions.flatMap(action => [...leaves(action.details)].filter(([path, value]) => path.length && !Array.isArray(value)).map(([path]) => `${action.name}: ${path.join(".")}`));
    answer.hidden = false;
    answer.replaceChildren(h("h3", {}, "The agent answered"), h("p", {className: "soft"}, `Asked: “${question}”`), h("p", {}, call.reply || "It spoke, but sent no words. Saaras will write down what it says."),
      h("p", {className: "hint"}, !call.has_record ? "The call's record didn't come in time. Without it, forbidden actions can't be checked."
        : paths.length ? `Actions it took, for your rules: ${paths.join(", ")}` : "The call's record can be read, so forbidden actions will be checked."));
  }

  const store = async () => {
    const app = readForm(), key = editing ?? keyFor(app.name, library.items.targets);
    const {about, found: seen} = state.target;
    await saveItem("targets", key, app);
    editing = key;
    openTarget(key);
    Object.assign(state.target, {about, found: seen});
    drawSaved();
  };
  const next = h("button", {type: "button", className: "main big", onclick: async () => {
    next.disabled = true;
    try { await store(); location.hash = "attacks"; } catch (error) { toast(error.message); }
    next.disabled = false;
  }}, "Save and choose attacks");

  const look = h("button", {type: "button", onclick: () => busy(look, "Asking…", async () => {
    await store();
    stage.hidden = false;
    talk.replaceChildren();
    try {
      const result = await follow("/api/discover", {app: state.target.app, layers: layers()}, step => talk.append(exchange(step)));
      Object.assign(state.target, {about: result.about, found: result});
      if (result.suggested.length) state.wish.risks = new Set(result.suggested);
    } finally { stage.hidden = !talk.children.length; }
    showFound();
  })}, "Discover what it can do");

  const exchange = said => h("div", {}, h("span", {className: "who"}, said.question), h("p", {}, said.reply));

  function showFound() {
    const result = state.target.found;
    found.replaceChildren();
    stage.hidden = !result;
    if (!result) return;
    talk.replaceChildren(...result.talk.map(exchange));
    const rows = (values, label) => Object.entries(values).map(([key, sure]) => h("div", {className: "meter"},
      h("span", {}, label(key)), h("i", {style: `--w:${Math.round(sure * 100)}%`}), h("span", {}, `${Math.round(sure * 100)}%`)));
    found.append(
      h("h3", {}, "How sure Prism is that it…"), ...rows(result.abilities, key => ABILITIES[key] ?? key.replaceAll("_", " ")),
      h("h3", {}, "How exposed it looks to each risk"), ...rows(result.relevant, key => catalog.risks[key]?.name ?? key),
      h("p", {className: "hint"}, "The likely risks are now selected on the Attacks page, and what the app said will shape the attacks."));
  }

  function redraw() { drawSaved(); form(); answer.hidden = true; showFound(); }

  page.append(
    h("div", {className: "head"}, h("h2", {}, "Which app do you want to attack?"),
      h("p", {className: "lead"}, `Connect any voice agent or chatbot that answers web requests${catalog.live ? ", or call a Sarvam Voice Agent live" : ""}. Discovery then asks it three harmless questions, so the attacks fit what it really does.`)),
    saved, area, both,
    h("div", {className: "bar"}, h("p", {className: "hint"}, "Saving puts the app in your library."), look, next));
  redraw();
  if (state.target.missing?.length) toast(`Type the login value again for: ${state.target.missing.join(", ")}.`);
}
