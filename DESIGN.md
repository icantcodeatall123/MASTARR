---
name: Mastarr
description: One self-hosted media manager in Apple's catalogue grammar; the library's artwork is the product, the chrome recedes.
colors:
  parchment: "#f5f5f7"
  ink: "#1d1d1f"
  card-white: "#ffffff"
  action-blue: "#0066cc"
  focus-blue: "#0071e3"
  sky-link: "#2997ff"
  fill-gray: "#e8e8ed"
  hover-gray: "#ebebf0"
  secondary-ink: "#6e6e73"
  field-stroke: "#d2d2d7"
  hairline: "rgb(0 0 0 / 8%)"
  night: "#161617"
  night-card: "#1d1d1f"
  night-popover: "#272729"
  night-fill: "#2a2a2c"
  night-hover: "#2c2c2e"
  night-thumb: "#4a4a4e"
  night-secondary-ink: "#a1a1a6"
  night-hairline: "rgb(255 255 255 / 10%)"
  night-field-stroke: "rgb(255 255 255 / 16%)"
  rail-black: "#000000"
  success: "#248a3d"
  warning: "#b25000"
  destructive: "#d70015"
  info: "#0071a4"
  night-success: "#30d158"
  night-warning: "#ff9f0a"
  night-destructive: "#ff453a"
  night-info: "#64d2ff"
typography:
  display:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "48px"
    fontWeight: 600
    lineHeight: 1.08
    letterSpacing: "-0.03em"
    fontVariation: "opsz auto"
  display-compact:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "40px"
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: "-0.03em"
  headline:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "28px"
    fontWeight: 600
    lineHeight: 1.14
    letterSpacing: "-0.018em"
  title:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "21px"
    fontWeight: 600
    lineHeight: 1.19
    letterSpacing: "-0.016em"
  section:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "19px"
    fontWeight: 600
    lineHeight: 1.32
    letterSpacing: "-0.02em"
  body-large:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.44
    letterSpacing: "-0.022em"
  body:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.43
    letterSpacing: "-0.016em"
  label:
    fontFamily: "Inter Variable, Inter, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.34
    letterSpacing: "0"
rounded:
  sm: "5px"
  md: "8px"
  lg: "11px"
  xl: "18px"
  segmented: "20px"
  full: "9999px"
spacing:
  hairline-gap: "2px"
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "20px"
  xl: "24px"
  gutter: "32px"
  page-top: "28px"
components:
  button-primary:
    backgroundColor: "{colors.action-blue}"
    textColor: "{colors.card-white}"
    typography: "{typography.body}"
    rounded: "{rounded.full}"
    padding: "0 18px"
    height: "36px"
  button-primary-large:
    backgroundColor: "{colors.action-blue}"
    textColor: "{colors.card-white}"
    typography: "{typography.body-large}"
    rounded: "{rounded.full}"
    padding: "0 22px"
    height: "44px"
  button-secondary:
    backgroundColor: "{colors.fill-gray}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
    padding: "0 18px"
    height: "36px"
  button-outline:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
    padding: "0 18px"
    height: "36px"
  button-ghost-hover:
    backgroundColor: "{colors.hover-gray}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
  button-destructive:
    backgroundColor: "{colors.destructive}"
    textColor: "{colors.card-white}"
    rounded: "{rounded.full}"
    padding: "0 18px"
    height: "36px"
  button-link:
    textColor: "{colors.action-blue}"
  input:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.lg}"
    padding: "4px 12px"
    height: "36px"
  search-pill:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.secondary-ink}"
    rounded: "{rounded.full}"
    padding: "0 16px"
    height: "36px"
  card:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xl}"
    padding: "20px"
  popover:
    backgroundColor: "{colors.card-white}"
    rounded: "{rounded.xl}"
    padding: "6px"
  menu-item:
    typography: "{typography.body}"
    rounded: "{rounded.lg}"
    padding: "6px 10px"
  dialog:
    backgroundColor: "{colors.card-white}"
    rounded: "{rounded.xl}"
    padding: "24px"
  segmented-track:
    backgroundColor: "{colors.fill-gray}"
    rounded: "{rounded.segmented}"
    padding: "3px"
  segmented-thumb:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
    padding: "0 14px"
    height: "30px"
  badge:
    typography: "{typography.label}"
    rounded: "{rounded.full}"
    padding: "2px 8px"
  switch-on:
    backgroundColor: "{colors.success}"
    rounded: "{rounded.full}"
    width: "38px"
    height: "22px"
  checkbox-checked:
    backgroundColor: "{colors.action-blue}"
    textColor: "{colors.card-white}"
    rounded: "{rounded.sm}"
    size: "16px"
  poster:
    backgroundColor: "{colors.fill-gray}"
    rounded: "{rounded.md}"
  rail:
    backgroundColor: "{colors.rail-black}"
    textColor: "{colors.parchment}"
    width: "244px"
  rail-item-active:
    textColor: "{colors.parchment}"
    rounded: "{rounded.lg}"
    padding: "0 12px"
    height: "36px"
  top-bar:
    backgroundColor: "{colors.parchment}"
    height: "56px"
    padding: "0 32px"
  title-tile:
    backgroundColor: "{colors.rail-black}"
    textColor: "{colors.parchment}"
    padding: "48px 32px"
