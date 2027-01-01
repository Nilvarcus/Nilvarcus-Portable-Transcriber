# UX audit: current GUI vs Teleprompter target

Read-only snapshot of the current CustomTkinter GUI appearance, prepared as a gap register for [UX-DESIGN.md](UX-DESIGN.md) and [UX-RESTYLE-PLAN.md](UX-RESTYLE-PLAN.md). **This is current-state evidence, not the target specification.**

Scope: `ui_theme.py`, `record_ui.py`, `transcribe_gui.pyw`, and the UI-touching parts of `tests/test_record_ui.py` and `tests/test_batch_ui.py`. Non-UI behavior stays out of scope except where it constrains visual changes.

## Summary

**Status:** the Teleprompter target is now implemented in `ui_theme.py`, `record_ui.py`, and `transcribe_gui.pyw` and verified via automated tests; visual acceptance remains manual. The GUI remains functionally complete and keyboard-reachable (`keyboard_control`), and has moved from the earlier slate system described below to the black/white/Nilvarcus Red 0px Teleprompter look with bundled Inter and DM Mono fonts plus system fallbacks.

The rest of this audit is historical evidence of the pre-restyle slate system: blue-gray surfaces (`#111827`, `#1F2937`, `#273449`), a blue accent (`#2563EB`), white text on blue, rounded panels/controls (`12px`/`8px`/`6px`/`4px`), Segoe UI + Consolas typography and one filled-red Delete button. Colors, fonts and radii flow through `Theme` attributes in `ui_theme.py`; that token plumbing was kept and re-pointed to the Teleprompter values.

## Current implementation facts

### Token values (`ui_theme.py`)

| Area | Current value / treatment | Target mismatch |
| --- | --- | --- |
| Surfaces | `BG_WINDOW #111827`, `BG_SURFACE #1F2937`, `BG_PANEL_RAISED #273449`, `BG_ENTRY = BG_WINDOW`, `DIVIDER #374151` | Target is pure black `#000000` stages with `#0A0A0A` raised strips and `#262626` 1px rules |
| Accent | `ACCENT #2563EB`, `ACCENT_HOVER #1D4ED8`, focus `#93C5FD` | Target is Nilvarcus Red `#FF2D2D`, hover `#FF5A5A`, focus `#FF2D2D`, black text on fills; no blue |
| Secondary controls | `BTN_SURFACE #374151`, `BTN_SURFACE_HOVER #4B5563`, `GREY #6B7280`, `GREY_HOVER #4B5563` | Target is black fill, `#999999` border, hover `#141414`; option-menu arrow block `#0A0A0A`/`#141414` |
| Text | `TEXT_BRIGHT #F9FAFB`, `TEXT_SECONDARY #D1D5DB`, `TEXT_DIM #9CA3AF` | Target is `#FFFFFF`, `#B8B8B8`, `#949494`, plus new `#5C5C5C` disabled |
| Semantics | `GREEN #16A34A`, `AMBER #F59E0B`, `RED #EF4444`, `RED_HOVER #DC2626` | Target is fixed `#6EE787`, `#FFB000`, `#FF2D2D`, `#FF5A5A` |
| Typography | `FONT_FAMILY "Segoe UI"`; title 16 bold, subtitle 13 bold, body 12, row 11, small 10, button 12 bold, button-small 11; log hard-codes `("Consolas", 10)` | Target is Inter display/body and DM Mono technical/labels/log; log takes a `Theme` token; chrome labels uppercase |
| Geometry | `RADIUS_PANEL = 12`, `RADIUS_CONTROL = 8`; widgets also hard-code `corner_radius=10/4/6` in places | Target is `0` everywhere; no non-zero radius or capsule |
| Focus | `keyboard_control` sets `highlightthickness=1`, `highlightcolor="#93C5FD"` | Target is 2px `#FF2D2D` focus highlight |

### Widget inventory

