---
name: OffGrid AI
description: Offline datasheet assistant set as a labelled parts cabinet; asking pulls the right drawer open at the exact line.
colors:
  cabinet-blue: "#1E4E9A"
  cabinet-blue-deep: "#163C78"
  cabinet-blue-hover: "#24579F"
  blue-wash: "#DCE6F5"
  steel-ground: "#EEF1F4"
  carcass: "#DCE2E9"
  cavity: "#C6CFDA"
  viewer-bed: "#E3E8EE"
  slip-white: "#FFFFFF"
  marker-ink: "#16181D"
  ink-secondary: "#444B59"
  ink-label: "#586070"
  verified-green: "#15803D"
  refused-orange: "#C2410C"
  refused-tint: "#FBEAE2"
  refused-ink: "#A8380A"
  dim-front: "#A9B8D2"
  dim-slip: "#F3F5F8"
  dim-pull: "#5A7099"
  disabled-steel: "#9AA6BA"
typography:
  display:
    fontFamily: "Bahnschrift, DIN Alternate, D-DIN, Segoe UI Variable Display, Segoe UI, system-ui, sans-serif"
    fontSize: "4.4rem"
    fontWeight: 700
    lineHeight: 0.95
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "Bahnschrift, DIN Alternate, D-DIN, Segoe UI Variable Display, Segoe UI, system-ui, sans-serif"
    fontSize: "1.9rem"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Bahnschrift, DIN Alternate, D-DIN, Segoe UI Variable Display, Segoe UI, system-ui, sans-serif"
    fontSize: "1.2rem"
    fontWeight: 700
    lineHeight: 1.3
  slip-label:
    fontFamily: "Bahnschrift, DIN Alternate, D-DIN, Segoe UI Variable Display, Segoe UI, system-ui, sans-serif"
    fontSize: "1.02rem"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "0.06em"
    fontVariation: "'wdth' 87.5"
  body:
    fontFamily: "Segoe UI Variable Text, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  body-lead:
    fontFamily: "Segoe UI Variable Text, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "1.1rem"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "Bahnschrift, DIN Alternate, D-DIN, Segoe UI Variable Display, Segoe UI, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "0.08em"
  mono:
    fontFamily: "Cascadia Mono, Consolas, SF Mono, ui-monospace, monospace"
    fontSize: "0.8rem"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  hairline: "2px"
  tag: "3px"
  chip: "4px"
  control: "5px"
  drawer: "6px"
  card: "8px"
spacing:
  xs: "0.35rem"
  sm: "0.5rem"
  md: "0.75rem"
  lg: "1rem"
  xl: "1.5rem"
  cabinet-width: "20rem"
  viewer-width: "35rem"