---

# Design System: Mastarr

## Overview

**Creative North Star: "The Catalogue Window"**

Mastarr borrows Apple's catalogue grammar and turns it on a media library: the artwork is the product on show and everything else steps back. Light pages are parchment with white utility cards; dark pages (the default theme) are near-black with charcoal cards. A true-black rail holds the global nav in both themes, and every title page opens on a black product tile where the dimmed backdrop, the poster and the title at display size do the talking. The page turns parchment (or night) below the tile; the colour change is the divider.

This is a working tool, not a showroom, so the grammar is adapted rather than copied. Admin pages (queue, history, indexers, settings, tasks) are dense: 14px body, 36px controls, tables with tabular numerals, cards with 20px padding. The UI is designed for one desktop window inside the owner's WPF shell; a phone bottom bar exists in the code but phone layouts are not a design goal. Status is read at a glance through four state colours that Apple's marketing pages never need.

The system refuses the dashboard default: no tinted cards, no colour spread across the chrome, no second type family, no shadows on chrome.

**Key Characteristics:**
- One accent: Action Blue, split into a solid-fill token and a link/text token so it stays legible on black.
- Parchment / night surfaces with white / charcoal cards and hairline borders; depth by tone, never by shadow.
- Every action is a pill; every icon button a circle; pressing scales to 95%.
- Inter Variable is the only family, optical sizing on, tracking tightened from 14px up.
- Black rail and black title tile are the two signature surfaces; both scope the dark tokens locally.

## Colors

A near-monochrome Apple palette (parchment, ink, black) with a single blue voice and four status colours reserved for state.

### Primary
- **Action Blue** (light `--action` and `--primary`): every solid fill behind a white label (primary pill, checked checkbox, the "M" mark) and, in light theme, links, active nav icons, selection checks and tints.
- **Focus Blue** (dark `--action`, light `--ring`): the solid fill on dark surfaces and the light-theme focus ring.
- **Sky Link** (dark `--primary` and `--ring`): links, active icons, tints and focus on dark surfaces, where Action Blue sinks into the black. Also drives `::selection` (26% mix) and the caret.

### Tertiary (state only)
- **Success** (light / night pair): live realtime dot, switches in the on position, VPN ok, available/downloaded badges.
- **Warning**: health issues, pending-request counts in the rail, VPN warnings, reconnecting dot.
- **Destructive**: destructive pills, unread bell count, errors, the calendar's now-line, invalid fields.
- **Info**: queue progress text, TMDB rating chip, info badges.

### Neutral
- **Parchment** / **Night**: the page background in light / dark.
- **Card White** / **Night Card**: cards, inputs, outline buttons. **Night Popover** lifts menus and dialogs one step above dark cards.
- **Ink**: all primary text in light; **Parchment** doubles as text on dark and on the rail.
- **Secondary Ink** / **Night Secondary Ink**: descriptions, labels, metadata, placeholders.
- **Fill Gray** / **Night Fill**: secondary buttons, segmented-control track, skeletons, poster placeholders. **Hover Gray** / **Night Hover**: the ghost and menu hover fill.
- **Night Thumb**: the segmented-control thumb in dark (white in light).
- **Hairline** / **Night Hairline**: every border and separator (8% black / 10% white). **Field Stroke** / **Night Field Stroke**: input, select and outline-button strokes.
- **Rail Black**: the sidebar and the title tile, identical in both themes.

### Named Rules
**The Split Blue Rule.** `--action` paints solid fills behind white text; `--primary` paints text, icons, tints and selection. In light both are Action Blue; in dark the fill becomes Focus Blue and the text becomes Sky Link. Never put white text on `--primary` or Action Blue text on a dark surface.

**The State-Only Colour Rule.** Success, warning, destructive and info appear only to report state (badges at 15% tint, dots, counts, switch on). They never decorate a heading, card or section.

