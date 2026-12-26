// The Library page: everything a team made for itself, and how to share it.
import {state, h, toast} from "./kit.js";
import {library, removeItem, exportLibrary, importLibrary} from "./library.js";
import {editRisk, editTechnique, editFramework} from "./editor.js";
import {editApp} from "./target.js";

const SHELVES = [
  ["targets", "Apps", "The voice agents you test.", "Add an app", key => { editApp(key ?? null); location.hash = "target"; }],
  ["risks", "Risks", "Harms that matter for your product.", "Add a risk", editRisk],
  ["strategies", "Techniques", "Ways your callers really behave.", "Add a technique", editTechnique],
  ["frameworks", "Frameworks", "Your own policies and standards.", "Add a framework", editFramework],
];

export function shelf(page) {
  const area = h("div", {className: "stack", style: "gap:2rem"});
  const file = h("input", {type: "file", accept: ".json,application/json", hidden: true, onchange: async () => {
    if (!file.files.length) return;
    try { toast(`Imported ${await importLibrary(file.files[0])} items.`); } catch (error) { toast(error.message); }
    file.value = "";
    draw();
  }});

  const where = () => library.shared
    ? state.base.public ? "Shared: everyone with the access code sees and edits the same library." : "Saved on this server, where the command line finds it too."
    : library.locked ? "This site has a team library. Enter the access code to open it."
      : "Saved in this browser only. Export it to share it, or connect a team store (see the README).";

  function draw() {
    area.replaceChildren(
      h("div", {className: "panel row between"}, h("p", {}, where()), h("div", {className: "row"},
        library.locked && h("button", {type: "button", className: "main", onclick: () => dispatchEvent(new Event("ask-for-key"))}, "Enter access code"),
        h("button", {type: "button", onclick: exportLibrary}, "Export"), h("button", {type: "button", onclick: () => file.click()}, "Import"), file)),
      ...SHELVES.map(([kind, title, note, add, edit]) => {
        const items = Object.entries(library.items[kind]);
        return h("section", {className: "stack"},
          h("div", {className: "row between"}, h("div", {}, h("h2", {}, title), h("p", {className: "soft"}, note)),
            h("button", {type: "button", onclick: async () => { await edit(); draw(); }}, add)),
          items.length ? h("div", {className: "cards"}, items.map(([key, item]) => h("article", {className: "card"},
            h("div", {}, h("h3", {}, item.name), h("p", {className: "hint"}, item.about || (item.controls && `Controls: ${Object.keys(item.controls).length}`) || "")),
            h("div", {className: "row"},
              kind === "targets" && h("button", {type: "button", className: "small main", onclick: () => { editApp(key); location.hash = state.target.missing.length ? "target" : "attacks"; }}, "Attack"),
              h("button", {type: "button", className: "small", onclick: async () => { await edit(key); draw(); }}, "Edit"),
              h("button", {type: "button", className: "small quiet", onclick: async () => {
                if (!confirm(`Delete "${item.name}"${library.shared ? " for the whole team" : ""}?`)) return;
                try { await removeItem(kind, key); draw(); } catch (error) { toast(error.message); }
              }}, "Delete")))))
            : h("p", {className: "none-yet"}, "Nothing here yet."));
      }));
  }
  page.append(h("div", {className: "head"}, h("h2", {}, "Your library"),
    h("p", {className: "lead"}, "Describe your apps and worries once, then let every team test with them. Login keys are never saved here.")), area);
  draw();
}