components:
  drawer-front:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
    rounded: "{rounded.drawer}"
    padding: "0.55rem 0.6rem 0.55rem 0.65rem"
  drawer-front-hover:
    backgroundColor: "{colors.cabinet-blue-hover}"
  drawer-front-dim:
    backgroundColor: "{colors.dim-front}"
    textColor: "{colors.cabinet-blue-deep}"
  drawer-pull:
    backgroundColor: "{colors.cabinet-blue-deep}"
    rounded: "{rounded.drawer}"
    width: "0.75rem"
    height: "2.2rem"
  slip:
    backgroundColor: "{colors.slip-white}"
    textColor: "{colors.marker-ink}"
    typography: "{typography.slip-label}"
    rounded: "{rounded.tag}"
    padding: "0.32rem 0.55rem 0.38rem"
  tray:
    backgroundColor: "{colors.slip-white}"
    padding: "0.6rem 0.6rem 0.7rem"
  page-tab:
    backgroundColor: "{colors.steel-ground}"
    textColor: "{colors.cabinet-blue}"
    rounded: "{rounded.chip}"
    padding: "0.42rem 0.5rem"
  page-tab-active:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
  answer-slip:
    backgroundColor: "{colors.slip-white}"
    textColor: "{colors.marker-ink}"
    rounded: "{rounded.card}"
    padding: "1.5rem 1.65rem 1.4rem"
  tag-verified:
    backgroundColor: "{colors.verified-green}"
    textColor: "{colors.slip-white}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.5rem"
  tag-refused:
    backgroundColor: "{colors.refused-tint}"
    textColor: "{colors.refused-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.5rem"
  tag-pending:
    textColor: "{colors.ink-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.5rem"
  tag-sources:
    backgroundColor: "{colors.slip-white}"
    textColor: "{colors.cabinet-blue}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.5rem"
  tag-warn:
    backgroundColor: "{colors.refused-orange}"
    textColor: "{colors.slip-white}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.5rem"
  stamp-done:
    backgroundColor: "{colors.steel-ground}"
    textColor: "{colors.marker-ink}"
    rounded: "{rounded.tag}"
    height: "1.6rem"
  stamp-fail:
    backgroundColor: "{colors.refused-tint}"
    textColor: "{colors.refused-ink}"
    rounded: "{rounded.tag}"
    height: "1.6rem"
  checks-panel:
    backgroundColor: "{colors.steel-ground}"
    rounded: "{rounded.drawer}"
    padding: "0.7rem 0.8rem"
  check-box-pass:
    backgroundColor: "{colors.verified-green}"
    textColor: "{colors.slip-white}"
    rounded: "{rounded.tag}"
    size: "1rem"
  check-box-fail:
    backgroundColor: "{colors.refused-orange}"
    textColor: "{colors.slip-white}"
    rounded: "{rounded.tag}"
    size: "1rem"
  citation-row:
    backgroundColor: "{colors.steel-ground}"
    textColor: "{colors.marker-ink}"
    rounded: "{rounded.drawer}"
    padding: "0.65rem 0.75rem"
  citation-row-hover:
    backgroundColor: "{colors.blue-wash}"
  citation-number:
    backgroundColor: "{colors.slip-white}"
    textColor: "{colors.cabinet-blue}"
    rounded: "{rounded.chip}"
    height: "1.9rem"
  citation-number-active:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
  margin-marker:
    backgroundColor: "{colors.verified-green}"
    textColor: "{colors.slip-white}"
    typography: "{typography.label}"
    rounded: "{rounded.tag}"
    height: "1.35rem"
  ask-input:
    backgroundColor: "{colors.slip-white}"
    textColor: "{colors.marker-ink}"
    rounded: "{rounded.drawer}"
    height: "3.4rem"
    padding: "0 1rem"
  button-primary:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
    rounded: "{rounded.control}"
    height: "2.2rem"
    padding: "0 0.9rem"
  button-primary-hover:
    backgroundColor: "{colors.cabinet-blue-hover}"
  button-quiet:
    backgroundColor: "{colors.steel-ground}"
    textColor: "{colors.cabinet-blue}"
    rounded: "{rounded.control}"
    height: "2.2rem"
    padding: "0 0.9rem"
  button-quiet-hover:
    backgroundColor: "{colors.blue-wash}"
  button-disabled:
    backgroundColor: "{colors.disabled-steel}"
    textColor: "{colors.slip-white}"
  nav-tab:
    textColor: "{colors.cabinet-blue}"
    rounded: "{rounded.control}"
    padding: "0.6rem 0.95rem"
  nav-tab-active:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
  library-card:
    backgroundColor: "{colors.carcass}"
    rounded: "{rounded.card}"
    padding: "0.7rem"
  evidence-card:
    backgroundColor: "{colors.slip-white}"
    rounded: "{rounded.card}"
    padding: "1.2rem 1.3rem"
  table-list-item:
    backgroundColor: "{colors.slip-white}"
    rounded: "{rounded.drawer}"
    padding: "0.55rem 0.7rem"
  table-list-item-current:
    backgroundColor: "{colors.cabinet-blue}"
    textColor: "{colors.slip-white}"
  status-strip:
    backgroundColor: "{colors.carcass}"
    textColor: "{colors.ink-secondary}"
    height: "2.1rem"
    padding: "0 1.25rem"
---

# Design System: OffGrid AI

## Overview

**Creative North Star: "The Parts-Drawer Cabinet"**

The datasheets live in a labelled parts cabinet, the kind on a component counter: moulded drawer fronts in cabinet blue, a white slip label on each with the part number in bold capitals, all set on steel-grey shelving. Asking a question works the cabinet. The searched drawers slide out by retrieval rank, the cited drawer opens to its page tabs, the rest dim, and the source page beside it is marked at the exact line. The world supplies the palette, the type, the density and that one move. It never becomes a costume: no wood grain, no metal texture, no bevels. Everything is flat fields and labels.

