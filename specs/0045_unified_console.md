# 0045 — One console: the grey-violet shell for notes, review and the core

Status: **built on chassis 0.6.5** (2026-11-07). The window itself is the chassis shell (`kdx ui --shell`,
`/ui/shell.html`); the chassis added it in 0.6.4 and 0.6.5 after this design was written, using the same
layout (ribbon, side list, tabs, bottom panel, inspector, splitters, themes, System and Settings areas).
So the work of this project is not a second GUI but the **declarations** that put assay-wiki in that window.
The original design follows as the record of intent; the section below says what was done and what is left.

Since 0.7.0 the Notes and Review areas are one page, the desk (spec 0049); Trust and the search models stay as
described.

## What is built here

| Area | Module | Side list (tree) | Panels |
| --- | --- | --- | --- |
| Notes | retrieval | folders, lazy per level (`/api/v1/kb/tree`) | notes table with a read view per row, search form (`kb find`), problems, documentation, models (embedder and reranker status docked at the bottom, `kb embed` button) |
| Review | review | cases, open ones first (`/api/v1/review/tree`), badge = open cases | cases table with a detail per case, decide form (`decide`), refresh button |
| Trust | trust | none | tiers, notes by tier, attest form (`trust attest`) |
| System, Settings | chassis | from the chassis | modules, commands, logs, config |

- Declarations are `[ui]` tables in the three `kdx_module.toml` files. Read routes are added to the modules that
  own the data; modules still never import each other. Nothing in the window writes by itself: a decision or an
  attestation is the same `kdx` command with the same typed arguments, and the shell shows the command line.
- `tests/test_console.py` checks that the manifest accepts every declaration, the tree opens one level at a time
  and the routes answer on an empty system.
- Checked in a browser on the container: ribbon and areas, notes table and read view, search (hybrid, through the
  daemon), review and trust panels, models docked at the bottom. `/assay/` (spec 0041) is **switched off** (2026-11-07, `gui` in
  `core.modules.disabled`). When the shell has proved itself, delete `modules/gui`, `tests/test_gui.py` and
  `specs/0041_gui.md`; nothing else depends on them. Its tests still run: they switch the module on themselves.

## Chassis 0.7.4 (2026-11-16)

The project now runs on 0.7.4 (pins, `uv.lock`, manifests and `contracts/kit.json` moved together; `make pin` re-run). The full
suite, `kdx config check`, `kdx contracts check` and `kdx doctor` pass unchanged. The section below is the record of 0.6.6.

## Chassis 0.6.6 (2026-11-07): the findings below are fixed

The project now runs on 0.6.6. Text cells draw, a folder or case chosen in the side list narrows the panel
(`{node}`: `/api/v1/kb/list?under={node}`, `/api/v1/review/case?id={node}`), long trees page (`page_nodes`) and the
phone layout has its bottom bar. Verified in a browser at desktop and 375 px width. The section below is the
record of what was found on 0.6.5.

## Was left for the chassis on 0.6.5 (chassis request 19, delivered in 0.6.6)

Plain text cells fail in the 0.6.5 shell (worked around with `kind = "link"`), a selected tree node is not passed
to the panel it opens (so a folder does not filter the table and a case does not open itself), and the phone
layout overflows. Until those change, picking a folder or a case in the side list opens its panel but does not
narrow it.

## Original design

### Goals

1. One window, one theme, one set of shortcuts. The grey-violet dark theme of `/assay/` is the default.
2. The chassis' own views (modules, commands, logs, config, events, diagnostics, audit) live inside the same
   shell, under **System**, so nobody opens a second page.
3. Every area can be resized, collapsed and (on a wide screen) split, and the sizes are remembered per user.
4. It works from a 1440 px desktop down to a phone, with the same components.

## Layout (desktop)

```
+----+-----------+-----------------------------------+---------+
| R  | Side list |  Tabs                             | Inspector|
| i  |           |  +-----------------------------+  |         |
| b  | rows,     |  | Main surface (note, case,   |  | props,  |
| b  | tree,     |  | model status, core panel)   |  | links,  |
| o  | filters   |  +-----------------------------+  | hash    |
| n  |           |  Bottom panel (command output)    |         |
| .. |           |                                   |         |
| S  |           |                                   |         |
+----+-----------+-----------------------------------+---------+
```

- **Ribbon** (44 px, icons only; expands to ~150 px with labels, pin remembered). Top: Notes, Search, Review
  (badge = open cases), Trust, Models, Health. Bottom: **System** (the chassis) and **Settings**.
- **Side list**: the classic rows of the chosen area (tree of notes, cases, tiers, model rows, core pages).
  Width 130 to 330 px, collapsible.
