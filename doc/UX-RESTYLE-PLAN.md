# UI restyle plan: Teleprompter visual language for the transcriber GUI

Implementation plan for moving the Portable WAV/Media Transcriber GUI to the Nilvarcus Teleprompter identity specified in [UX-DESIGN.md](UX-DESIGN.md). **Status:** implemented and verified via automated tests; visual acceptance remains manual. Companion gap register: [UX-AUDIT.md](UX-AUDIT.md).

## Goal

Make the transcriber look like the rest of the Nilvarcus suite — black stage, white type, Nilvarcus Red signal, hard 0px geometry, Inter display/body with DM Mono technical labeling — without changing behavior, layout, copy, persistence or keyboard contracts. Static restyle only: no personalization, presets or `settings.json` changes.

## Non-goals and scope boundaries

- No signal hue presets, density modes, identity settings, theme picker or persisted appearance preferences.
- No light theme, transparency, glass, gradients, shadows, animation or ambient grid.
- No layout, bounds, copy, flow, keyboard or behavior changes; window stays 820×620, minimum 620×440, settings 440×190.
- No restyling of native Tk `messagebox` dialogs.
- No new features or settings fields; `app_storage.py` settings schema is untouched.
- No changes to `transcribe_wav.py`, engines, packaging manifests or CLI.

## Approach

All appearance values stay in `ui_theme.py` (`Theme`). Widgets keep consuming `Theme.*` and `keyboard_control`; the work replaces token values, adds the missing tokens, re-points widget parameters and adds two tiny helpers (button hover label color; tab selection text color). Widgets, grid rows, geometry, states and copy strings are untouched.

### Phase 0 — Baseline (read-only)

1. Run the existing test suite and record results: the tests are standalone `unittest`/`pytest` files under `tests/` (UI tests: `test_batch_ui.py`, `test_record_ui.py`, `test_app_storage.py`).
2. Capture before screenshots: Record, Library (empty + selected row), Batch, Settings dialog at 820×620 and 620×440.
3. Record the gap checklist from `UX-AUDIT.md` as the migration checklist.

### Phase 1 — Tokens and theme helpers (`ui_theme.py`)

1. Replace token values per `UX-DESIGN.md`: black surfaces (`BG_WINDOW`, `BG_SURFACE`, `BG_ENTRY` `#000000`; `BG_PANEL_RAISED` `#0A0A0A`; `DIVIDER` `#262626`), red accent family (`ACCENT #FF2D2D`, `ACCENT_HOVER #FF5A5A`), secondary controls (`BTN_SURFACE #000000`, `BTN_SURFACE_HOVER #141414`, `GREY #0A0A0A`, `GREY_HOVER #141414`), text (`TEXT_BRIGHT #FFFFFF`, `TEXT_SECONDARY #B8B8B8`, `TEXT_DIM #949494`), semantics (`GREEN #6EE787`, `AMBER #FFB000`, `RED #FF2D2D`, `RED_HOVER #FF5A5A`).
2. Add new tokens: `ACCENT_TINT #260707`, `ACCENT_LINE #991B1B`, `BORDER_STRONG #999999`, `FOCUS #FF2D2D`, `ON_ACCENT #000000`, `TEXT_DISABLED #5C5C5C`.
3. Set `RADIUS_PANEL = 0` and `RADIUS_CONTROL = 0` (keep the tokens). Set `FONT_FAMILY = "Inter"`; retune font tokens to the UX-DESIGN table (Inter title 16 bold / body 12; DM Mono subtitle 11 bold, small 10, button 11 bold, button-small 10 bold, row 11); add `FONT_LOG` and `FONT_TIMER` (`DM Mono` 11 / 20 bold).
4. Update `keyboard_control`: `highlightthickness=2`, `highlightcolor=Theme.FOCUS`, `highlightbackground` from the widget fill; keep all traversal/activation/scroll behavior identical.
5. Add helpers in `ui_theme.py`:
   - `attach_hover_text_color(widget, normal=Theme.TEXT_BRIGHT, hover=Theme.ON_ACCENT)` — `<Enter>`/`<Leave>` reconfigure of `text_color` for destructive/red-hover buttons (additive binds so `keyboard_control` binds stay intact).
   - `sync_tab_text_colors(tabview)` — sets selected tab button `text_color=Theme.ON_ACCENT` and unselected `Theme.TEXT_DIM` in `tabview._segmented_button._buttons_dict`; wired to the tabview change and called after programmatic `set()`.