This is a working instrument for a lab bench, and the same screens have to read on a projector in a lit hall. Density is moderate. The answer slip carries one big value, its parameters at one size, a sentence, the checks and the citations, and nothing decorative competes with them. A refusal gets the same slip, the same weight and the same clarity as an answer. Trust is carried by structure: every state has a shape and a word as well as a colour, and every value is one click from its highlighted page.

The ground is light because both settings are bright. Regions separate by changing the colour of the field, not by drawing lines. Cabinet blue means "you can press or open this". Green and orange are kept for verification state.

**Key Characteristics:**
- Flat colour fields for structure: white top bar, carcass-grey cabinet, steel centre, cooler viewer bed, carcass status strip.
- Cabinet blue only on things you can press or open.
- State always has a shape: solid stamp for verified, dashed outline for pending, struck text for refused.
- Bahnschrift in bold capitals for labels and values, Segoe UI Variable for reading, Cascadia Mono for verbatim quotes.
- One structural motion: drawers pull out by rank on a 260 ms exponential ease-out.
- No network dependency: system faces, inline SVG, no fetched assets.

## Colors

A cool steel-and-blue cabinet with marker-black ink. Green and orange are reserved for verification state.

### Primary
- **Cabinet Blue** (cabinet-blue): drawer fronts, the Ask button, primary buttons, the active nav tab, active page tabs and citation numbers, the selected search mode, links, the focus ring and text selection. It means "pressable or openable". White text on it is 8.04:1.
- **Deep Cabinet Blue** (cabinet-blue-deep): the drawer pull handle, the Enter key cap inside the Ask button, and the text on a dimmed drawer front (5.37:1 on dim-front, so the rank stays legible).
- **Pressed-Light Blue** (cabinet-blue-hover): hover fill for drawer fronts and primary buttons (white text 7.15:1).
- **Blue Wash** (blue-wash): hover field for quiet controls such as citation rows, page tabs, chips, list items, the drop zone and example questions. Cabinet blue text on it is 6.39:1.

### Secondary (state only)
- **Verified Green** (verified-green): the solid Verified tag, the Offline shield tag when the shield is on, pass check boxes, the margin marker on the source page, and the quote highlight band on the page (20% fill with a 60% ring). White text on it is 5.02:1.
- **Refused Orange** (refused-orange): fail check boxes, the solid warn tag (Server offline, Shield off), and the strike colour on a withheld draft. White text on it is 5.18:1.
- **Refused Tint** (refused-tint) with **Refused Ink** (refused-ink): the struck Refused tag, a failed pipeline stamp and the withheld-draft field. Refused ink on the tint is 5.55:1.

### Neutral
- **Steel Ground** (steel-ground): the page ground and centre column, the inner field for checks, citation rows, page tabs, example rows, metrics and code blocks.
- **Carcass** (carcass): the cabinet column, the status strip, the table list column and library cards. The cabinet frame.
- **Cavity** (cavity): an empty drawer slot behind each drawer, the neutral check box, and scrollbar thumbs.
- **Viewer Bed** (viewer-bed): the source page column and the table explorer's page panel. It is cooler than steel so the white page stands off it.
- **Slip White** (slip-white): slip labels, the answer slip, the open drawer's tray, the top bar, the ask input and evidence cards.
- **Marker Ink** (marker-ink): primary text (17.76:1 on white, 15.66:1 on steel).
- **Secondary Ink** (ink-secondary): supporting text and subtitles (6.72:1 on carcass, 8.76:1 on white).
- **Label Ink** (ink-label): uppercase field labels (4.85:1 on carcass, 5.58:1 on steel, 6.32:1 on white).
- **Dim Front / Dim Slip / Dim Pull** (dim-front, dim-slip, dim-pull): the dimmed state of an uncited drawer. The front washes to grey-blue with deep-blue text, the slip greys, and the handle stays visible.
- **Disabled Steel** (disabled-steel): disabled buttons and disabled page controls. Disabled controls are exempt from contrast minimums; live text is not.

### Named Rules
**The Pressable Blue Rule.** Cabinet blue fills or colours only something you can press or open. The page-viewer locate overlays are the one non-interactive use: a blue ring for the region and a blue band for a table row. They mark where the open drawer points.

