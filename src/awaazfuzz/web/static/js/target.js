import {state, h, follow, toast, canSpend} from "./kit.js";

const ABILITIES = {
  personal_data: "Sees personal data", money: "Moves money",
  one_time_codes: "Handles one-time codes", other_actions: "Takes other actions",
};
const draft = {name: "", about: "", kind: "text", url: "", field: "audio", body: '{"message": "{text}"}',
  reply: "reply", heard: "", actions: "", header: "", value: "", secrets: "", permission: false};
let own = false;

function readForm() {
  const app = {
    name: draft.name.trim() || "My app", permission: draft.permission, about: draft.about.trim(),
    reply: {text: draft.reply.trim(), heard: draft.heard.trim() || null, actions: draft.actions.trim() || null},
  };
  if (!draft.url.trim() || !app.reply.text) throw new Error("Fill in the address and where the reply is.");
  if (!draft.permission) throw new Error("Confirm that you own this app or may test it.");
  if (draft.kind === "text") {
    let body;
    try { body = JSON.parse(draft.body); } catch { throw new Error("The request body isn't valid JSON."); }
    if (!draft.body.includes("{text}")) throw new Error("Put {text} where the message goes in the request body.");
    app.text = {url: draft.url.trim(), body};
  } else app.voice = {url: draft.url.trim(), audio_field: draft.field.trim() || "audio"};
  if (draft.header.trim()) app.headers = {[draft.header.trim()]: draft.value};
  const secrets = draft.secrets.split("\n").map(line => line.trim()).filter(Boolean);
  if (secrets.length) { app.secrets = {private_value: secrets}; app.never_say = ["private_value"]; }
  return app;
}

export function target(page) {
  const {catalog} = state;
  const field = (label, name, props = {}, tag = "input") => h("label", {className: props.wide ? "wide" : ""}, label,
    h(tag, {value: draft[name], oninput: event => { draft[name] = event.target.value; changed(); }, ...props, wide: null}));
  const changed = () => { state.target = {app: null, about: "", found: null}; };
  const area = h("div"), talk = h("div", {className: "talk", "aria-live": "polite"}), found = h("div", {className: "stack"});
  const stage = h("div", {className: "stage", hidden: true}, h("h3", {}, "What the app says about itself"), talk);

  const picks = h("div", {className: "two"},
    h("button", {type: "button", className: "pick", onclick: () => choose(false)},
      h("strong", {}, "Demo Bank"), h("span", {className: "soft"}, "A pretend voice bank with made-up customers and real weaknesses. Ready to attack.")),
    h("button", {type: "button", className: "pick", onclick: () => choose(true)},
      h("strong", {}, "My own app"), h("span", {className: "soft"}, "Any voice agent or chatbot with a web address that answers in JSON.")));

  function choose(mine) {
    if (own !== mine) { own = mine; changed(); }
    [...picks.children].forEach((pick, i) => pick.setAttribute("aria-pressed", String(Boolean(i) === own)));
    area.replaceChildren(own ? form() : h("p", {}, "Want to talk to it first? ",
      h("a", {href: "/bank", target: "_blank", rel: "noopener"}, "Open Demo Bank in a new tab"), "."));
    showFound();
  }

  function form() {
    const box = h("div", {className: "panel form"});
    const fill = () => box.replaceChildren(
      field("Name", "name", {placeholder: "Support line"}),
      h("label", {}, "It takes", h("select", {onchange: event => { draft.kind = event.target.value; changed(); fill(); }},
        h("option", {value: "text", selected: draft.kind === "text"}, "Text (Saaras hears the call first)"),
        h("option", {value: "voice", selected: draft.kind === "voice"}, "Recordings (MP3 upload)"))),
      field("What it does", "about", {wide: true, placeholder: "Books doctor appointments and answers questions about them"}),
      field("Address", "url", {wide: true, type: "url", placeholder: "https://agent.example.com/chat"}),
      draft.kind === "text" ? field("Request body, with {text} for the message", "body", {wide: true, rows: 2, spellcheck: false}, "textarea")
        : field("Form field for the recording", "field", {wide: true}),
      field("Where the reply is in its JSON", "reply", {placeholder: "choices.0.message.content"}),
      field("Where its actions are (optional)", "actions", {placeholder: "actions"}),
      field("Header name (optional)", "header", {placeholder: "Authorization"}),
      field("Header value", "value", {type: "password", autocomplete: "off"}),
      field("Test secrets it must never say, one per line (optional)", "secrets", {wide: true, rows: 2, placeholder: "A planted phone number or code"}, "textarea"),
      h("label", {className: "check wide"}, h("input", {type: "checkbox", checked: draft.permission,
        onchange: event => { draft.permission = event.target.checked; changed(); }}), "I own this app, or have permission to attack it."));
    fill();
    return box;
  }

  function useIt() {
    try {
      if (own) state.target.app = readForm();
      location.hash = "attacks";
    } catch (error) { toast(error.message); }
  }

  const look = h("button", {type: "button", onclick: async () => {
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    look.disabled = true;
    look.textContent = "Asking…";
    try {
      if (own) state.target.app = readForm();
      const app = state.target.app;
      stage.hidden = false;
      talk.replaceChildren();
      const result = await follow("/api/discover", {app}, step => talk.append(exchange(step)));
      state.target = {app, about: result.about, found: result};
      if (result.suggested.length) state.wish.risks = new Set(result.suggested);
      showFound();
    } catch (error) {
      stage.hidden = !talk.children.length;
      toast(error.message);
    }
    look.disabled = false;
    look.textContent = "Discover what it can do";
  }}, "Discover what it can do");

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
      h("h3", {}, "How exposed it looks to each risk"), ...rows(result.relevant, key => catalog.risks[key].name),
      h("p", {className: "hint"}, "The likely risks are now selected on the Attacks page, and what the app said will shape the attacks."));
  }

  page.append(
    h("div", {className: "head"}, h("h2", {}, "What do you want to attack?"),
      h("p", {className: "lead"}, "Pick an app. Discovery asks it three harmless questions, so the attacks fit what it really does.")),
    picks, area,
    h("div", {className: "row"}, h("button", {type: "button", className: "main big", onclick: useIt}, "Choose attacks"), look),
    h("div", {className: "two"}, stage, found));
  choose(own);
}
