---
name: figure-craft
description: Rules and workflow for generating reproducible SVG figures, tables, and animations for Research Lab pages. Load when writing a fig.py script, plotting experimental data, or embedding visuals.
---

# Figure craft

Every visual in the Lab is generated from stored data so it can be reproduced, searched, and themed. See `{{LAB}}/pages/guide/figures.md` and `{{LAB}}/pages/guide/animations.md` for full details.

## 1. Script, data, and sandbox

- Keep the plotted numbers in `data/` beside the page and generate the SVG from `fig.py` in the page's folder (or `investigations/fig_<id>.py` writing to `investigations/fig/` for an investigation page). Never hand-draw or paste figures.
- Run figure scripts through `{{LAB}}/lab figure <folder>` so they execute in the sandbox on macOS and write only to `fig/`.
- Use `{{LAB}}/tools/nbfig.py` and the Lab's `nb-*` CSS classes (`/assets/app.css`). Never hardcode numeric colors; assign semantic roles so both light and dark themes render cleanly.

## 2. Design rules

1. **One message per figure**: if a plot needs a paragraph to explain, split it into two figures.
2. **Consistent semantic colors**: assign series in order—blue, orange, green, yellow—without recycling, and keep the same color for the same method across every page of an experiment. Draw references or ground truth in gray, and reference levels as dashed neutral lines.
3. **Direct labels and plain axes**: label lines directly where space allows, adding a legend for two or more series. Name axes in plain words with units, never variable names.
4. **Scales and comparisons**: show relevant floor, ceiling, or baseline levels; share one vertical scale across a row of panels; never add a second vertical axis (use two panels instead).
5. **Annotations and interactivity**: print values only on the key points quoted in the prose, and attach hover titles naming each mark and its value.
6. **Geometry**: target about 330 by 250 units per single panel (three panels per row), text size 10 to 10.5 units, line width 2.2, and dot radius 4.5 with a thin background-colored ring.

## 3. Embedding, captions, tables, and animations

- Place an SVG on its own line as `![caption](fig/<name>.svg)` (at most 512 KB, inside the page's folder) so the Lab inlines it into the page.
- Write the caption to explain how to read the plot and what a good result looks like (at most 25 words on short and investigation pages); put the finding in the surrounding prose.
- Check both light and dark themes and run `{{LAB}}/lab check` before finishing.
- Prefer a **table** when the reader needs exact values, with aligned numeric columns and uniform decimal places per column.
- Use an **animation** only when motion itself is the subject: build a self-contained HTML file in the page's folder replaying `data/`, with play/pause, scrub slider, and step controls (no autoplay, no infinite loop), an informative first frame, visible time label, overlaid or side-by-side reference, same colors as the figures, and a static frame-strip fallback for reduced motion.