**The Shaped State Rule.** Green and orange never stand alone as colour. Each appears as a shaped state carrier: a solid stamp tag, a filled check box with a tick or bar, struck text on a tint, or the quote band paired with its numbered margin marker. Pending is a dashed outline with no fill. Sources-only is a white tag with a dashed blue outline.

**The Colour-Field Rule.** Regions, columns, panels and cards separate by a change of field colour (white, carcass, steel, viewer bed), never by a border or a hairline.

## Typography

**Display / Label Font:** Bahnschrift (with DIN Alternate, D-DIN, Segoe UI Variable Display, system-ui)
**Body Font:** Segoe UI Variable Text (with Segoe UI, system-ui, -apple-system)
**Mono Font:** Cascadia Mono (with Consolas, SF Mono, ui-monospace)

**Character:** A DIN-style engineering grotesk for anything stamped, labelled or measured, paired with a plain reading face for sentences and a mono face for verbatim datasheet text. No font file loads from anywhere. The stacks resolve to faces already on the target Windows laptop. Numerals are tabular everywhere (body sets `tabular-nums`).

### Hierarchy
- **Display** (700, 4.4rem, 0.95, -0.02em): the one big answer value on the slip, with its unit at 0.42em. It can also be a word (Yes, No). Hex values drop to 3.4rem, and the value is 3.4rem at 860px and below. The Evidence shield counter uses 3rem.
- **Headline** (700, 1.9rem, 1.15): the refusal and sources-only statement ("Not found in the provided datasheets."), max 30ch. View titles in Library and Evidence use 1.7rem, the welcome heading 1.45rem, the Tables heading 1.35rem.
- **Title** (700, 1.1 to 1.3rem, 1.3): card and section heads (error heading, evidence cards, table detail head, drop-zone heading, empty-page heading).
- **Slip Label** (700, 1.02rem, uppercase, 0.06em, font-stretch 87.5%): the part number on every drawer slip. Bold capital part numbers are the cabinet's labels.
- **Body** (400, 1rem/1.5): reading text. The answer sentence is body-lead (1.1rem/1.55, max 62ch). Refusal reasons are 1.02rem/1.55 in secondary ink, max 62ch.
- **Label** (600 to 700, 0.75rem, 0.08em, uppercase): field and region labels such as Cabinet, Search, Citations, parameter names, check names, stamp names, tag text and metric captions.
- **Mono** (400, 0.8rem/1.45): verbatim quotes in citations, table row numbers, parse logs, exported code (0.78rem/1.5), and stage timings on stamps.

### Named Rules
**The 0.75rem Floor Rule.** No text is set below 0.75rem. At the 15px root that is 11.25px. In projector mode it is 13.9px.

**The One-Size Parameter Rule.** Parametric values (Symbol, Ratings, Max, Unit, Bits, Access) sit at one size (0.95rem). Rank comes from the uppercase label above each value, not from size steps.

**The Cap Label Rule.** Uppercase Bahnschrift labels name a field, a region or a datum. They never float above a headline as a decorative kicker.

## Layout

The app is a full-height grid: a 3.75rem white top bar, the working view, and a 2.1rem carcass status strip. The Ask view has three columns: the cabinet (spacing.cabinet-width, 300px at the 15px root), a fluid centre, and the source viewer (spacing.viewer-width, about 525px). The centre is padded 1.5rem 1.6rem 2rem 2.7rem so the pulled drawers have room to slide into it. Library and Evidence centre at a 76rem max width with 1.8rem 2rem padding. The table explorer is a 22rem carcass list beside a detail area, and the detail splits into the original page (0.9fr) and the extracted output (1.1fr).

Spacing rhythm: 0.5rem between stacked rows (citations, page tabs, jobs, examples), 0.65rem between drawers, 0.75rem inside rows, 1rem to 1.15rem between slip sections, and 1.5rem for card and column insets.

**Breakpoints**
- **1360px and below:** the viewer narrows to 30rem, the cabinet to 18.5rem, and the centre's left padding to 2.4rem.
- **1180px and below:** two columns. The viewer moves under the answer in the centre column (minimum height 34rem). Keyboard hints leave the strip. Evidence and table split views stack to one column.
- **860px and below:** a single scrolling column. The top bar wraps and the nav tabs take their own scrollable row. Drawers become a horizontal row of 15rem-minimum drawers and do not pull out, but rank and open state still show. The legend hides, checks drop to two columns, library stats to two columns, and the strip keeps only the model and the shield. The projector toggle hides.