| Location | Current treatment | Target mismatch |
| --- | --- | --- |
| Header (`transcribe_gui.pyw` `_create_header`) | `BG_SURFACE` frame, `RADIUS_PANEL`, title `FONT_TITLE`; Settings `BTN_SURFACE` button (default CTk radius) | Target is flat black top bar with 1px `DIVIDER` bottom rule; Settings is a square outlined secondary button |
| Tabview (`_build_ui`) | `CTkTabview` with `BG_SURFACE` segments, blue selected fill, `TEXT_BRIGHT` text everywhere, default rounded segments | Target is square tabs, red selected fill with black label, dim unselected labels |
| Batch section panels (`_section`, `_create_main`) | `BG_SURFACE` frames, `RADIUS_PANEL` | Target is black framed blocks, 1px `DIVIDER` border + 2px white top rule, square |
| Entry, option menus (`_create_controls`) | Entry `BG_ENTRY` + `DIVIDER`; menus `BTN_SURFACE` fill with `BTN_SURFACE_HOVER`/`GREY_HOVER` arrow, `BG_SURFACE` dropdown | Target is black fill, `DIVIDER` border, square; arrow block `GREY`/`GREY_HOVER`; focus via red highlight |
| VTT checkbox | `fg_color=ACCENT`, `border_color=GREY`, `corner_radius=4`, 17×17, `TEXT_SECONDARY` label | Target is square indicator, `#999999` border, red fill, black checkmark |
| Progress bar | `height=10`, `corner_radius=6`, `BG_ENTRY` track, blue fill | Target is square (0 radius), black track with `DIVIDER` border, red fill |
| Activity log | `CTkTextbox`, `BG_ENTRY`, `RADIUS_CONTROL`, `("Consolas", 10)`, `TEXT_SECONDARY` | Target is square black textbox with `DIVIDER` border, DM Mono 11 via `FONT_LOG` |
| Record controls panel (`record_ui.py` `_build_record_tab`) | `BG_SURFACE`, `RADIUS_PANEL`; Record button blue fill radius 8 with white text; Discard/Retry `BTN_SURFACE`; level meter radius 4 | Target is framed black panel; Record white fill/black label/red hover; secondaries black outlined; square meter keeping semantic green/amber/red |
| Transcript panels (`_build_record_tab`, `_build_library_tab`) | `BG_SURFACE` radius 12; copy buttons `BTN_SURFACE`; textboxes `BG_WINDOW`/`BG_SURFACE` with `DIVIDER` border, default CTk radius | Target is square framed black panels; secondary outlined buttons; square black textboxes with `DIVIDER` border, Inter 12 |
| Library rows (`_draw_library`) | `CTkButton` rows radius 8; default `BG_PANEL_RAISED`, selected blue fill + blue hover, white text; no left rule | Target is square composite rows: default `#0A0A0A` fill with hidden 2px left spacer, selected `#260707` fill with 2px red left rule and white text |
| Library Delete | Filled `RED` button with white text | Target is destructive outlined: black fill, red border/text, red hover fill with black text |
| Library empty / load more | `TEXT_DIM` label; `BTN_SURFACE` button | Empty state stays dim copy with no illustration; Load more is square outlined secondary |
| Settings window (`_open_settings`) | `BG_SURFACE` panel radius 12; Cancel `BTN_SURFACE`, Save blue fill, white labels; status `RED` | Target is square black panel with 2px white frame; mono uppercase labels; Cancel outlined, Save white fill/black label/red hover |
| Messageboxes | Native Tk | Out of scope; unchanged |
| Scrollbars | Default CTk colors | Target is black track, `DIVIDER` thumb, `BORDER_STRONG` hover |

## What already works and should be preserved

