"""Project settings. Only an authenticated read supplies the editor and its values."""


def page():
    import server
    return server.shell("Settings", "/settings", dialog())


def dialog():
    return """
<dialog id="prefs-page" closedby="any" aria-labelledby="prefs-title">
  <header>
    <h1 id="prefs-title">Settings</h1>
    <span id="prefs-status" role="status" aria-live="polite">Checking the owner session…</span>
    <button type="button" class="quiet" id="prefs-close" aria-label="Close settings" title="Close settings (Esc)">×</button>
  </header>
  <div id="prefs-error" role="alert" hidden></div>
  <button type="button" id="prefs-retry" hidden>Try again</button>
  <div id="prefs-editor"></div>
  <footer>
    <a href="/manual">Manual</a>
    <button type="button" class="quiet" id="sign-out">Sign out in this browser</button>
  </footer>
</dialog><noscript>Enable JavaScript to edit settings.</noscript>"""


def devices_box(devices, here):
    """The signed-in browsers (owner.browsers), without a button for the one that asks: the foot of the dialog signs it out."""
    import time
    day = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))  # noqa: E731
    rows = "".join(f'<li>{d["label"]} <span class="muted small">{d["id"]} · signed in {day(d["paired"])} · last seen {day(d["seen"])}</span> '
                   + ("<b>this browser</b>" if (here or "").startswith(d["id"]) else f'<button type="button" class="quiet" data-device="{d["id"]}" aria-label="Sign out {d["label"]} {d["id"]}">Sign out</button>') + "</li>"
                   for d in devices or ())
    return ('<fieldset id="prefs-devices" class="prefs-row" data-local><legend>Signed-in browsers</legend>'
            + (f'<span class="muted small">Sign out ends that browser’s session at once. In a terminal: <code>lab devices</code>.</span><ul>{rows}</ul>' if devices is not None else
               '<span class="muted small">This Lab cannot list them, because its private folder is not safe or cannot be written. Every sign-in ends when it restarts.</span>') + "</fieldset>")


def editor(devices=None, here=None):
    sections = ("General", "Agents", "Machines", "Schedule", "Privacy", "Appearance", "Advanced")
    nav = "".join(f'<a href="#prefs-{name.lower()}">{name}</a>' for name in sections)
    bar = """<div id="lab-appearance" class="prefs-row" data-local></div><fieldset class="prefs-row" data-local>
      <legend>Top bar</legend>
      <span class="muted small">Applies immediately in this browser.</span>
      <label><input type="radio" name="bar-mode" value="pics"> Pictures only</label>
      <label><input type="radio" name="bar-mode" value="auto"> Text when it fits</label>
      <button type="button" class="quiet" data-bar-reset aria-label="Reset top bar to pictures only">Reset</button>
    </fieldset>
    <fieldset id="prefs-shortcuts" class="prefs-row" data-local>
      <legend>Keyboard shortcuts</legend>
      <span class="muted small">Changes apply immediately in this browser. Choose Off to release a key. Shortcuts pause while you type.</span>
      <div data-keys></div>
      <button type="button" class="quiet" data-reset-keys>Reset all shortcuts</button>
      <span role="status" class="small"></span>
    </fieldset>"""
    groups = "".join(f'<section aria-labelledby="prefs-{name.lower()}"><h2 id="prefs-{name.lower()}">{name}</h2>'
                     f'<div data-group="{name}"></div>{bar if name == "Appearance" else devices_box(devices, here) if name == "Privacy" else ""}</section>' for name in sections)
    return f"""
<div class="prefs-layout">
  <div class="prefs-index">
    <label for="prefs-query">Search settings</label>
    <input id="prefs-query" type="search" autocomplete="off" placeholder="Name or description">
    <span id="prefs-count" class="muted small" role="status"></span>
    <nav aria-label="Settings sections">{nav}</nav>
  </div>
  <form id="prefs-form" autocomplete="off" novalidate>
    <fieldset id="prefs-fields"><legend class="muted small">Changes are saved automatically.</legend>
      {groups}
    </fieldset>
    <p id="prefs-none" hidden>No matching settings. <button type="button" class="quiet" data-clear>Clear search</button></p>
    <div class="prefs-actions">
      <span id="prefs-changes" class="small" role="status"></span>
      <button type="button" class="quiet" id="prefs-reload">Reload saved settings</button>
    </div>
  </form>
</div>"""