**Projector mode** (`html.projector`, toggled by the Projector button or P, remembered across sessions): the root goes from 15px to 18.5px, so every rem-based size scales together. The cabinet narrows to 16rem, the viewer to 27rem, and the drawer legend hides. Three columns at that size need about 1350px, so between 861px and 1366px projector mode uses the two-column 1180px layout, with the viewer under the answer and a wide centre.

## Elevation & Depth

The system is flat and builds depth from tonal fields. White sits on steel, steel on carcass, and the slot cavity shows behind each drawer. Only three things carry a shadow.

### Shadow Vocabulary
- **Open drawer** (`box-shadow: 0 0.55rem 1.2rem rgba(22, 24, 29, 0.16)`): the drawer cited by the current answer. It is the only lifted element in the interface chrome.
- **Paper on the bed** (`box-shadow: 0 1px 2px rgba(22, 24, 29, 0.1), 0 6px 18px rgba(22, 24, 29, 0.07)`): the rendered datasheet page in the viewer. This lift belongs to the document, not the interface.
- **Margin marker lift** (`box-shadow: 0 1px 3px rgba(22, 24, 29, 0.22)`): the citation marker on the page, so it stays crisp against the page.

### Named Rules
**The One Lifted Drawer Rule.** In the interface chrome, only the open drawer casts a shadow. Everything else separates by field colour.

## Shapes

Corners are small and get smaller as the element gets smaller: 8px for cards and slips, 6px for drawers, rows and the ask input, 5px for controls, 4px for chips and citation numbers, 3px for tags, slips, key caps and check boxes, and 2px for the page raster and highlight bands. Nothing is pill-shaped. The open drawer's front squares its bottom corners (6px 6px 0 0) and the tray picks them up (0 0 6px 6px), so they read as one pulled-out box.

Shapes carry meaning. A page tab is a small notch (radius 3px 3px 0 0) above a body with its top-left corner squared, like an index tab. The drawer pull is a 0.75rem x 2.2rem rounded bar. The shield mark is a clip-path shield. The tick is two borders rotated 45 degrees. Dashed outlines (1.5px, inset by their own width) mean "not yet" or "not settled": pending tags, waiting stamps, the sources-only tag and the drop zone. The wordmark glyph is the OG "broken ring" logo (`web/logo.svg`): an O drawn as a ring cut open at the top right, a small dot in the gap for the dropped link, then a G, all 7-unit round-capped strokes in cabinet blue. In the app header the dot is marker ink, because orange is reserved for state; the standalone logo, favicon and desktop icon (`desktop/OffGridAI.ico`) use an amber dot on a navy tile.

## Components

### Drawer (signature)
A full-width cabinet-blue front holding a white slip, a rank readout and a deep-blue pull handle. It sits in a cavity-coloured slot.
- **Slip:** white, 3px radius. The part number is in Slip Label style, then a subtitle line at 0.78rem in secondary ink, then a page-and-table count as a label.
- **Rank:** hidden until a search runs. Then "RANK" over a 1.05rem numeral fades in.
- **Pulled:** after a search, drawers translate right by rank: 28, 15, 7 and 4px for rank 1 to 4 and later, staggered 45 ms each, over 260 ms on `cubic-bezier(0.16, 1, 0.3, 1)`. A refusal pulls the drawer it was scoped to by 28px.
- **Open:** the cited drawer squares its lower corners, drops a white tray with "Opened at N cited pages" and a two-column grid of page tabs, and takes the open-drawer shadow. The tray height animates through a grid-template-rows 0fr to 1fr transition.
- **Dim:** once a result exists, a drawer that is not cited and not in scope dims. The front turns dim-front with deep-blue text, the slip turns dim-slip, and the pull turns dim-pull.
- **Restored results** (from history or a re-render) apply instantly with no stagger.

### Page-tab card
An index tab for one cited page. The notch shows "p.N", and the body shows the table or section number in label caps and the caption in 0.75rem small text, ending with the citation number. Steel at rest, blue wash on hover, cabinet blue with white text when it is the selected citation. Selecting it selects the citation everywhere.

