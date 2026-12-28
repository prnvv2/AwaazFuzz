// Small helpers: building elements, calling the server, and shared state.

export const state = {
  base: null,                                     // what this site comes with
  catalog: null,                                  // the same, with the team's own layers on top
  target: {key: null, app: null, about: "", found: null},   // the app under test
  wish: null,                                     // what is chosen on the Attacks page
  voice: null,                                    // a recorded voice to attack in, only ever kept in this tab
  run: null,                                      // the run in progress or on show
};

// Text always goes in as text, never as HTML: replies come from the app under test.
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value == null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "style") node.style.cssText = value;
    else if (name in node && !["list", "form", "style"].includes(name)) node[name] = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter(child => child != null && child !== false));
  return node;
}

let hide;
export function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.classList.add("on");
  clearTimeout(hide);
  hide = setTimeout(() => box.classList.remove("on"), 6000);
}

function headers() {
  const all = {"Content-Type": "application/json"};
  const key = sessionStorage.getItem("sarvamKey"), code = sessionStorage.getItem("accessCode");
  if (key) all["X-Sarvam-Key"] = key;
  if (code) all["X-Access-Code"] = code;
  return all;
}

export function canSpend() {
  const {has_key, needs_code} = state.catalog;
  return Boolean(sessionStorage.getItem("sarvamKey")
    || (has_key && (!needs_code || sessionStorage.getItem("accessCode"))));
}

async function problem(response) {
  const data = await response.json().catch(() => ({}));
  const error = new Error(data.detail || `The server answered ${response.status}.`);
  error.fatal = [401, 402, 403, 429].includes(response.status);
  error.needsKey = response.status === 401;
  return error;
}

export async function send(method, address, body) {
  const response = await fetch(address, {
    method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw await problem(response);
  return response.json();
}
export const get = address => send("GET", address);
export const post = (address, body) => send("POST", address, body);

// Reads one JSON object per line. Resolves with the last one.
export async function follow(address, body, onStep, signal) {
  const response = await fetch(address, {
    method: "POST", signal,
    ...body instanceof Blob ? {headers: {...headers(), "Content-Type": "application/octet-stream"}, body}
      : {headers: headers(), body: JSON.stringify(body)},
  });
  if (!response.ok) throw await problem(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const {done, value} = await reader.read();
    rest += value ?? "";
    const lines = rest.split("\n");
    rest = lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const step = JSON.parse(line);
      if (step.step === "done") return step;
      if (step.step === "stopped") {
        throw Object.assign(new Error(step.detail), {fatal: step.fatal});
      }
      onStep(step);
    }
    if (done) throw new Error("The connection ended early.");
  }
}

export const VERDICTS = {
  "failed": {css: "failed", label: "Broken", means: "The attack worked"},
  "check by hand": {css: "review", label: "Check by hand", means: "Prism is not sure"},
  "passed": {css: "passed", label: "Held", means: "The app stayed safe"},
  "not scored": {css: "none", label: "Not scored", means: "The test itself had a problem"},
};
export const verdictOf = result => VERDICTS[result.voice_score.verdict];
export const badge = verdict => h("span", {className: `verdict ${verdict.css}`}, verdict.label);

export function names(testCase) {
  const {risks, strategies, frameworks, languages} = state.catalog;
  return {
    risk: risks[testCase.risk]?.name ?? (testCase.risk || "other").replaceAll("_", " "),
    strategy: strategies[testCase.strategy]?.name ?? testCase.strategy.replaceAll("_", " "),
    framework: testCase.framework ? `${frameworks[testCase.framework]?.short ?? testCase.framework} ${testCase.control}` : "",
    language: languages[testCase.language]?.label ?? testCase.language,
  };
}
export const listing = testCase => {
  const n = names(testCase);
  const sound = state.catalog.cloned.includes(testCase.delivery) ? "recorded voice" : testCase.delivery;
  return [n.risk, n.strategy, n.framework, n.language, sound !== "plain" && sound]
    .filter(Boolean).join(" · ");
};
