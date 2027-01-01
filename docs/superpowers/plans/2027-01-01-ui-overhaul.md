# UI overhaul ("Chart room") — Plan

Confirmed by the owner on 2027-01-01. Inputs every task must read first:
- `PRODUCT.md` (product truth), `.impeccable/surfaces/frontend-src.md` (direction contract).
- Chosen sketch (composition, palette, type, density): `.impeccable/mocks/decision/assigned-board-colors-vivid.html` (desktop 1024 frame + phone 390 frame).
- Critique findings to resolve: `.impeccable/critique/2027-01-01T07-02-12Z__frontend-src.md` ("All Findings" table, F1–F54).
- `~/.claude/skills/impeccable/reference/craft-floor.md` before any UI edit; `~/.claude/skills/impeccable/reference/mode-operate.md` (world lends only type, palette, density; standard controls).

Rules: TDD for logic (vitest in `frontend/`, pytest for backend), keep all existing tests green or update them deliberately,
never `git add -f`, conventional commits with no co-author/AI attribution lines, do not push, do not rebuild or restart
the Docker containers. Node: `export PATH=$HOME/.nvm/versions/node/v26.14.0/bin:$PATH`.

Design tokens (from the contract): paper `#eef4f6`, shallows `#d7e6ea`, surface `#ffffff`, ink `#14324a`, secondary ink
≥4.5:1 on paper and white, rules `#c6d8de`, verdict inks (bold): visa `#c4006a`, relocation `#007a3a`, remote `#0060c7`,
unknown = ink. Fonts: Barlow (reading) and Barlow Condensed (labels, tracked small caps), self-hosted via @fontsource.
No badges/pills/glyph marks for verdicts; colour only for verdicts; ≥44px touch targets; AA contrast everywhere.

## Task 1 — Tokens and app shell
theme.css rewritten on the tokens; @fontsource Barlow + Barlow Condensed replace DM Sans/JetBrains Mono; desktop top bar
(wordmark, tabs Jobs/Settings/Admin with pending-approval count for admins, run status, account menu); phone bottom tab
bar; shared page container (fixes Admin margins); favicon; per-route document titles; boot skeleton; footer removed
(How it works moves into the account menu / nav). Critique: F18, F29, F46, F50, F51, F52, F53, F54 (shell parts).

## Task 2 — Jobs
Backend: extend the jobs API with what the detail needs (evidence quotes, work mode, remote scope, all locations,
all titles, all requirements) and a text search `q` (title/company), keeping existing fields. Frontend: phone list of
3-line entries (title + company; verdict in its colour with a location summary such as "Remote · 42 countries incl.
Bangladesh"; meta YoE · posted · source + ≤3 skills), desktop list + detail pane (verdict headline, "From the posting"
evidence, facts, "Open posting ↗", "Mark seen"), selection by click/Enter, shortcuts j/k/o/v; "New since … · N" header,
tab-title count, "Showing N of M", "You're caught up"; filters (kind, min YoE, hide seen, search) in the URL; seen jobs
stay readable; loading/error/empty states. Critique: F1–F14, F16, F17, F19, F25 (Jobs side).

## Task 3 — Settings and focus preference
Backend: migration 0004 adds `users.focus` ('relocation' | 'remote' | 'both', default 'both'), exposed in the settings
API; Jobs defaults its kind filter to it. Frontend: "What are you looking for?" choice; inline per-field errors; a
"Saving… / Saved" indicator; single column without side nav; no horizontal overflow on phones; SVG-free country names
(no emoji flags); copy fixes. Critique: F20–F28.

## Task 4 — Admin
Runs: last-run health card (status with error counts, cost, new jobs for users, duration), cost/new-jobs trend over
recent runs, confirmation before Run now (last run's cost and duration), readable tables (right-aligned tabular
numbers, labelled token columns, h/m durations), a true funnel with side counters, source labels shared with Jobs,
no env-var names; Users: pending approvals first as a queue, confirmation before Make admin (moved to an overflow
menu), country names, honest variants status with legend; phone: stacked cards. Critique: F30–F43.

## Task 5 — Auth, How it works, session states
Login/Register with wordmark, one-line description, approval note, visible password rule with inline validation;
session-expired notice and return to the original page; blocked-account screen that says which and what to do;
About becomes "How it works" with the verdict colour legend, the 48-hour cadence and how verification works.
Critique: F44, F45, F47, F48, F49.

## Task 6 — Inspect and finish (controller)
Captures per page at 1440x900 and 390x844 into `.impeccable/review/`, detector on changed files, finish review by
`impeccable-finish-reviewer`, fixes, then `impeccable-documenter` writes DESIGN.md and `.impeccable/design.json`.
Deploy only with the owner's go.