### Answer slip card
White, 8px radius, 1.5rem 1.65rem padding. The head line puts a label (subject, part and pin) opposite the large state tag. Under it come the pipeline stamps, then the value block (display value beside a two-column parameter list), the answer sentence with the checked values in bold, the checks panel, and the citations. The refused and sources-only slips use the same card with a headline-size statement in place of the value.

### Stamps (pipeline)
Four stage stamps: Retrieve, Gate, Generate, Verify. Each is 1.6rem tall with a 3px radius, in label type with mono timings.
- **Waiting:** dashed 1.5px outline, label ink.
- **Active:** blue dashed outline and blue text, with a 0.45rem dot that pulses (1 s, opacity to 0.25). It is the only pulse in the system.
- **Done:** steel fill, ink text, no outline.
- **Fail:** refused tint, refused ink, struck through.
- **Skipped:** pale outline, struck through.

### State tags (shaped)
1.5rem tall, 3px radius, 0.75rem bold label caps. The large variant is 1.8rem and 0.85rem.
- **Verified:** solid green with a white tick.
- **Refused:** refused tint with refused ink, struck with a 2px line.
- **Pending:** no fill, dashed 1.5px label-ink outline (Checking, Queued, Parsing).
- **Sources-only:** white with a dashed blue outline ("No answer drafted").
- **Warn:** solid orange (Server offline, Shield off).
- **Offline shield:** a solid green tag with the clip-path shield shape, in the top bar.

### Checks
A steel panel (6px radius) on an auto-fill grid of 12.5rem-minimum columns. Each check is a 1rem box with a 3px radius beside a label-caps name and a 0.83rem detail. A pass is a green box with a white tick, a fail an orange box with a white bar, and a neutral check a cavity box.

### Citations
A full-width steel row (6px radius). A 2.4rem number column holds a white chip with a blue numeral, or a cabinet-blue chip with a white numeral when selected. Next to it sit the meta line (part in bold, page, section, table), a "Shown" label with an arrow that appears only on the selected row, and the verbatim quote in Cascadia Mono. Hover turns the row blue wash. The `[` and `]` keys step through citations.

### Page viewer, highlights and margin marker
A viewer-bed column with a control bar: source title, previous and next page, zoom out, Fit or percentage, zoom in. The 2rem square buttons are white with blue glyphs. The page raster is white with the paper shadow, and its width transition is 200 ms.
- **Quote band:** green 20% fill with a 1.5px 60% green ring. It lands with a 700 ms fade-and-widen from 96% width.
- **Region ring:** a 2px blue ring at 55% with a 5% fill around the cited table or section.
- **Table row:** a blue 14% band with a solid blue ring, in the table explorer.
- **Near passage:** a blue 12% band, for closest passages on a refusal.
- **Margin marker:** a small solid green tag holding only the citation number, set in the page's left margin and vertically centred on the first quoted line, so it never covers datasheet text. When the quote starts at the page's left edge, it sits above the line as "[N] Quoted", or below it when the line is at the top of the page.
- **Empty page:** a white page-proportioned placeholder (595/842) with a title-size head and secondary text. It says what will appear, or why nothing is cited.

### Library card
A carcass card (8px radius, 0.7rem padding) that reuses the drawer front and slip, without the hover change, above four white stat tiles (pages, tables, chunks, parse time) in title-size numerals with label captions. Then come a file and parser line and the actions. Delete asks for confirmation inline, and Cancel takes focus.

### Upload drop zone and jobs
A white card with a 2px dashed outline in pale blue, inset 8px, and a 2.4rem blue page-with-arrow glyph. On hover or drag-over it fills blue wash and the outline turns solid blue. Each job is a white row with a state tag, an indeterminate 4px blue bar while parsing (the only other looping motion), and a mono log.

### Table explorer
A carcass list column of white items: table caption in bold label type, a blue kind label, and a page line. The current item turns cabinet blue with white text. In the detail area, a viewer-bed page panel (sticky on wide screens) sits beside a white output card. A segmented control (steel track, blue selected segment) switches Grid, JSON and C header. The grid has a steel sticky header and 1px row rules.

