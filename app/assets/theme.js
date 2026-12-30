// Runs before stylesheets so the first paint uses the saved appearance.
(() => {
  const root = document.documentElement.dataset;
  let project = root.colors;
  const key = "lab-appearance", system = matchMedia("(prefers-color-scheme: dark)");
  const schemes = ["Zinc", "Chat", "Grove", "Ocean", "Ember", "Iris"];
  const modes = ["System", "Dark", "Light", "Desk Hybrid"];
  const styles = ["Compact", "Portraits", "Monogram"];
  let host, scheme, mode, cast, contrast, state;

  function apply(value) {
    state = {
      scheme: value?.scheme === "Project" || schemes.includes(value?.scheme) ? value.scheme : project === "current" ? "Zinc" : "Project",
      cast: styles.includes(value?.cast) ? value.cast : "Compact",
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
      scheme.value = state.scheme;
      mode.value = custom ? state.mode : project === "desk" ? "Desk Hybrid" : "Dark";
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
    function select(label, choices) {
      const field = document.createElement("label"), input = document.createElement("select");
      for (const choice of choices) input.add(new Option(choice, choice));
      field.append(label, input);
      host.append(field);
      return input;
    }
    scheme = select("Palette", ["Project", ...schemes]);
    mode = select("Mode", modes);
    cast = select("Cast", styles);
    const label = document.createElement("label");
    contrast = document.createElement("input");
    contrast.type = "checkbox";
    label.append(contrast, "High contrast");
    host.append(label);
    apply(state);
    host.addEventListener("change", event => {
      if (![scheme, mode, cast, contrast].includes(event.target)) return;
      if (event.target === mode && scheme.value === "Project") scheme.value = "Zinc";
      apply({scheme: scheme.value, mode: mode.value, cast: cast.value, contrast: contrast.checked});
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
