# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
The owner and a few friends (open registration with admin approval; may grow later). Each is looking for either an
onsite job abroad with genuine relocation or visa support in the countries/cities they target, or a remote job open
to the country they live in, or both. They check new matches mostly on their phones, every day or two, in short
sessions ("anything new worth opening?"). One of them (the owner) is also the admin.

## Product Purpose
Find jobs that match a person's titles and are actually open to them: relocation/visa support verified from the
posting, or remote eligibility for where they live, filtered by citizenship, residence and minimum experience.
Success: a user opens Lighthouse after a run, sees what's new and whether each job fits, and opens the good ones
without wading through postings they can't take.

## Positioning
The verdict is the product: each job is checked (by an LLM, after cheap keyword and location filters) for relocation
support, visa sponsorship and remote eligibility, against the user's own citizenship, residence and targets. General
job boards list jobs; Lighthouse says which ones this person can realistically take.

## Operating Context
- One shared run every 48 hours fetches company ATS boards (Greenhouse, Ashby, Lever) and job boards (Himalayas,
  Arbeitnow, Hacker News "Who is hiring", We Work Remotely); new matches appear after each run.
- Discovery only: Lighthouse finds and explains jobs and tracks new vs seen; applying and tracking applications
  happen elsewhere.
- Each user chooses their focus (move abroad, remote from home, or both) and the app defaults to it.
- Phone first, web only (no email or push digest).

## Capabilities and Constraints
- Jobs list: title, company, location, fit verdict (relocation / relocation + visa / remote worldwide / remote in
  your region / remote, scope not stated), short requirement tags, years of experience, source, posted date;
  new/seen state with hide-seen; filters for kind and minimum experience.
- Settings: job titles (generated variants hidden from users), target countries/cities, citizenship, residence,
  timezone, minimum experience. Changes apply from the next run.
- Admin: approve/suspend users, last active, runs with cost, tokens, funnel, per-source results and LLM breakdown;
  a manual run spends OpenRouter credit and takes about 80–95 minutes.
- Cookie sessions extended while active. Self-hosted on a small VPS; Preact + TypeScript + Vite frontend.
- Location strings can be very long (multi-country remote postings list 40+ countries).

## Brand Commitments
Name: Lighthouse. The current "Sage" theme was picked by the owner from mockups, but the owner has invited a
complete visual overhaul.

## Evidence on Hand
Real job data in the running instance (hundreds of matches per user); no testimonials, press or marketing assets.
Do not invent user counts, success stories or metrics.

## Product Principles
- The fit verdict leads; everything else supports the decision to open a job or skip it.
- Never hide a genuine opportunity: when in doubt, show it and say what is unknown.
- Say what is new since the last visit, and when the list has been fully seen.
- Honest, specific copy: explain consequences and unknowns plainly.
- Cheap and quiet to run: no features that multiply background cost.

## Accessibility & Inclusion
Readable contrast (WCAG AA) including seen/secondary text; touch targets sized for phones; full keyboard use.