6. Token invariant tests (new, pure): all radii resolve to `0`; surfaces are black; accent/semantics fixed values; intended contrast pairs meet 4.5:1 (black on `ACCENT`, black on `ACCENT_HOVER`, text tokens on black).

### Phase 2 — Shared chrome (`transcribe_gui.pyw`)

1. Header: flat black (`BG_SURFACE`), `corner_radius=0`, 1px `DIVIDER` bottom border; title `FONT_TITLE`; Settings secondary outlined (`BTN_SURFACE` fill, `BORDER_STRONG` 1px, `TEXT_BRIGHT` label, hover `BTN_SURFACE_HOVER`).
2. Tabview: `CTkTabview` square (`corner_radius=0`), segment colors from tokens; wire `command` and programmatic `set()` to `sync_tab_text_colors`; keep `keyboard_control` loop over `_buttons_dict`.
3. Panels: `_section` and `main_frame`/Record/Library panels become square black frames with 1px `DIVIDER` border; add the 2px `TEXT_BRIGHT` top-rule strip as the first row inside framed panels (grid row shifts only inside those frames).
4. Scrollbars: `options_scroll`/`library_list` use `scrollbar_fg_color=Theme.BG_WINDOW`, `scrollbar_button_color=Theme.DIVIDER`, `scrollbar_button_hover_color=Theme.BORDER_STRONG`; `corner_radius=0`.

### Phase 3 — Screens

1. **Batch** (`transcribe_gui.pyw`): entry/menus black fill + 1px `DIVIDER` + square, arrow blocks `GREY`/`GREY_HOVER`, dropdown colors from tokens, placeholder `TEXT_DIM`; VTT checkbox square 17×17 (`corner_radius=0`, `BORDER_STRONG` border, `ACCENT` fill, `ON_ACCENT` checkmark, `TEXT_SECONDARY` label); Transcribe primary white fill/black label/red hover; Cancel state uses secondary outlined tokens in the existing configure calls; progress bar square 10px black track + `DIVIDER` border + red fill; log textbox square black + 1px `DIVIDER` + `FONT_LOG` `TEXT_SECONDARY`; save-error strip gets a 2px `RED` left strip (text stays red).
2. **Record** (`record_ui.py`): controls and transcript panels square framed black; Record primary white fill/black label/red hover; Discard/Retry secondary outlined with `TEXT_DISABLED` disabled state; timer `FONT_TIMER`; level meter square 8px, tokens unchanged (`BG_ENTRY`/`GREEN`/`AMBER`/`RED`); Copy transcript secondary outlined small; transcript textbox square black + `DIVIDER` + Inter 12 `TEXT_BRIGHT`; status/hints use `TEXT_SECONDARY`/`TEXT_DIM`, warnings `AMBER`/`RED` text only.
3. **Library** (`record_ui.py`): left panel framed black; rows become square composite rows (2px left rule strip + row button) with default `BG_PANEL_RAISED` / hover `#141414` and selected `ACCENT_TINT` / 2px `ACCENT` rule / `TEXT_BRIGHT`; selection update in `_select_library` and row construction in `_draw_library` configure both parts; Delete destructive outlined (red border/text, hover `RED_HOVER` + black label via `attach_hover_text_color`); Copy secondary outlined; Load more secondary outlined with `TEXT_DISABLED` when disabled; preview textbox square black + `DIVIDER`; empty state stays dim centered.
4. **Settings** (`transcribe_gui.pyw`): Toplevel background `BG_WINDOW`; panel square black with `border_width=2`, `border_color=Theme.TEXT_BRIGHT`; device menu styled as Batch inputs; labels `FONT_SMALL` `TEXT_DIM`/uppercase; Save primary white fill/black label/red hover; Cancel secondary outlined; error/status text `RED`; geometry and modal behavior unchanged.
5. **Dialog buttons:** confirm dialog copy/parent unchanged; `messagebox` untouched.