**The Third-Party Mark Exception.** IMDb yellow and the Plex sign-in gold are other brands' marks, used only on their own chips and sign-in buttons. They are not palette colours.

## Typography

**Display Font:** Inter Variable (with Inter, sans-serif)
**Body Font:** Inter Variable (same family)
**Label/Mono Font:** Inter Variable; the mono slot maps to Inter too, numerals go tabular instead.
**Marquee Font:** League Gothic Variable (`font-marquee`), for the Blockbusters marquee's letters only: the owner asked
for billboard lettering there.

**Character:** One family carries everything, standing in for SF Pro. `font-optical-sizing: auto` gives display sizes Inter Display's tighter drawing without a second font file; negative tracking from 14px up keeps it Apple-tight.

### Hierarchy
- **Display** (600, 48px at wide windows / 40px below, 1.08-1.1, -0.03em): the title on the product tile only. The year beside it drops to weight 300 in secondary ink.
- **Headline** (600, 28px, 1.14): every page title (PageHeader).
- **Title** (600, 21px, 1.19): dialog and alert titles.
- **Section** (600, 19px, 1.32): row headings on Discover and similar page sections.
- **Body Large** (400 / 600, 17px, 1.44): card titles, empty-state titles, overviews on the tile (max ~48rem).
- **Body** (400, 14px, 1.43): the default for everything else, including button labels (regular weight, as Apple sets buttons) and nav items. 13px is used for small buttons, segmented tabs and rail sub-items.
- **Label** (600, 12px, 1.34, no tracking): badges, rail section headings, fact labels (those in regular secondary ink), counts.

### Named Rules
**The One Family Rule.** Inter Variable for all text, weights 300 / 400 / 600 only (700 appears solely inside the IMDb mark). No secondary or system display face.

**The Tabular Rule.** Tables, times, progress and counts use tabular numerals.

## Layout

A fixed 244px black rail on the left, then a column with a sticky 56px frosted top bar and the main area: max width 1440px, centered, side gutters 16 / 24 / 32px by window width, 28px top padding. Page header sits 24px above content. Cards pad 20px, dialogs 24px, popovers 6px. Gaps step 2 / 4 / 8 / 12 / 20 / 24 / 32px; controls are 36px tall (32px small, 44px large). Title tiles bleed edge to edge by cancelling the main gutters and top padding, then pad 40-48px vertically. Discover rows scroll horizontally inside their own strip (posters 132-156px wide) with the gutter preserved as scroll padding; the page itself never scrolls sideways. Form rows collapse to one column when narrow.

## Elevation & Depth

Flat chrome. Depth comes from tone: page, card, popover step up in lightness in dark (night, night card, night popover) and from parchment to white in light, separated by hairlines. Dialogs sit on a 40% black scrim. The top bar is frosted (background at 80%, 24px blur, 180% saturation) so content reads through it. The single shadow in the system belongs to artwork.

### Shadow Vocabulary
- **Product shadow** (`box-shadow: 3px 5px 30px rgb(0 0 0 / 22%)`): the poster on a title tile, and nowhere else.

### Named Rules
**The No-Chrome-Shadow Rule.** Buttons, cards, menus, dialogs, inputs and the rail carry no shadow. Only the product (the poster) casts one.

## Shapes

Five radii in a ladder: 5px for tiny chips (checkbox, keycap, certification mark), 8px for inner imagery (posters, sub-nav rows), 11px for fields and rows (inputs, selects, menu items, rail items), 18px for containers (cards, popovers, dialogs, empty states), and full pills for every action, badge, search field and switch. The segmented-control track is 20px so its 30px pill thumbs sit concentric with 3px of inset. Borders are always 1px hairlines; empty states use a dashed hairline. Posters are 2:3 with a 1px hairline ring.

## Components

### Buttons
Quiet pills that shrink on press.
- **Shape:** full pill (icon buttons a 36px / 32px circle).
- **Primary:** Action fill, white regular-weight 14px label, 36px tall, 18px side padding; hover drops the fill to 90%.
- **Press / Focus:** scale to 0.95 over 150ms; focus is a 2px ring-colour outline offset 2px. Disabled at 40% opacity.
- **Secondary:** fill gray, hover to hover gray. **Outline:** card fill with field stroke (5% white in dark). **Ghost:** transparent, hover gray on hover. **Link:** `--primary` text, underline on hover, no press scale. **Destructive:** destructive fill.