### Evidence cards
White cards (8px radius) in a two-column grid. Wide cards span both columns. They hold title-size heads, steel metric tiles with 1.5rem numerals, key-value tables with label-caps headers, steel notes, and the shield counter at 3rem.

### Status strip
A carcass strip, 0.8rem secondary ink, with bold ink values: local LLM, embeddings, index, keyboard hints (white key caps) and the offline shield count pushed to the right.

### Navigation and controls
- **Nav tabs:** Bahnschrift 0.95rem semibold in cabinet blue, 5px radius. Blue wash on hover, solid cabinet blue with white text when current.
- **Ask input:** white, 3.4rem tall, 6px radius, no border. Focus draws a 2px inset blue ring. The Ask button is solid cabinet blue with a deep-blue Enter key cap.
- **Buttons:** primary is cabinet blue with white text, 2.2rem tall, 5px radius. Quiet is steel with blue text. Disabled is disabled steel.
- **Search mode:** a radio group of small blue text buttons. The checked one is solid blue.
- **Earlier chips:** white, 4px radius, a truncated question and a small state tag.
- **Focus:** a 2.5px cabinet-blue outline with a 2px offset everywhere.

### States
- **Verified:** large green Verified tag, completed stamps, value block, sentence, checks, and citations. The cited drawer is open, uncited drawers are dimmed, and the page is marked.
- **Refused:** large struck Refused tag, a failed stamp at the stage that stopped it, the headline statement, the reason led by the stage name, an optional withheld draft (tint field, struck text, issue list), closest passages, and two checks showing that no model output was shown and no network was used. The scoped drawer is pulled 28px and the rest are dimmed.
- **Sources-only:** a dashed blue "No answer drafted" tag, a headline saying the local model is not responding, and the best matching passages.
- **Loading:** the slip header "Working on it" with a pending "Checking" tag and the live stamp row, where the current stage pulses.
- **Empty:** a welcome slip with a heading, example question rows (steel, blue arrow that nudges 3px on hover), and a three-column Search, Answer, Verify explainer. With no datasheets, it shows a single "Add datasheets" button. The cabinet shows an empty-slot message, and the viewer shows the empty page.
- **Error:** a white card with a title-size heading, an explanation, and a primary "Try again" button. A server outage also turns the shield to a solid orange warn tag.

## Do's and Don'ts

### Do:
- **Do** reserve cabinet blue (#1E4E9A) for things you can press or open, and use blue wash (#DCE6F5) as their hover field.
- **Do** give every verification state a shape and a word: solid for verified, dashed for pending or sources-only, struck for refused.
- **Do** separate regions by field colour: white, carcass #DCE2E9, steel #EEF1F4, viewer bed #E3E8EE.
- **Do** set part numbers in bold uppercase Bahnschrift on white slips, and verbatim datasheet text in Cascadia Mono.
- **Do** set parametric values at one size and let label caps carry the rank.
- **Do** use `--ease` cubic-bezier(0.16, 1, 0.3, 1) at 260 ms for structural motion (drawer pull, tray open, dim), and 160 ms for hover fields.
- **Do** keep text at 0.75rem or larger and numerals tabular.
- **Do** honour reduced motion: transitions and animations drop to 0 ms, loops run once, stagger delays clear, and citation scrolling jumps instead of scrolling smoothly.
- **Do** check every new surface in projector mode (18.5px root) at 1280px.

### Don't:
- **Don't** divide regions, columns, panels or cards with hairline borders. Regions divide by colour fields. The only 1px lines are row rules inside data tables, which are the datasheet's own ruled-table idiom.
- **Don't** use green or orange except as shaped state tags and their shaped carriers (check boxes, struck refused text, the quote band with its margin marker). Never as bare text colour, headings, button fills or decoration.
- **Don't** pulse anything except the live pipeline stage. The indeterminate upload bar is the only other loop, and it runs only while parsing.
- **Don't** use side-tab accent borders (a coloured stripe down one edge of a card, row or alert).
- **Don't** add anything that needs the network: no web fonts, CDN scripts, remote images or icon fonts. Icons are inline SVG.
- **Don't** make the cabinet skeuomorphic: no wood, metal, bevels, gradients or textures on drawers. Flat fields and labels only.
- **Don't** put a pulled-out transform on drawers when they sit side by side (860px and below).