### Phase 4 — Font bundling and packaging

1. Add `assets/fonts/Inter-*.ttf` and `assets/fonts/DMMono-*.ttf` (only the weights used: Inter regular/bold, DM Mono regular/bold) with their license files.
2. Register fonts at startup (before building widgets) from the bundled asset directory; fall back to system `Segoe UI`/`Consolas` when a file or registration is unavailable, with no network fetch.
3. `Transcribe_GUI.spec`: include `assets/fonts` in `datas`; verify the packaged exe resolves font paths from `sys._MEIPASS` (frozen) and source tree (dev).
4. Confirm every `FONT_*` tuple resolves to an available family at runtime and the UI never raises on a missing font asset.

### Phase 5 — Verification, docs and cleanup

1. Run the full existing test suite unchanged in behavior; add the token invariant tests from Phase 1.
2. Screenshot after state at 820×620 and 620×440 (Record, Library empty/selected, Batch, Settings); compare against `UX-DESIGN.md`.
3. Verify minimum-size wrapping/resize behavior (`_resize_batch_regions`, options scroller, status wrapping) is visually unchanged.
4. Update `doc/README.md` index links (already added in the doc pass); add a stale-screenshot note to `doc/user-guide.md` (`App-Picture.png` predates Record/Library/Batch and the restyle); add a CHANGELOG "Changed" entry under the unreleased version.
5. Confirm no color literal exists outside `ui_theme.py` (`#93C5FD` focus value removed; log font no longer hard-coded) and no non-zero `corner_radius` remains in `transcribe_gui.pyw`/`record_ui.py`.
6. Update `UX-AUDIT.md` status note to say the target is implemented and verified.

## Verification summary

| Layer | Check |
| --- | --- |
| Pure tokens | `Theme` radii all `0`; black surfaces; fixed accent/semantic hexes; contrast assertions |
| UI tests | Existing `tests/test_batch_ui.py`, `tests/test_record_ui.py`, `tests/test_app_storage.py` pass without behavior edits; `mic_level` color assertions resolve through `Theme` tokens |
| Visual | After screenshots at 820×620 and 620×440 show the Teleprompter system; no rounded corners, no blue, no white-on-red |
| Keyboard | Tab traversal, Return/space activation, arrow-key menu selection, focus-scroll and 2px red focus outline work on every control, including disabled states |
| Layout | Window sizes, tab panel arrangement, settings 440×190 and options-scroll behavior unchanged |
| Packaging | Rebuilt exe bundles/registers Inter and DM Mono; missing assets fall back without crashing |
| Docs | `doc/README.md` links the three UX docs; `user-guide.md` notes stale screenshots; CHANGELOG updated |

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| CTkButton single `text_color` breaks contrast on red hover | Primary buttons use black text always; destructive hover swaps label to `ON_ACCENT` through `attach_hover_text_color` |
| CTkTabview single `text_color` makes selected red tab unreadable | `sync_tab_text_colors` updates per-button colors on selection and programmatic `set()` |
| CTkFrame uniform borders cannot draw left/top-only rules | Use 2px strip frames for the top rule and selected-row left rule |
| Tests assert widget structure/colors | Keep attribute names, states, child text labels and `Theme` token names; only change values/params |
| Fonts missing in frozen app | Bundle TTFs in spec `datas`, resolve via `sys._MEIPASS`, validate family and fall back to system fonts |
| Visual regressions unseen by automated tests | Fixed baseline/after screenshots at two window sizes; manual keyboard/contrast check |
| Layout shifts from added strip/widget frames | Strip frames occupy fixed 2px rows; no control heights, panel row weights or window geometry change |
| Native `messagebox` cannot be styled | Explicitly out of scope, documented in UX-DESIGN |
