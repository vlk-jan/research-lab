"""Project settings. Only an authenticated read supplies the editor and its values."""


def page():
    import server
    return server.shell("Settings", "/settings", """
<div id="prefs-page">
  <h1>Settings</h1>
  <p class="muted">Changes apply to this project. For the cast, rules and reviews, see the <a href="/manual">Manual</a>.</p>
  <p id="prefs-status" role="status" aria-live="polite">Checking the owner session…</p>
  <p id="prefs-error" role="alert" hidden></p>
  <button type="button" id="prefs-retry" hidden>Try again</button>
  <noscript>Enable JavaScript and open the owner address printed by <code>lab serve</code> to edit settings.</noscript>
  <button type="button" class="quiet" id="sign-out">Sign out in this browser</button>
  <div id="prefs-editor"></div>
</div>""")


def editor():
    sections = ("General", "Agents", "Machines", "Schedule", "Privacy", "Appearance", "Advanced")
    nav = "".join(f'<a href="#prefs-{name.lower()}">{name}</a>' for name in sections)
    bar = """<fieldset class="prefs-row" data-local>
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
                     f'<div data-group="{name}"></div>{bar if name == "Appearance" else ""}</section>' for name in sections)
    return f"""
<div class="prefs-layout">
  <div class="prefs-index">
    <label for="prefs-query">Search settings</label>
    <input id="prefs-query" type="search" autocomplete="off" placeholder="Name or description">
    <span id="prefs-count" class="muted small" role="status"></span>
    <nav aria-label="Settings sections">{nav}</nav>
    <a href="/manual">Manual</a>
  </div>
  <form id="prefs-form" autocomplete="off" novalidate>
    <fieldset id="prefs-fields"><legend class="muted small">Reset restores the saved value of a project setting.</legend>
      {groups}
    </fieldset>
    <p id="prefs-none" hidden>No matching settings. <button type="button" class="quiet" data-clear>Clear search</button></p>
    <div class="prefs-actions">
      <span id="prefs-changes" class="small" role="status"></span>
      <button type="button" class="quiet" id="prefs-reload">Reload saved settings</button>
      <button type="submit" id="prefs-save" disabled>Save changes</button>
    </div>
  </form>
</div>"""
