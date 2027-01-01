# UX design system: Teleprompter visual language (CustomTkinter)

Authoritative visual target for the Portable WAV/Media Transcriber GUI (`transcribe_gui.pyw`, `record_ui.pyw`, `ui_theme.py`). It describes the intended appearance, not evidence that implementation or verification has passed.

Design lineage is the Nilvarcus Teleprompter ("Cyber-Industrial / Brutalist"): pure black stage, white type, one red signal, hard square geometry, technical mono labeling. The earlier slate/blue rounded look is superseded and is recorded only as current-state evidence in [UX-AUDIT.md](UX-AUDIT.md). The rollout is in [UX-RESTYLE-PLAN.md](UX-RESTYLE-PLAN.md).

The app is CustomTkinter (CTk) on Tk, not web/CSS. This specification is a **realistic CTk translation**: every value below maps to a CTk widget parameter or a Tk attribute. Effects CTk cannot express are listed in [CTk limits](#ctk-limits) and are deliberately omitted.

## Design rules

1. **Hard geometry.** Every corner is square. `corner_radius=0` on every CTk frame, button, input, option menu, checkbox, progress bar, textbox, scrollable frame and tab. No capsules or circular chips.
2. **Black stage, white type, red signal.** Window, panels and inputs are `#000000`; primary text is `#FFFFFF`; Nilvarcus Red `#FF2D2D` marks action focus, selection, active mode and danger. Text on red or white fills is always black.
3. **Lines, not elevation.** Hierarchy comes from 1px `#262626` rules, 2px white frame accents and spacing on opaque black. No rounded cards, soft borders, gradients or shadows.
4. **Technical typography.** Inter carries display, titles and body copy; DM Mono carries section labels, control labels, timers, status, log and paths. Chrome labels are uppercase; user content is never transformed.
5. **No ambient grid.** The Teleprompter's 40px grid is omitted: the transcriber has no welcome or empty canvas, and CTk frames are opaque. Flat black everywhere.

## Color tokens

All values live in `ui_theme.py` as `Theme` attributes; widgets reference `Theme.*` only, never literals. Attribute names marked **new** are added in the restyle; existing names keep their role.

### Surfaces and rules

| Token | Value | Used for |
| --- | --- | --- |
| `BG_WINDOW` | `#000000` | Window background, transcript preview, textbox canvas |
| `BG_SURFACE` | `#000000` | Header, tabview, section panels, settings panel |
| `BG_PANEL_RAISED` | `#0A0A0A` | Library row default fill, subtle raised strip |
| `BG_ENTRY` | `#000000` | Entry, option menu, log and textbox fills, progress track |
| `DIVIDER` | `#262626` | Default 1px borders and separators |
| `BORDER_STRONG` | `#999999` | Emphasized rules, outlined secondary button border, input hover border |
| `BTN_SURFACE` | `#000000` | Secondary button fill |
| `BTN_SURFACE_HOVER` | `#141414` | Secondary button hover fill |
| `GREY` | `#0A0A0A` | Option-menu arrow block fill |
| `GREY_HOVER` | `#141414` | Option-menu arrow block hover fill |
| `ACCENT_TINT` **new** | `#260707` | Selected library row fill (red tint at 15% over black) |
| `ACCENT_LINE` **new** | `#991B1B` | Receded red rules (2px selection rule on inactive focus, subtle separators) |

### Text

| Token | Value | Used for |
| --- | --- | --- |
| `TEXT_BRIGHT` | `#FFFFFF` | Titles, active labels, primary text, selected values |
| `TEXT_SECONDARY` | `#B8B8B8` | Body copy, transcript text, log text, checkbox labels |
| `TEXT_DIM` | `#949494` | Field labels, hints, captions, status text |
| `TEXT_DISABLED` **new** | `#5C5C5C` | Disabled control labels only |

### Accent, focus and selection

| Token | Value | Used for |
| --- | --- | --- |
| `ACCENT` | `#FF2D2D` | Nilvarcus Red: active tab fill, primary hover, progress fill, selected rule, focus |
| `ACCENT_HOVER` | `#FF5A5A` | Hover on red fills and red borders |
| `FOCUS` **new** | `#FF2D2D` | Keyboard focus highlight (2px) |
| `ON_ACCENT` **new** | `#000000` | Text and glyphs on red or white fills |

### Semantic indicators

Semantic hues are fixed and never replaced by an accent preset. They appear as markers, progress fill, borders and short status text — not large panel fills. Every state also carries a text label.

| Token | Value | Meaning |
| --- | --- | --- |
| `GREEN` | `#6EE787` | Available, running, normal input level |
| `AMBER` | `#FFB000` | Pending, loud input level, availability warning |
| `RED` | `#FF2D2D` | Error, unavailable, near-clipping input, destructive border/text |
| `RED_HOVER` | `#FF5A5A` | Destructive hover fill (black text) |

## Typography

Families, bundled locally and registered at startup (see [UX-RESTYLE-PLAN.md](UX-RESTYLE-PLAN.md) Phase 4):

- **Display and body:** `Inter` (fallback `Segoe UI`).
- **Technical and code:** `DM Mono` (fallback `Consolas`).

Tk font weights collapse to normal/bold and Tk has no letter-spacing. Uppercase plus family/size carries the technical look; tracking cannot be reproduced. Font tokens keep the tuple shape `(family, size, weight?)` so widgets stay unchanged.

| Role | Token | Family | Size | Weight | Case | Where |
| --- | --- | --- | --- | --- | --- | --- |
| Title / brand | `FONT_TITLE` | Inter | 16 | bold | As supplied (title case) | Window header product name |
| Display / screen title | `FONT_TITLE` | Inter | 16 | bold | As supplied | Record controls heading |
| Section label | `FONT_SUBTITLE` | DM Mono | 11 | bold | Uppercase | Panel and section headings (`Source`, `Transcription options`, `Transcript`, `Recordings`, `Activity log`) |
| Field label / hint | `FONT_SMALL` | DM Mono | 10 | normal | Uppercase for field labels; hint sentences sentence case | Folder, Audio track, Model, Device, Prompt hint labels; hints and status |
| Control label | `FONT_BUTTON` | DM Mono | 11 | bold | Uppercase | Primary and secondary buttons |
| Small control label | `FONT_BUTTON_SMALL` | DM Mono | 10 | bold | Uppercase | Discard, Retry, Copy, Delete, Load more, tab labels |
| Body / transcript | `FONT_BODY` | Inter | 12 | normal | Never transformed | Transcript textbox, library preview, dialog copy, input text |
| Row / path | `FONT_ROW` | DM Mono | 11 | normal | Never transformed | Library rows (date, duration, preview) |
| Log | `FONT_LOG` **new** | DM Mono | 11 | normal | Never transformed | Activity log textbox |
| Timer | `FONT_TIMER` **new** | DM Mono | 20 | bold | As supplied | Recording timer digits |

Rules:

- Never uppercase or otherwise transform user content: transcript text, library previews, filenames, folder paths, log output, error messages.
- No chrome text below 10px. Body copy is at least 12px.
- `FONT_FAMILY` stays `"Inter"` (was `"Segoe UI"`).

## Spacing, geometry and states

- **Grid:** 4px base; steps 4, 8, 12, 16, 24, 32.
- **Radius:** `RADIUS_PANEL = 0`, `RADIUS_CONTROL = 0`. Both tokens stay in `Theme` so widgets keep referencing them and future rounding cannot leak in.
- **Panel padding:** 12px inner padding for dense CTk panels; 16px for settings content.
- **Control heights:** keep current values (30px inputs, 30px standard buttons, 32px Transcribe, 38px Record, 26–28px small buttons). This restyle does not change layout metrics.
- **Borders:** panels use `border_width=1`, `border_color=Theme.DIVIDER`. Emphasized framed regions (settings panel, dialog panel) use `border_width=2`, `border_color=Theme.TEXT_BRIGHT`. A 2px white top rule on major panels is a 2px-tall `CTkFrame` strip in `Theme.TEXT_BRIGHT` placed as the first grid row inside the panel.
- **States:** hover is instant (CTk has no transition). Disabled labels use `TEXT_DISABLED`; disabled buttons keep the black fill, a `DIVIDER` border and `TEXT_DISABLED` label.
- **Focus:** the existing `keyboard_control` helper keeps the Tk highlight contract but uses `highlightthickness=2` and `highlightcolor=Theme.FOCUS` (`#FF2D2D`), with `highlightbackground` matching the parent fill. Focus is never removed.
- **No motion:** no animated widths, slides or fades.

## CTk limits

The following Teleprompter effects are unavailable in CTk/Tk and are explicitly out of scope:

- **Ambient grid background** — omitted (opaque Tk frames).
- **CSS transitions (`120ms ease-out`)** — omitted; hover/selection changes are instant.
- **Letter-spacing / tracking** on tracked mono labels — omitted; uppercase + bold carries it.
- **Per-state text color on hover** — CTkButton keeps one `text_color`. White-fill primary buttons therefore use black text always (correct in both normal and red-hover states). Secondary buttons hover from black to `#141414` with white text (not the white-fill invert). Destructive buttons swap label color to `ON_ACCENT` on `<Enter>`/`<Leave>` so red hover fills stay readable; centralize this in a small helper in `ui_theme.py`.
- **Left-only border rules** — CTk frames have uniform borders. The selected library row's 2px red left rule is a dedicated 2px `CTkFrame` strip at the row's left edge (composite row), with fill/selection colors on the row button.
- **Square scrollbar thumb ends** — `CTkScrollableFrame`/`CTkScrollbar` expose colors only, not radius; set track black with `DIVIDER`/`BORDER_STRONG` thumb colors and accept CTk's canvas thumb shape.
- **Per-tab text colors** — `CTkTabview` has one `text_color`. Selected tab text is set to `ON_ACCENT` by updating the segmented button entries in `tabview._segmented_button._buttons_dict` when the tab changes (the same dict already used for `keyboard_control`).
- **Native `messagebox` dialogs** — kept native Tk; not restyled and outside this scope.

## Components

Every interactive control keeps a visible label and keyboard focus. Hover never replaces the focus indicator.

### Top bar

- Flat black (`BG_SURFACE`), `corner_radius=0`, 1px `DIVIDER` bottom rule (panel border). Title `Portable WAV/Media Transcriber` in `FONT_TITLE`, `TEXT_BRIGHT`, left aligned.
- **Settings**: secondary outlined square button — black fill, 1px `BORDER_STRONG` border, white uppercase DM Mono label, hover `#141414` fill; disabled uses `TEXT_DISABLED`.

### Tabs (Record / Library / Batch)

- `CTkTabview` on black: segmented button background `BG_SURFACE`, unselected buttons black with `TEXT_DIM` label and hover `BG_PANEL_RAISED`; selected tab fills `ACCENT` with `ON_ACCENT` black label; selected hover `ACCENT_HOVER`. Square corners throughout.
- Tab content panels are black (`BG_WINDOW`/`BG_SURFACE`) with no rounded container corners.

### Record tab

- Controls panel: black framed block (1px `DIVIDER`) with 2px white top rule strip. Title `Record` in `FONT_TITLE`; subtitle sentence in `TEXT_DIM`.
- **Record** primary action: white fill, 1px white border, black `ON_ACCENT` label, square, hover fills `ACCENT` with black text. (While recording the label/behavior is unchanged; only styling applies.)
- **Discard** / **Retry**: secondary outlined square buttons; disabled state uses `TEXT_DISABLED` and `DIVIDER` border.
- Timer: label in `FONT_SMALL` `TEXT_DIM`; digits in `FONT_TIMER` `TEXT_BRIGHT`.
- Input meter: 8px-tall square progress bar, black track, fill colors unchanged (`GREEN` normal, `AMBER` loud, `RED` near clipping, `BG_ENTRY` at rest) — the semantic thresholds in `record_ui.py` stay as-is.
- Status line (`mic_status`): `TEXT_SECONDARY`; warning/error emphasis uses `AMBER`/`RED` text only (no tinted banner). Hint line `Recording uses the Batch model and device.` in `TEXT_DIM`.
- Transcript panel: black framed block with 2px white top rule; heading `Transcript` in `FONT_SUBTITLE` uppercase; **Copy transcript** secondary outlined button (small); textbox `BG_WINDOW` fill, 1px `DIVIDER` border, `corner_radius=0`, Inter 12 `TEXT_BRIGHT` transcript text.

### Library tab

- Left `Recordings` panel: black framed block (1px `DIVIDER`), heading uppercase `FONT_SUBTITLE`. Rows are square composite rows: default fill `BG_PANEL_RAISED` with `TEXT_SECONDARY` text and `BG_ENTRY` left rule strip (invisible 2px spacer); selected row uses `ACCENT_TINT` fill, 2px `ACCENT` left rule and `TEXT_BRIGHT` text. Hover on unselected uses `#141414`; hover on selected keeps the tint (no red hover fill — selected rows are structural, not buttons). Rows use `FONT_ROW`; text is never transformed.
- Empty state `No recordings yet` in `TEXT_DIM` centered, no illustration.
- **Load more**: secondary outlined button; disabled uses `TEXT_DISABLED`.
- Right transcript area: heading `Transcript` uppercase `FONT_SUBTITLE`; **Copy transcript** secondary outlined; **Delete** destructive outlined — black fill, 1px `RED` border, `RED` label, hover fills `RED_HOVER` with black `ON_ACCENT` text. Disabled states use `TEXT_DISABLED` and `DIVIDER` border. Preview textbox: black fill, 1px `DIVIDER` border, square, Inter 12 `TEXT_BRIGHT`; placeholder `Select a transcript to preview it` in `TEXT_DIM`.
- Status line (`library_status`) uses `TEXT_DIM`; load failures use `RED` text.

### Batch tab

- Options scroller (`Source`, `Transcription options` sections): each section is a black framed block with 1px `DIVIDER` border, `corner_radius=0`, uppercase DM Mono heading in `TEXT_BRIGHT`, and a 2px white top rule strip. `options_region` and `options_scroll` stay transparent, square, unchanged in size/behavior.
- Field labels (`Folder`, `Audio track`, `Model`, `Device`, `Prompt hint`) uppercase `FONT_SMALL` `TEXT_DIM`.
- Entry and option menus: black fill (`BG_ENTRY`/`BG_SURFACE`), 1px `DIVIDER` border, `TEXT_BRIGHT` value text, square corners; option-menu arrow block `GREY` fill, `GREY_HOVER` hover; dropdown list black with `BG_PANEL_RAISED` hover and `TEXT_BRIGHT` text. Entry placeholder uses `TEXT_DIM`.
- Checkbox `Also write .vtt`: 17×17 square indicator, `corner_radius=0`, unchecked `BORDER_STRONG` border on black, checked `ACCENT` fill with black checkmark, label `TEXT_SECONDARY`.
- Hints (`track_info`, device note) use `TEXT_DIM`; warnings use `AMBER`/`RED` text.
- Toolbar: **Transcribe** primary white fill / black text / red hover (height 32, width 140 unchanged); when the run starts the button becomes **Cancel** in secondary outlined treatment (existing `_set_batch_controls` configure calls move to the secondary tokens). `status_var` label in `TEXT_DIM`.
- Save-error strip (`preferences_status`): `RED` text on black, 2px `RED` left rule strip (no filled banner).
- Progress bar: 10px-tall square bar, black track with 1px `DIVIDER` border, `ACCENT` fill, `corner_radius=0`.
- Counter label: `FONT_SMALL` `TEXT_DIM`.
- Activity log: heading `Activity log` uppercase `FONT_SUBTITLE` in `TEXT_SECONDARY`; textbox black fill, 1px `DIVIDER` border, square, `FONT_LOG` (`DM Mono` 11) in `TEXT_SECONDARY`; scrollbar colors per CTk limits.

### Settings window (`Recording microphone`)

- Toplevel 440×190, background `BG_WINDOW`; panel black with 2px white frame (`TEXT_BRIGHT`), square. Window stays owned/transient and modal (`grab_set`) as today.
- Microphone row label `FONT_SMALL` `TEXT_DIM`; device option menu styled like Batch inputs; unavailable-device note and save status in `RED` text.
- **Cancel** secondary outlined; **Save** primary white fill / black label / red hover. Button labels DM Mono uppercase; widths and heights unchanged (82×30).

### Messageboxes

Native Tk `messagebox` info/warning/error/confirm dialogs stay native and are out of scope; their parent and copy do not change.

### Scrollbars

`CTkScrollableFrame` scrollbars use black track, `DIVIDER` thumb and `BORDER_STRONG` hover. Square thumb ends are not exposed by CTk (see CTk limits).

## Screens

1. **Record:** black top bar, square red-selected tab strip, framed black Record panel with white-fill Record button, mono timer and square level meter; framed Transcript panel with copy button and black transcript textbox.
2. **Library:** two black panels separated by rules; square rows with default raised fill and red-tint selected row with 2px red left rule; destructive Delete outlined red; flat black preview.
3. **Batch:** square framed Source and Transcription options blocks with 2px white top rules; white-fill Transcribe; square red progress bar; black mono activity log.
4. **Settings:** centered 440×190 black panel with 2px white frame; mono labels; Cancel outlined, Save white-fill.
5. **Minimum size (620×440):** same layout and metrics; no new overlap or wrapping changes; options area remains the independently scrollable region.

## Accessibility contract

Normal-text pairs meet 4.5:1 or better on black:

- white on black `21.00:1`; `TEXT_SECONDARY` `#B8B8B8` on black `10.58:1`; `TEXT_DIM` `#949494` on black `6.92:1`.
- black on white `21.00:1`; black on `ACCENT` `#FF2D2D` `5.67:1`; black on `ACCENT_HOVER` `#FF5A5A` `6.86:1`.
- `GREEN` on black `13.44:1`; `AMBER` on black `11.46:1`; `RED` on black `5.67:1`.
- `ACCENT_TINT` `#260707` with white text `18.8:1` and with `TEXT_SECONDARY` `9.5:1` (near-black fill; both pass).

`TEXT_DISABLED` (`#5C5C5C` on black, `3.14:1`) is below 4.5:1 and is limited to disabled control labels; it never carries instructions, active states or required guidance.

- Color is never the only signal: status messages, errors, input-level warnings and selection all keep their text label; selected rows also carry the left rule.
- Keyboard focus stays visible (2px red Tk highlight); `keyboard_control` traversal, activation, scrolling and disabled-state behavior are unchanged.
- Native messageboxes keep their OS/Tk accessibility.

## Non-goals

- No personalization: no signal hue presets, density modes, identity settings or `settings.json` schema change.
- No light theme, free color picker, themes, transparency or glass.
- No layout, bounds, copy, persistence, keyboard, flow or behavior changes; window stays 820×620 with 620×440 minimum.
- No ambient grid, animation, transitions, shadows, gradients or rounded corners.
- No restyling of native `messagebox` dialogs.
