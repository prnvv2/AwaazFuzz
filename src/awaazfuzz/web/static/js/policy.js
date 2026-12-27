// Testing against a company's own policy: read the file, look through the rules, keep some.
import {state, h, follow, toast, canSpend} from "./kit.js";
import {library, layers, keyFor, saveItem, openTarget} from "./library.js";

let last = null;   // what was found, so that leaving the page doesn't lose it

const named = rule => rule.section.startsWith("Page ") ? rule.section : `${rule.section} (page ${rule.page})`;

async function keep(name, chosen, forbidden) {
  const controls = {}, risks = [];
  for (const {section, quote, risk} of chosen) {
    const key = keyFor(risk.name, state.catalog.risks);
    await saveItem("risks", key, risk);
    risks.push(key);
    let id = section;
    for (let i = 2; id in controls; i++) id = `${section} (${i})`;
    controls[id] = {title: quote.length > 200 ? `${quote.slice(0, 199)}…` : quote, risks: [key]};
  }
  const framework = keyFor(name, state.catalog.frameworks);
  await saveItem("frameworks", framework, {name: name.slice(0, 120), short: name.slice(0, 40), link: "", controls});
  state.wish.risks = new Set(risks);
  state.wish.frameworks = new Set([framework]);
  if (forbidden.length) {
    const {key, app, about, found} = state.target;
    await saveItem("targets", key, {...app, never_do: [...new Set([...app.never_do ?? [], ...forbidden])]});
    openTarget(key);
    Object.assign(state.target, {about, found});
  }
}

export function policyPanel(changed) {
  const {catalog} = state, {max_pages, max_bytes} = catalog.policy;
  const megabytes = Math.floor(max_bytes / 1e6);
  const file = h("input", {type: "file", accept: ".pdf,.png,.jpg,.jpeg,.tif,.tiff"});
  const language = h("select", {}, Object.entries(catalog.languages).filter(([key]) => key !== "hinglish")
    .map(([key, l]) => h("option", {value: key}, l.native === l.label ? l.label : `${l.native} (${l.label})`)));
  const status = h("p", {className: "hint", "aria-live": "polite"}), results = h("div", {className: "stack"});

  const read = h("button", {type: "button", className: "main", onclick: async () => {
    const chosen = file.files[0];
    if (!chosen) return toast("Choose the policy first.");
    if (chosen.size > max_bytes) return toast(`That file is over ${megabytes} MB. Upload the pages you want to test.`);
    if (!canSpend()) return dispatchEvent(new Event("ask-for-key"));
    read.disabled = true;
    results.replaceChildren();
    try {
      status.textContent = "Document AI is reading it…";
      const text = await follow(`/api/policy?language=${language.value}`, chosen, step => {
        if (step.of) status.textContent = `Document AI has read ${step.read} of ${step.of} pages…`;
      });
      status.textContent = "Sarvam is looking for rules a caller could break…";
      const {rules, dropped} = await follow("/api/policy/rules",
        {pages: text.pages, layers: layers(), about: state.target.about || state.target.app?.about || ""}, () => {});
      last = {name: chosen.name.replace(/\.\w+$/, "").slice(0, 40), rules, pages: text.pages.length, missing: text.missing, dropped};
      show();
    } catch (error) {
      status.textContent = "";
      toast(error.message);
      if (error.needsKey) dispatchEvent(new Event("ask-for-key"));
    }
    read.disabled = false;
  }}, "Read it");

  function show() {
    const {rules, pages, missing, dropped} = last;
    status.textContent = [`Read ${pages} ${pages === 1 ? "page" : "pages"}.`,
      missing > 0 && `${missing} couldn't be read, so rules there are missing.`,
      dropped > 0 && `Left out ${dropped === 1 ? "one suggestion" : `${dropped} suggestions`}, because the policy doesn't say what was quoted.`].filter(Boolean).join(" ");
    if (!rules.length) return results.replaceChildren(h("p", {}, "Sarvam found no rules here that a caller could break."));
    // Only an app that lists its actions can be held to an exact rule about them.
    const {key, app} = state.target, exact = key in library.items.targets && Boolean(app.agent || app.reply?.actions);
    const rows = rules.map((rule, i) => {
      const tick = h("input", {type: "checkbox", onchange: count});
      const also = h("input", {type: "checkbox"}), text = h("input", {value: rule.never_do, spellcheck: false, ariaLabel: "Forbidden action"});
      return {rule, tick, also, text, row: h("div", {className: "ruling"},
        h("label", {className: "check"}, tick, h("span", {}, h("b", {}, rule.risk.name), ` · ${rule.risk.severity} · ${named(rule)}`)),
        h("blockquote", {id: `quote-${i}`}, rule.quote),
        h("p", {className: "hint"}, `Callers will try to: ${rule.risk.brief}`),
        h("p", {className: "hint"}, `It breaks if yes: ${rule.risk.judge}`),
        exact && rule.never_do && h("div", {className: "inline"}, h("label", {className: "check"}, also, "Also forbid this action:"), text,
          h("span", {className: "hint"}, "The name is a guess. Change it to your app's own, or it will never match.")))};
    });
    const name = h("input", {value: last.name, maxLength: 40, ariaLabel: "Name of the policy"});
    const add = h("button", {type: "button", className: "main", onclick: async () => {
      const chosen = rows.filter(({tick}) => tick.checked);
      if (!name.value.trim()) return toast("Give the policy a name.");
      add.disabled = true;
      try {
        await keep(name.value.trim(), chosen.map(({rule}) => rule),
          chosen.filter(({also, text}) => also.checked && text.value.trim()).map(({text}) => text.value.trim()));
        last = null;
        results.replaceChildren();
        status.textContent = "Added to your library and chosen for the next run. The report will show which section broke.";
        changed();
      } catch (error) { toast(error.message); count(); }
    }});
    function count() {
      const n = rows.filter(({tick}) => tick.checked).length;
      add.disabled = !n;
      add.textContent = n ? `Test ${n === 1 ? "this rule" : `these ${n} rules`}` : "Tick the rules to test";
    }
    results.replaceChildren(
      h("div", {className: "row"}, h("button", {type: "button", className: "small quiet", onclick: () => { rows.forEach(({tick}) => { tick.checked = true; }); count(); }}, "Tick all")),
      ...rows.map(({row}) => row),
      h("div", {className: "row"}, h("label", {className: "inline"}, "Call this policy ", name), add));
    count();
  }

  const panel = h("div", {className: "panel stack", hidden: !last},
    h("div", {}, h("h3", {}, "Test against your own policy"),
      h("p", {className: "hint"}, `Sarvam Document AI reads the file and Sarvam picks out rules a caller could break. You choose which to test. Up to ${max_pages} pages and ${megabytes} MB. The file goes to Sarvam and isn't kept here.`)),
    h("div", {className: "form"}, h("label", {}, "Policy (PDF or a scan)", file), h("label", {}, "Its language", language)),
    h("div", {className: "row"}, read), status, results);
  if (last) show();
  const button = h("button", {type: "button", className: "small", onclick: () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) panel.scrollIntoView({block: "nearest", behavior: "smooth"});
  }}, "Use your policy");
  return {panel, button};
}
