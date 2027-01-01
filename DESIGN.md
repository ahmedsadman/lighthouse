---
name: Lighthouse
description: A chart room for a job search; every posting plotted against where you live and where you'd go, with the verdict the one thing in colour.
colors:
  paper: "#eef4f6"
  shallows: "#d7e6ea"
  surface: "#ffffff"
  bar: "#f6f9fa"
  ink: "#14324a"
  ink-deep: "#0d2436"
  ink-2: "#3f5a6e"
  ink-3: "#546d80"
  edge: "#6a8494"
  rule: "#c6d8de"
  underline: "#9fb6c1"
  selection: "#b9d3dc"
  trend-bar: "#8da6b3"
  visa: "#c4006a"
  reloc: "#007a3a"
  remote: "#0060c7"
  danger: "#a1251b"
  danger-deep: "#86190f"
  danger-bg: "#fbe9e7"
  danger-line: "#f0c4bf"
  wait: "#7a4f00"
  wait-bg: "#fbf1dc"
  wait-line: "#ecd9ad"
typography:
  display:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "32px"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "0.01em"
  verdict-headline:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "32px"
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: "0.01em"
  headline:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "24px"
    fontWeight: 700
    lineHeight: 1.2
  title:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.25
  title-sm:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 700
    lineHeight: 1.3
  entry-title:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 700
    lineHeight: 1.25
  verdict-line:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.3
  body:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
  small:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.35
  label-caps:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 700
    lineHeight: 1.35
    letterSpacing: "0.12em"
  meta:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1.3
    letterSpacing: "0.02em"
  wordmark:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.14em"
rounded:
  xs: "4px"
  sm: "6px"
  md: "8px"
  seg: "10px"
  sheet: "14px"
  full: "50%"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "20px"
  space-6: "24px"
  space-7: "32px"
  space-8: "40px"
  space-9: "48px"
  space-10: "64px"
  touch: "44px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "0 20px"
    height: "44px"
  button-primary-hover:
    backgroundColor: "{colors.ink-deep}"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 20px"
    height: "44px"
  button-secondary-hover:
    backgroundColor: "{colors.surface}"
  button-disabled:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink-3}"
  button-small:
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "36px"
    typography: "{typography.small}"
  button-danger-solid:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "44px"
  segmented:
    backgroundColor: "{colors.shallows}"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.seg}"
    height: "44px"
  segmented-selected:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
  job-entry:
    textColor: "{colors.ink}"
    padding: "13px 16px 14px 12px"
  job-entry-hover:
    backgroundColor: "{colors.bar}"
  job-entry-selected:
    backgroundColor: "{colors.surface}"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "20px"
  topbar:
    backgroundColor: "{colors.shallows}"
    textColor: "{colors.ink}"
    height: "56px"
  tabbar:
    backgroundColor: "{colors.bar}"
    textColor: "{colors.ink-3}"
    height: "56px"
  menu:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "8px"
  sheet:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.sheet}"
    padding: "16px"
  notice-wait:
    backgroundColor: "{colors.wait-bg}"
    textColor: "{colors.wait}"
    rounded: "{rounded.md}"
    padding: "12px 16px"
  notice-danger:
    backgroundColor: "{colors.danger-bg}"
    textColor: "{colors.danger}"
    rounded: "{rounded.md}"
    padding: "12px 16px"
---

# Design System: Lighthouse

## Overview

**Creative North Star: "The Chart Room"**

Lighthouse is a chart room for a job search. Every posting is plotted against where the person lives and where they would go, and the verdict is the one thing on the sheet printed in colour. The ground is blue-white chart paper, the work surfaces are white, and every word, rule and control is engraved in one deep navy ink. Colour is not decoration here; it is the answer to the only question the product exists to settle: can I take this job?