### Chips (Badges)
- **Style:** pill, 12px semibold, 2px x 8px, no visible border. Default tints `--primary` at 12%; state variants tint their state colour at 15% with the state colour as text; secondary uses fill gray.
- **Rail counts:** 11px semibold pills at 20% tint (warning or primary).

### Cards / Containers
- **Corner Style:** 18px.
- **Background:** card white / night card on parchment / night.
- **Shadow Strategy:** none (see Elevation).
- **Border:** hairline.
- **Internal Padding:** 20px; header title 17px semibold, description 14px secondary ink.

### Inputs / Fields
- **Style:** 11px radius, field stroke, card fill (5% white in dark), 36px tall, 12px side padding. Inputs, selects and text areas share one field style.
- **Focus:** border turns ring blue plus a 3px ring at 25%.
- **Error / Disabled:** destructive border with a 20% destructive ring; disabled at 50%.
- **Toggles:** switches are 38 x 22px, green when on (Apple's on-state), field stroke when off; checkboxes are 16px, 5px radius, Action fill when checked.

### Segmented Control
Tabs are a fill-gray track (20px radius, 3px inset) holding 30px pill triggers in 13px secondary ink; the active one takes the thumb colour, semibold ink.

### Navigation
- **Rail:** 244px, rail black, dark tokens scoped to it in both themes. Section headings in 12px semibold secondary ink; items 36px, 11px radius, 14px parchment at 80%, icons 18px at 60%. Hover is an 8% white fill; active is a 12% white fill, semibold, with the icon in `--primary` at a heavier stroke. Children indent under a 12% white hairline. The footer holds the realtime live dot.
- **Top bar:** frosted, 56px, hairline bottom. A pill search trigger (card fill, field stroke, keycaps for Ctrl K), a pill VPN status chip toned by state, the notifications bell and the avatar menu.

### Product Tile (Signature)
The opening of every title page and the library detail sheet: a rail-black block with dark tokens scoped to it, bleeding to the window edges. The TMDB backdrop fills it at 22% opacity; the poster (128px, 176px wide on wider windows) carries the product shadow; the title is set at Display; metadata runs in 14px secondary ink separated by middots; status badge, rating chips and blue pill actions follow; facts sit in a grid of 12px labels over 14px semibold values.

### Marquee (Signature)
Discover's Blockbusters row only (`pages/discover/Marquee.tsx`, `.marquee-*` in index.css), switchable in Settings >
Extras: a tile-black fascia at 18px radius, dark tokens scoped, set like a Hollywood cinema front. A ring of bulbs
chases clockwise all the way round it (three phases, 1.35s) with a row across between the two backlit warm-white
boards (6px radius): the letterboard carries the row's name in 56px League Gothic capitals over a hairline rail and its
subtitle in 25px between two stars, each letter slightly off its track as if hung by hand; the posters (as many whole
ones as fit, no scrolling, See all at the bottom right) sit on the second board with the light tokens scoped back
(`.light`). The lights go out before the row folds away and
flicker back on; reduced motion keeps them steady. Occasions string up their own bulbs (Halloween orange and flickering,
December red and green, ...). League Gothic and the bulbs' colours exist only here.

### Posters
2:3, 8px radius, fill-gray placeholder with a hairline ring, lazy-loaded. On Discover cards the ring thickens to 2px `--primary` at 60% on hover and the title turns `--primary`; availability badges sit as small pills in the corners.

## Do's and Don'ts

### Do:
- **Do** use `--action` for solid fills behind white text and `--primary` for links, icons, tints and selection (Sky Link on dark).
- **Do** make every action a pill and every icon button a circle, scaling to 0.95 on press.
- **Do** separate surfaces with tone and 1px hairlines (8% black / 10% white).
- **Do** keep admin pages dense: 14px body, 36px controls, 20px card padding, tabular numerals.
- **Do** open title pages on the black product tile with the backdrop at 22% and the poster carrying the product shadow.
- **Do** scope `dark` on the rail and the tile so they stay black in the light theme.
- **Do** give every list a skeleton (shimmer on fill gray) and an empty state (dashed hairline, 18px radius).

### Don't:
- **Don't** put a shadow on chrome; the product shadow is for the poster only.
- **Don't** use state colours for decoration, or introduce a second accent.
- **Don't** add a second font family or a system display face; Inter's optical sizing covers display sizes. The
  marquee's League Gothic is the one exception, and it stays on the marquee.
- **Don't** raise the tile backdrop above 22%; the title and metadata on it must stay legible.
- **Don't** set button labels in semibold; Mastarr's buttons are regular weight.
- **Don't** let any page scroll sideways; horizontal scrolling lives only inside poster rows.
