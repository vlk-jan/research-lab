// Runs before stylesheets so the first paint uses the saved appearance.
(() => {
  const root = document.documentElement.dataset;
  let project = root.colors;
  const key = "lab-appearance", system = matchMedia("(prefers-color-scheme: dark)");
  const schemes = ["Zinc", "Chat", "Grove", "Ocean", "Ember", "Iris", "Catppuccin", "Nord", "Dracula", "Solarized"];
  const modes = ["System", "Dark", "Light", "Desk Hybrid"];
  const styles = ["Compact", "Portraits", "Monogram"];
  const projectNames = {current: "Classic charcoal", slate: "Night slate", oak: "Lamp and oak", desk: "Lit desk"};
  const darkOnly = scheme => scheme === "Nord" || scheme === "Dracula";
  let projectCaption, paletteLabel, modeLabel;
  let host, themes, modesGroup, cast, contrast, state;

  function apply(value) {
    const previous = schemes.includes(value?.scheme) ? value.scheme : "Zinc";
    const follow = value?.scheme === "Project" || (!schemes.includes(value?.scheme) && project !== "current");
    const mode = modes.includes(value?.mode) ? value.mode : "System";
    const light = mode === "Light" || (mode === "System" && !system.matches);
    const darkScheme = schemes.includes(value?.darkScheme) ? value.darkScheme : previous;
    const preferred = schemes.includes(value?.lightScheme) ? value.lightScheme : previous;
    const lightScheme = darkOnly(preferred) ? "Zinc" : preferred;
    const scheme = follow ? "Project" : light ? lightScheme : darkScheme;
    state = {
      scheme, mode, lightScheme, darkScheme,
      cast: styles.includes(value?.cast) ? value.cast : "Compact",
      contrast: value?.contrast === true
    };
    root.colors = follow ? project : scheme.toLowerCase();
    root.theme = follow ? (project === "desk" ? "desk" : "dark")
      : mode === "Desk Hybrid" ? "desk" : light ? "light" : "dark";
    root.castStyle = state.cast.toLowerCase();
    root.contrast = state.contrast ? "high" : "normal";
    if (host) {
      for (const input of themes) input.checked = input.value === state.scheme;
      projectCaption.textContent = "Follow project · " + projectNames[project];
      modeLabel.textContent = follow ? "Mode · controlled by the project" : "Mode";
      const lightName = lightScheme === "Catppuccin" ? "Catppuccin Latte" : lightScheme;
      const darkName = darkScheme === "Catppuccin" ? "Catppuccin Mocha" : darkScheme;
      paletteLabel.textContent = follow ? "Choose a personal theme to set the mode in this browser."
        : "Light · " + lightName + "   /   Dark · " + darkName;
      for (const input of modesGroup) {
        input.checked = follow ? input.value === (project === "desk" ? "Desk Hybrid" : "Dark") : input.value === mode;
        input.disabled = follow;
      }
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
      if (name === "lab-mode") modeLabel = legend;
      group.append(legend);
      host.append(group);
      return choices.map(choice => {
        const label = document.createElement("label"), input = document.createElement("input"), caption = document.createElement("span");
        input.type = "radio";
        input.name = name;
        input.value = choice;
        if (choice === "Project") projectCaption = caption;
        else if (choice === "Catppuccin") caption.textContent = "Catppuccin · Latte / Mocha";
        else caption.textContent = choice + (darkOnly(choice) ? " · Dark" : "");
        label.append(input, caption);
        group.append(label);
        return input;
      });
    }
    modesGroup = radios("Mode", "lab-mode", modes);
    themes = radios("Theme in this browser", "lab-theme", ["Project", ...schemes]);
    paletteLabel = document.createElement("small");
    host.append(paletteLabel);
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
      const next = {...state, cast: cast.value, contrast: contrast.checked};
      if (modesGroup.includes(field)) next.mode = field.value;
      if (themes.includes(field)) {
        next.scheme = field.value;
        if (field.value !== "Project") {
          if (darkOnly(field.value)) next.mode = "Dark";
          const light = next.mode === "Light" || (next.mode === "System" && !system.matches);
          if (light) next.lightScheme = field.value;
          else next.darkScheme = field.value;
        }
      }
      apply(next);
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