The room is quiet and dense in the way a well-kept chart is dense: hairline rules instead of boxes, tracked condensed small caps for labels, tabular figures for numbers, italic for the soft voice (company names, run status, evidence quotes). The single atmospheric touch is a faint sounding texture, contour lines and depth numerals, printed in the shallows band of the top bar and in a thin strip across the top of the auth header band, nowhere else and never behind text. The product refuses the category default of a pill-covered SaaS table: no badges, no pills, no glyph marks beside verdicts, no coloured chrome.

It is phone first. On a phone the list is a single column of three-line entries with a bottom tab bar; from 960px the list becomes a 440px pane on the page's left edge and the detail opens beside it on a raised pane, the verdict set as a 32px coloured headline.

**Key Characteristics:**
- Navy ink on blue-white chart paper; white for work surfaces, a raised near-white for panes.
- Verdict colour by kind, in vivid inks, and no other hue in the user's path.
- Barlow for reading, Barlow Condensed for labels, verdict headlines and page titles.
- Hairline rules and tonal layering; shadow only on things that float.
- Honest words over marks: unknown verdicts stay in navy and say what is unknown.

## Colors

One navy ink on chart-paper blues, with three vivid verdict inks and two muted state tones that appear only where they carry meaning.

### Primary
- **Engraving Ink** (#14324a): all text, chrome, primary buttons, the selected-entry frame, tab indicators, focus rings, the new-job dot, checkbox and radio accents. Contrast 11.9:1 on paper, 13.3:1 on white.
- **Deep Ink** (#0d2436): primary button hover only.
- **Ink Secondary** (#3f5a6e): secondary text, labels in caps, inactive tabs, meta lines, company names (6.5:1 on paper).
- **Ink Tertiary** (#546d80): placeholders, disabled text, skills in meta lines, inactive phone tabs. Paper and white only (4.2:1 on shallows fails; never place it there).

### Verdict Inks
- **Sponsor Magenta** (#c4006a): visa sponsored verdicts.
- **Relocation Green** (#007a3a): relocation verdicts without visa.
- **Chart Blue** (#0060c7): remote verdicts where the person's home is covered (worldwide or named).
- Unknown verdicts ("Remote · where not stated", "Remote · some countries only") use Engraving Ink at weight 600, one step lighter than the coloured verdicts.

### Neutral
- **Chart Paper** (#eef4f6): the page ground, controls strip, sticky settings header, menu hover.
- **Shallows** (#d7e6ea): top bar and auth header band, segmented control track, skeleton bars, expanded admin button.
- **Surface White** (#ffffff): cards, tables, inputs, menus, dialogs, the selected job entry.
- **Raised Pane** (#f6f9fa): the desktop detail pane, phone tab bar, phone action bar, job hover, open admin rows.
- **Hairline Rule** (#c6d8de): every divider and card border (decorative, below 3:1 by design).
- **Control Edge** (#6a8494): borders of interactive controls (inputs, secondary buttons, steppers, radio cards, kbd), 3.5:1 on paper.
- **Underline Blue** (#9fb6c1): resting link and link-button underlines; also the scrollbar thumb.
- **Selection** (#b9d3dc): text selection background.
- **Trend Bar** (#8da6b3): past runs in the admin trend chart; the latest bar is Engraving Ink.

### States
- **Danger** (#a1251b) on **Danger Wash** (#fbe9e7), bordered **Danger Line** (#f0c4bf): errors, failed runs, destructive menu items, invalid fields, tag removal hover. **Danger Deep** (#86190f) is the destructive button hover.
- **Wait** (#7a4f00) on **Wait Wash** (#fbf1dc), bordered **Wait Line** (#ecd9ad): the pending approval queue, run warnings, stale notes.

### Named Rules
**The One Colour Rule.** In the user's path (Jobs, Settings, How it works, auth), the only hue is a verdict ink. If anything other than a verdict or an error is coloured on those pages, it is wrong.

**The Colour By Kind Rule.** Verdict colour is chosen by kind, never by confidence or decoration: visa #c4006a, relocation #007a3a, remote #0060c7, unknown stays ink. The same colour appears on the list line, the detail headline and the How it works legend.

**The Operations Tone Rule.** Wait and Danger are state tones, not palette: they appear in Admin and in error messages only where the state is real, always paired with words.

## Typography

**Reading Font:** Barlow (400, 400 italic, 500, 600, 700), with system-ui fallback. An engineered grotesque with a slight technical warmth; it carries body copy, entry titles, list verdicts and controls.

**Label Font:** Barlow Condensed (500, 600, 700), falling back to Barlow. The chart's lettering: page titles, the detail verdict headline, the wordmark, tracked small-caps labels, meta lines, kbd keys and chart numerals.

Numbers are always tabular sans figures (`font-variant-numeric: tabular-nums`), never a monospace costume. Italic is the quiet voice: company names, the run status, the evidence quote.

### Hierarchy
- **Display** (Condensed 700, 32px, 1.1, 0.01em, balanced wrap): page titles (Admin, Settings, auth cards).
- **Verdict Headline** (Condensed 600, 32px, 1.1, 0.01em): the verdict in the job detail, coloured by kind.
- **Headline** (Barlow 700, 24px, 1.2): the job title in the detail pane.
- **Title** (Barlow 700, 20px, 1.25): section headings in Settings, How it works, dialogs; admin health status uses Condensed 700 at 24px.
- **Title Small** (Barlow 700, 17px, 1.3): default h2, legend terms, empty-state titles.
- **Entry Title** (Barlow 700, 16px, 1.25): job title in a list entry; drops to 400 once seen. The company follows in italic 15px Ink Secondary.
- **Verdict Line** (Barlow 700, 15px, 1.3): the coloured verdict in a list entry; 600 when unknown.
- **Body** (Barlow 400, 15px, 1.45): reading text; reading measures capped at 62 to 68ch.
- **Small** (Barlow, 13px): hints, notes, link buttons, search notes, tables in run detail.
- **Label Caps** (Condensed 700, 13px, 1.35, 0.12em, uppercase, Ink Secondary): section labels, fact terms, table headers (0.1em), the "New since … · N" summary (in full ink). 12px in dense admin facts.
- **Meta** (Condensed 500, 13px, 1.3, 0.02em): the third line of a job entry.
- **Wordmark** (Condensed 700, 20px, 0.14em, uppercase): "LIGHTHOUSE" in the top bar; 24px in the auth band.

### Named Rules
**The Condensed Voice Rule.** Condensed letterforms speak for the chart (titles, verdict headline, labels, meta); Barlow speaks for reading. Never set a paragraph in Condensed.

## Layout

- **Container:** one page width (max 1280px) with a 24px gutter, 16px below 720px. Pages pad 32px top and 48px bottom (20px top on phones).
- **Reading pages** (Settings, How it works) keep one 720px column on the page's left edge, not centred.
- **Jobs:** full-bleed grid. Below 960px one column, where the detail replaces the list. From 960px a list pane of 440px (plus half of any space beyond 1280px, so the list keeps the page's left edge) beside a detail pane on Raised Pane; the controls strip and the detail are sticky. Between 720px and 960px the single column caps at 720px and centres. The detail reads at max 640px, padded 40/48/40/64px on wide screens.
- **Breakpoints:** 720px (phone below: bottom tab bar, no top nav, stacked forms and admin cards), 960px (split panes), `pointer: coarse` (tag controls grow to 44px).
- **Spacing rhythm:** a 4px base stepping 4, 8, 12, 16, 20, 24, 32, 40, 48, 64. Entries pad 13px/14px vertically for a three-line rhythm with 3px row gaps.
- **Chrome heights:** top bar 56px, phone tab bar 56px plus safe-area inset, touch target 44px.
- **Phone action bar:** below 960px the detail's actions pin to the bottom on Raised Pane above the tab bar, primary button 1.4x the width of the others.

### Named Rules
**The 44 Rule.** Every interactive target is at least 44px in both dimensions, including link buttons (negative margins keep text flow), tag removers on coarse pointers, and steppers.

## Elevation & Depth

Flat, with tonal layering: paper ground, white surfaces, a near-white raised pane, shallows for the band. Depth comes from hairline rules and tone, not from shadow. Shadow exists only for things that float above the page.

**Shadow Vocabulary**
- **Pop** (`0 8px 24px rgba(20, 50, 74, 0.16), 0 1px 3px rgba(20, 50, 74, 0.12)`): account and overflow menus, the filters sheet, the confirmation dialog.
- **Lift** (`0 1px 2px rgba(20, 50, 74, 0.18)`): the selected tab inside the segmented switch only.
- **Scrim** (`rgba(20, 50, 74, 0.36)`): behind the filters sheet and dialogs.

### Named Rules
**The Floating Only Rule.** Cards, tables, entries and panes never carry a shadow; if it does not float over content, it has a hairline instead.

## Shapes

Gently rounded, never soft: 8px for cards, inputs, buttons, menus and dialogs; 6px for small buttons, chips, menu items and problem lists; 10px for the segmented track (7px for its inner tab); 14px top corners for the phone sheet; 4px for skeleton bars and kbd; circles only for the avatar, the new-job dot, status dots and the spinner. Borders are 1px hairlines (Hairline Rule on surfaces, Control Edge on controls). Active indicators are 3px ink bars with rounded outer corners, under top tabs and admin tabs, over phone tabs. Evidence quotes hang off a 2px ink left rule.

## Components

### Buttons
Plain, inked, 44px tall.
- **Primary:** Engraving Ink fill, white text, 600 weight, 8px radius, 0 20px padding; hover Deep Ink. Used once per view (Open posting, Done, Save actions).
- **Secondary:** transparent with a Control Edge border, ink text; hover fills white.
- **Ghost:** no border, Ink Secondary; hover paper fill and ink text.
- **Small:** 36px, 0 12px, 13px, 6px radius (raised to 44px in Admin).
- **Danger:** danger-coloured text on a secondary; **Danger Solid** fills Danger with white text, hover Danger Deep, only in confirmation dialogs.
- **Disabled:** paper fill, rule border, Ink Tertiary text, default cursor.
- **Link button:** text that reads as a link (13px, Ink Secondary, Underline Blue underline at 3px offset) with a 44px tap area; hover ink with a full-colour underline.
- Icons are 18px stroke SVGs (stroke 2, round caps) in currentColor; "Open posting" carries an outbound arrow icon.

### Segmented kind switch
A shallows track (10px radius) of three 44px buttons (All / Move abroad / Remote, 0.7 : 1.4 : 1 columns); the selected one shows a white inner tab with the Lift shadow and ink text; others Ink Secondary, ink on hover. Sits beside a Filters secondary button that shows "Filters · N" and swaps its icon for a spinner while loading.

### Inputs and search
White, 1px Control Edge border, 8px radius, 44px, 12px inline padding; labels 13px 600 ink above. Invalid: Danger border plus a 1px Danger ring, with an inline error line (icon and 13px danger text) below. The search field wraps an icon and input and draws the focus outline on the wrapper.

### Radio cards and tags (Settings)
Radio cards: white, Control Edge border, 8px radius; hover ink border; checked ink border plus a 1px inset ink ring. Tags: white, hairline border, 40px (44px on coarse pointers), with a remove button that turns Danger on Danger Wash on hover.

### Job entry (signature)
A three-line entry on a 22px gutter: a new-job 8px ink dot in the gutter, then title (700, drops to 400 once seen) and italic company, then the coloured verdict line, then the condensed meta line (seen state, years, date, source, skills in Ink Tertiary). Hairline rule between entries. Hover Raised Pane; selected entry white with a 2px inset ink frame. Loading dims the feed to 50% opacity; skeleton entries use shallows bars.

### Job detail (signature)
Job title (Headline), "Company · where" line, then a hairline and the verdict as a 32px condensed headline in its ink, an optional note, the evidence block (Label Caps "From the posting", or the source's own name such as "From Arbeitnow" when a visa verdict rests on the source's visa tag with no quoted sentence; italic 16px quote on a 2px ink left rule, clamped to 3 lines with a "Show all" link button), a facts list (128px caps terms, 104px on phones, hairline rows, long lists folded with "and N more"; a remote job's "Remote from" row is dropped when the quoted posted location already lists the same countries, so a list is never shown twice), then actions (Open posting primary, Mark seen/unseen secondary), a "How verdicts are checked" link and the keyboard legend in kbd keys.

### Navigation
- **Top bar:** shallows band with contour texture, 56px, hairline bottom. Wordmark, nav links (600, Ink Secondary; current ink with a 3px bar under it), the open middle printing depth numerals only where a whole 240px tile fits, italic run status, 32px ink avatar in a 44px button.
- **Phone tab bar:** fixed bottom, Raised Pane, hairline top, 24px stroke icons over 12px 600 labels in Ink Tertiary; current tab ink with a 3px bar on top.
- **Admin tabs:** the same ink bar treatment on a hairline baseline.

### Menus, sheet and dialog
White, hairline border, 8px radius, Pop shadow. Menu items 44px, 6px radius, paper on hover; destructive items Danger with Danger Wash hover. The phone filters sheet rises from the bottom (14px top corners, max 85dvh) over the scrim. The confirmation dialog is 460px max, 24px padding, actions right-aligned (full-width halves on phones).

### Cards, tables and admin
Cards and table cards are white with hairline border, 8px radius, no shadow. Table headers are Label Caps; numeric columns right-aligned, tabular. Status is a word with a 7px dot (ink for OK with an Ink Tertiary dot, Wait for warnings, Danger for failures, a hollow ring for busy), never a pill. Cells that are bad or warning tint with their state wash. Below 720px tables become stacked cards. The pending approval queue is the one Wait-washed card list.

### Notices and flashes
A white or state-washed strip, hairline or state-line border, 8px radius, 12px 16px padding, text plus an optional link button.

## Do's and Don'ts

### Do:
- **Do** print verdicts in their kind's ink (visa #c4006a, relocation #007a3a, remote #0060c7) and keep unknown verdicts in ink #14324a at weight 600 with words that say what is unknown.
- **Do** set all other text and chrome in Engraving Ink and its two secondary steps (#3f5a6e, #546d80), with #546d80 only on paper or white.
- **Do** separate with 1px #c6d8de hairlines and tonal steps (paper, white, #f6f9fa) instead of shadows or boxes.
- **Do** use tracked condensed small caps (13px, 700, 0.12em) for labels that name the content beneath them: fact terms, table headers, section labels.
- **Do** give every control a 44px target and a 2px ink focus outline at 2px offset.
- **Do** use tabular sans figures for every number.
- **Do** keep the sounding texture inside the shallows band (the top bar, and an 18px contour strip at the top of the auth header, above the wordmark), never behind text, and depth numerals to whole tiles in the top bar's open middle.
- **Do** respect reduced motion: the skeleton stops pulsing and the spinner slows to 2.4s.

### Don't:
- **Don't** colour anything else in the user's path: no coloured buttons, links, icons, headers or backgrounds.
- **Don't** add badges, pills or glyph marks (ticks, stars, flags) beside verdicts; the coloured words are the mark.
- **Don't** use a monospace face for numbers or data.
- **Don't** put shadows on cards, entries, tables or panes; Pop is for menus, the sheet and dialogs, Lift for the segmented tab only.
- **Don't** use the Wait or Danger tones as decoration or without words.
- **Don't** place a small-caps label above a headline as a kicker or eyebrow; caps labels name data, they never introduce a title.
- **Don't** fade seen jobs below full contrast; seen state is shown by the title dropping to weight 400 and the word "Seen".