- **Main surface** with tabs; may be split into two panes (vertical or horizontal).
- **Inspector** (right, optional): properties of the selected item (tier, hash, links, revision and ETag).
- **Bottom panel** (optional): the command that a click ran and its envelope, the way 0041 already shows it.
- **Splitters**: pointer drag, arrow keys (12 px steps), double click resets. Each splitter is a
  `role="separator"` with a label. Sizes, collapsed state, theme and density go to the per-user preferences.

## Responsive

| Width | Behaviour |
| --- | --- |
| 1100 px and up | all columns |
| 700 to 1099 px | ribbon icons only; side list is a drawer on top of the surface; inspector hidden (button) |
| under 700 px | no ribbon; bottom tab bar (Notes, Search, Review, System, Settings); the list is a full screen page with a back button; inspector is a sheet |

Touch targets are at least 40 px under 700 px. No horizontal page scroll; tables scroll inside their panel.

## System area (the chassis inside the shell)

- **Stage 1 (works on chassis 0.6.1):** the System pages are the chassis console (`/ui/`) shown in the main
  surface in a same-origin frame. The shell injects its theme into the frame (see below), so it looks the same.
- **Stage 2 (chassis 0.6.2 and later):** pages are drawn natively from the UI manifest (`GET /api/v1/ui/manifest`;
  panel types table, keyvalue, log, text, form, actions). The frame goes away. Our own modules (models,
  retrieval health, calibration) declare their panels in `kdx_module.toml` `[ui]`, so they appear in the
  shell without GUI code.
- Dangerous controls of the chassis (`Stop daemon`, `Reload config`) stay behind a confirmation and the admin role.

## Themes

Everything is CSS variables on `:root` of the shell. A theme is a small JSON of tokens.

| Token (shell) | Chassis console variable | Meaning |
| --- | --- | --- |
| `--bg` | `--bg` | page |
| `--panel` | `--panel` | side list, inspector |
| `--text` | `--text` | body text |
| `--mut` | `--muted` | secondary text |
| `--line` | `--line` | hairlines and splitters |
| `--acc` | `--accent` | selection, focus, badges |
| `--ok` `--warn` `--bad` | `--ok` `--warn` `--bad` | state colours |

The names are already almost identical, so mapping the shell's theme onto the chassis console is a one-screen
script (stage 1). Built in: **Graphite violet** (default, dark), **Light**, **High contrast**, and
**System** (follows the operating system). The Settings area adds an accent colour picker, density
(compact or comfortable) and font size. Contrast of every text token against its surface is checked in a
test (WCAG AA, 4.5:1; High contrast 7:1).

A theme as a *module of the chassis* is a chassis feature, so it was requested from the chassis (request 18,
delivered in 0.6.4): a theme service that modules and projects fill and that every console reads
(`GET /api/v1/ui/theme`). Until then the theme lives in this project and is applied to the chassis console by
the shell.

## Components to share, built once

Ribbon, side list, tabs, splitter, inspector, bottom panel, drawer/sheet, tooltip, command palette (exists),
toast, empty state, confirm dialog, form field. Icons: one outline set (stroke 1.5), inline SVG, no font.
Strings are Slovak with English fallback; language switch in Settings.

## Keyboard

`Ctrl+K` palette (exists), `Ctrl+B` side list, `Ctrl+Alt+B` inspector, `Ctrl+J` bottom panel,
`Ctrl+\` split, `Ctrl+Tab` next tab, `Alt+1..6` areas, `?` shortcut sheet.

## Rules that do not change (from 0041)

Static page without a secret; the token travels in the URL fragment and the `X-Kdx-Token` header; every
action is a `kdx` command and shows its envelope and the equivalent command line; Review offers only the typed
actions with the exact revision and ETag; settings may tighten and never widen.

## Stages

1. Shell and tokens: ribbon, side list, splitters, tabs, themes, responsive, preferences in the browser
   (`localStorage`), existing 0041 views moved in. Chassis console shown in a frame under System.
2. Preferences on the daemon per user (`/api/v1/ui/prefs`, chassis 0.6.2), Models and Health areas.
3. Manifest-drawn System pages and module panels (needs chassis 0.6.2 or later).
4. Inspector, split panes, shortcut sheet, accessibility pass (keyboard-only walk-through, screen reader labels).

## Acceptance

- At 1440, 1024, 768 and 390 px wide no text is clipped and nothing needs horizontal page scroll.
- Every splitter works with mouse, touch and keyboard, and the layout is restored after a reload.
- All text tokens pass the contrast check in all themes.
- Switching the theme changes the System pages too.
- A keyboard-only run through Notes, Review and System succeeds.

## Open questions

- Frame (stage 1) or wait for 0.6.2 for System? A frame is quick but two documents in one window.
- Is a React app (`kdx init --ui react`) worth it for the editor and the note graph, or does the plain
  static shell stay enough?
- Should the System area be hidden for viewer tokens (they cannot use it anyway)?
