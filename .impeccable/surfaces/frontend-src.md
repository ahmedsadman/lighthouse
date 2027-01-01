---
version: 1
slug: "frontend-src"
primary_target: "frontend/src"
related_targets: []
---

# Lighthouse app overhaul (all surfaces)

Scope: whole web app (Jobs, Settings, Admin users/runs, Login, Register, How it works), phone first, desktop with list + detail. Mode: Operate. Audience/job: see PRODUCT.md (owner + friends checking new matches on phones every day or two; discovery only). Proof: the LLM verdict plus the posting's own evidence sentence. Constraints: same Preact + TS app and API; one backend addition (user focus preference). Open decisions: none beyond the confirmed plan in conversation (triage list, detail panel, focus setting, admin ops view, all critique findings).

## Direction contract

THESIS: Lighthouse is a chart room for a job search: every posting is plotted against where you live and where you'd go, and the verdict is the one thing in colour. It refuses the category default of a pill-covered SaaS table.

OWN-WORLD: Blue-white chart paper ground (#eef4f6, shallows #d7e6ea), white work surfaces, deep navy engraving ink (#14324a) for all text and chrome, hairline chart rules (#c6d8de), a faint sounding/contour texture only in the top bar. Barlow Condensed for labels and tracked small caps, Barlow for reading text. Verdicts in bold vivid ink and nothing else coloured: visa sponsored #c4006a, relocation #007a3a, remote #0060c7; unknown stays navy with honest words. No badges, pills or glyph marks.

STORY: You open Lighthouse, see "New since Tue · N", scan verdict colours, open a job's detail to read the evidence sentence, tap "Open posting", and reach "You're caught up".

FIRST VIEWPORT: Phone: top bar (wordmark, run status), segmented All / Move abroad / Remote + Filters, "New since … · N" header, 3-line entries (title + company; coloured verdict; meta), bottom tab bar. Desktop: top bar with tabs; list pane ~440px left; detail pane right with the verdict as a 32px coloured headline, evidence quote, facts table, primary "Open posting ↗".

FORM: Chart room (assigned grounded direction, candidate 7), seed:f872c7b2f0faaf43; user steer: no marks, colour by kind (vivid inks). Chosen sketch: .impeccable/mocks/decision/assigned-board-colors-vivid.html

FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