- **Single token source:** `Theme` in `ui_theme.py` owns every color, font tuple and radius; `record_ui.py` imports `Theme, keyboard_control` and `transcribe_gui.pyw` uses `Theme.*`. The restyle replaces values/attributes there and re-points widget parameters; it does not introduce a second theming layer.
- **Keyboard behavior:** `keyboard_control(widget, activate=None, *, scroll=None, choose=None)` provides Tk tab stops, Return/space activation, arrow-key selection on option menus and focus scrolling. Only its highlight color/thickness change.
- **Widget attribute contract:** `transcribe_gui.pyw` and `record_ui.py` expose widget references used by tests and by each other (`settings_button`, `transcribe_btn`, `entry`, `browse_btn`, `open_btn`, `track_combo`, `model_combo`, `device_combo`, `vtt_cb`, `prompt_entry`, `status_var`, `counter_var`, `preferences_status`, `progress`, `log`, `options_region`, `options_scroll`, `record_button`, `discard_button`, `retry_button`, `mic_timer`, `mic_level`, `mic_status`, `mic_copy`, `mic_text`, `library_list`, `library_more`, `library_copy`, `library_delete`, `library_text`, `library_status`). Names and states do not change.
- **Layout logic:** `_resize_batch_regions` height/wrap math, `_set_mic_status` wrapping, grid rows/weights, window sizes (`820×620`, min `620×440`), settings window `440×190`. Visual changes must not alter geometry or reflow behavior.
- **Behavior and persistence:** settings save flows, library pagination/delete, batch states, copy feedback. All unchanged.
- **Copy strings:** no wording changes; chrome labels are restyled uppercase, which is a visual case rule, not a copy edit.

## Constraints discovered in tests and code

- `tests/test_record_ui.py` asserts `mic_level.cget('progress_color')` against `ui_theme.Theme.BG_ENTRY` (idle), `Theme.GREEN` (normal) and `Theme.RED` (clipping). Token attribute names and semantic thresholds must stay; values may change only through `Theme`.
- `tests/test_batch_ui.py` exercises state and text contracts (e.g. `track_combo`/`open_btn`/`settings_button` `state`, `transcribe_btn` text `Transcribe`/`Cancel`, `prompt_entry` state, `model_combo` values, `preferences_status` save-error text) and collects label texts by walking children. Restyling must not rename widgets, change states or add/remove text-bearing widgets in swept areas.
- **CTkButton has one `text_color`:** white-fill primary buttons work because black label is correct in both normal and hover states; secondary hover cannot invert to white-fill/black-text, and destructive hover needs an `<Enter>`/`<Leave>` label-color swap to keep black-on-red readable.
- **CTkTabview/CTkSegmentedButton have one `text_color`:** inspecting `CTkSegmentedButton._create_button` / `_select_button_by_value` confirms selection changes only `fg_color`/`hover_color`. Black selected-tab text therefore needs a small selection callback that reconfigures button `text_color` via `tabview._segmented_button._buttons_dict` (already iterated for `keyboard_control`).
- **CTkFrame has a uniform border:** the 2px white top rule is a 2px strip frame, not a per-side border; selected-row left rule is a 2px strip in a composite row.
- **CTkScrollbar/CTkScrollableFrame expose colors only** (`scrollbar_fg_color`, `scrollbar_button_color`, `scrollbar_button_hover_color`), no thumb radius.
- **Tk fonts** accept family/size/weight only; no 900 weight and no letter-spacing.
- **Fonts are not bundled today:** the app uses system `Segoe UI` and `Consolas`; Inter and DM Mono asset/registration do not exist yet and PyInstaller (`Transcribe_GUI.spec`) bundles no fonts.

## Gaps this plan addresses

1. Replace the slate/blue/rounded token values with the black/white/red/0px Teleprompter system and add the missing tokens (`ACCENT_TINT`, `ACCENT_LINE`, `BORDER_STRONG`, `FOCUS`, `ON_ACCENT`, `TEXT_DISABLED`, `FONT_LOG`, `FONT_TIMER`).
2. Restyle every screen and dialog treatment per `UX-DESIGN.md`: header, tabs, framed black panels with hard rules, primary/secondary/destructive buttons, inputs/menus/checkbox, progress and level bars, textboxes, library rows, settings window, scrollbars.
3. Introduce Inter and DM Mono as locally bundled fonts with system fallbacks and a `Theme` font hierarchy, including the log font.
4. Move keyboard focus highlight to the 2px red contract and add the small CTk hover-label helper for destructive buttons and the tab-selection text-color sync.
5. Update the doc index and record a stale-screenshot note; visual confirmation requires fresh screenshots because `README.md`/`App-Picture.png` predate Record/Library/Batch and styling changes.
