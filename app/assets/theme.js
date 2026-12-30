// Runs before stylesheets so the first paint uses the saved appearance.
(() => {
  const root = document.documentElement.dataset;
  let project = root.colors;
  const key = "lab-appearance", system = matchMedia("(prefers-color-scheme: dark)");
  const schemes = ["Zinc", "Chat", "Grove", "Ocean", "Ember", "Iris"];
  const modes = ["System", "Dark", "Light", "Desk Hybrid"];
  const styles = ["Compact", "Portraits", "Monogram"];
  let host, themes, modesGroup, cast, contrast, state;

  function apply(value) {
    state = {
      scheme: value?.scheme === "Project" || schemes.includes(value?.scheme) ? value.scheme : project === "current" ? "Zinc" : "Project",
      cast: styles.includes(value?.cast) ? value.cast : "Portraits",
      mode: modes.includes(value?.mode) ? value.mode : "System",
      contrast: value?.contrast === true
    };
    const custom = state.scheme !== "Project";
    root.colors = custom ? state.scheme.toLowerCase() : project;
    root.theme = custom ? (state.mode === "System" ? (system.matches ? "dark" : "light")
      : state.mode === "Desk Hybrid" ? "desk" : state.mode.toLowerCase())
      : project === "desk" ? "desk" : "dark";
    root.castStyle = state.cast.toLowerCase();
    root.contrast = state.contrast ? "high" : "normal";
    if (host) {
      for (const input of themes) input.checked = input.value === state.scheme;
      const mode = custom ? state.mode : project === "desk" ? "Desk Hybrid" : "Dark";
      for (const input of modesGroup) input.checked = input.value === mode;
      cast.value = state.cast;
      contrast.checked = state.contrast;
    }
  }

  function restore() {
    try { apply(JSON.parse(localStorage.getItem(key))); }
    catch { apply(null); }
  }
  restore();
  system.addEventListener("change", () => apply(state));
  addEventListener("storage", event => {
    if (event.key === key || event.key === null) restore();
  });
  function mount() {
    const target = document.getElementById("lab-appearance");
    if (!target || target === host || target.closest("[data-agent]")) return;
    host = target;
    function radios(title, name, choices) {
      const group = document.createElement("fieldset"), legend = document.createElement("legend");
      legend.textContent = title;
      group.append(legend);
      host.append(group);
      return choices.map(choice => {
        const label = document.createElement("label"), input = document.createElement("input"), caption = document.createElement("span");
        input.type = "radio";
        input.name = name;
        input.value = choice;
        caption.textContent = choice === "Project" ? "Project default" : choice;
        label.append(input, caption);
        group.append(label);
        return input;
      });
    }
    modesGroup = radios("Color scheme", "lab-mode", modes);
    themes = radios("Theme in this browser", "lab-theme", ["Project", ...schemes]);
    const portraits = document.createElement("label");
    cast = document.createElement("select");
    for (const style of styles) cast.add(new Option(style, style));
    portraits.append("Cast", cast);
    host.append(portraits);
    const label = document.createElement("label");
    contrast = document.createElement("input");
    contrast.type = "checkbox";
    label.append(contrast, "High contrast");
    host.append(label);
    apply(state);
    host.addEventListener("change", event => {
      const field = event.target;
      if (![...themes, ...modesGroup, cast, contrast].includes(field)) return;
      const mode = modesGroup.includes(field) ? field.value : state.mode;
      const scheme = themes.includes(field) ? field.value : modesGroup.includes(field) && state.scheme === "Project" ? "Zinc" : state.scheme;
      apply({scheme, mode, cast: cast.value, contrast: contrast.checked});
      try { localStorage.setItem(key, JSON.stringify(state)); } catch {}
    });
  }
  document.addEventListener("lab-project-colors", event => {
    if (event.detail === project || !["current", "slate", "oak", "desk"].includes(event.detail)) return;
    project = event.detail;
    restore();
  });
  document.addEventListener("lab-settings-mounted", mount);
  document.addEventListener("DOMContentLoaded", () => {
    for (const name of document.querySelectorAll("body > .bar .pp-t")) {
      const button = name.closest(".pp");
      if (button) button.dataset.initials = name.firstChild.textContent.trim().slice(0, 2).toUpperCase();
    }
    mount();
  });
})();
