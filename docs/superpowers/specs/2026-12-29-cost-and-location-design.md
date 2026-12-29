# Cheaper classification and location-aware filtering — Design

Date: 2026-12-29 · Status: approved by owner in conversation · Extends spec `2026-12-28-lighthouse-design.md` §8–§11

## Why
Test run 2 cost $0.83 for 1,799 classifications ($0.46 per 1,000) and stopped on a 402. Investigation:
- DeepSeek/Luna list prices were not the problem. Cost came from hidden reasoning tokens (DeepSeek ~600/job,
  billed as output) and OpenRouter's default routing (DeepSeek V4.1 Flash 1214 has 71 providers from $0.02/$0.10
  up to $0.90/$3.65 per M tokens; default routing spread calls over pricier ones).
- 80% of classified jobs reached no user: 219 onsite/hybrid jobs located only in non-target countries (0
  delivered), 768 remote jobs located only in foreign countries (136 delivered as "unspecified" noise, mostly
  US/Canada), 543 onsite/hybrid jobs whose location named no country (12 delivered).
- Requirements were full sentences: about half of each stored answer, and not useful in the table.

43-posting benchmark (2026-12-29, same prompt and schema):

| Setup | Reloc | Visa | Mode | Scope | Auth | Reasoning tok/job | $ per 1k |
|---|---|---|---|---|---|---|---|
| DeepSeek 1214, reasoning off, cheapest provider | 97.7% | 100% | 100% | 97.7% | 97.7% | 0 | 0.026 |
| DeepSeek 1214, effort minimal (ignored), cheapest provider | 100% | 100% | 100% | 97.7% | 95.3% | 605 | 0.062 |
| GPT-6 Luna, effort minimal, OpenAI flex | 100% | 100% | 100% | 97.7% | 95.3% | 91 | 0.143 |

Owner's choice: **DeepSeek 1214, reasoning off, cheapest provider.**

## 1. Model and routing
- `OPENROUTER_MODEL` default `deepseek/deepseek-v4.1-flash-1214`.
- `OPENROUTER_REASONING` (default `off`): `off` → `"reasoning": {"enabled": false}`; `default` → no reasoning key;
  `minimal|low|medium|high` → `"reasoning": {"effort": <value>}`. Other values fail config validation.
- `OPENROUTER_PROVIDER_SORT` (default `price`): `price|throughput|latency`, or empty for OpenRouter's default
  balancing. Every request sends `"provider": {"require_parameters": true}` (only providers that support strict
  `response_format`) plus `"sort": <value>` when set.
- Both apply to classification and title-variant calls. `scripts/benchmark_models.py` gains `--reasoning` and
  `--provider-sort` (defaults: the settings' defaults) so the benchmark measures what production sends.

## 2. Token breakdown per run
- `LLMUsage` gains `tokens_reasoning` (`usage.completion_tokens_details.reasoning_tokens`), `tokens_cached`
  (`usage.prompt_tokens_details.cached_tokens`) and `provider` (top-level `provider` of the response); missing or
  malformed values are 0 / None.
- The run's `details.llm = {calls, tokens_reasoning, tokens_cached, providers: {name: calls}}` (no migration;
  also in the `run_finished` log line). `calls` counts billed responses (those that returned usage).
- Admin → Runs expanded row shows one line: "LLM: 1,203 calls · 0 reasoning · 0 cached tokens · Baidu 1,190,
  PrimaLabs 13".

## 3. Compact answers and requirement tags
- `employment_type` is removed from the schema and prompt (never shown or used; the column stays, NULL for new
  classifications).
- `relocation_evidence` / `visa_evidence`: a quote of at most ~25 words, only when relocation_support is true /
  visa_sponsorship is "yes"; otherwise null. Stored text is cut to 300 characters.
- `requirements`: at most 6 short tags (1–4 words) naming concrete skills, tools, licences or certifications
  specific to the role's field. Examples in the prompt: software → "Python", "Go", "OOP", "Kubernetes";
  nursing → "RN license", "NCLEX", "BLS", "ICU". No sentences, soft skills or years of experience.
  Validation keeps only tags of ≤ 5 words and ≤ 40 characters, trims, de-duplicates case-insensitively, caps at 6.

## 4. City and subdivision lookup (GeoNames)
- `scripts/build_cities.py` turns GeoNames `cities15000` (cities with ≥ 15,000 people; CC BY 4.0) into
  `src/lighthouse/matching/data/cities.tsv.gz`: one line per folded name, `name<TAB>CC[,CC...]<TAB>MAJOR[,...]`,
  where MAJOR lists the countries in which the name belongs to a major city (population ≥ 500,000 from column 14,
  or feature code PPLC = national capital; empty when none). Manual aliases count as major. ~14k keys are major.
  Names used: the name, the ASCII name, and alternate names that are Latin-script, capitalised, not all-caps,
  ≥ 4 characters and digit-free. Keys shorter than 3 characters, country names/aliases, region words, county and
  area names that job locations use like cities (Kent, Essex, Surrey, Cornwall, East Bay, Thames Valley,
  Limburg, …) and a small deny list (remote, hybrid, onsite, office, home, anywhere, worldwide, global, flexible,
  multiple, various, valley, …) are dropped.
  ~122k names; ~11 MB in memory (the major map adds ~0.4 MB), ~0.2 s to load on first use. A few manual
  aliases: "nyc", "bay area", "silicon valley", "new england" → US. README credits GeoNames.
- Subdivisions: US states + DC, Canadian provinces/territories and Australian states/territories, by full name
  (whole words, case-insensitive) and by code only after a comma in the original text (", CA", ", NSW",
  uppercase). A code also counts as the ISO country with the same code, if any ("Berlin, DE" → {US, DE}), and an
  uppercase ISO 3166-1 alpha-2 country code after a comma counts as a hint too ("Paris, FR" → {FR}).
- `geo.location_countries(text) -> frozenset[str]`, by segment: the location is split on ";", "|", "/", "&",
  " and ", " or " and newlines (Lever and Himalayas join several locations with "; "). Country names containing
  "and" are kept whole first ("Bosnia and Herzegovina", "Trinidad & Tobago", "St. Kitts and Nevis"). Each segment
  is resolved on its own; a segment that resolves to nothing and holds only workplace words ("Remote", "Hybrid",
  "On-site") is skipped; any other unresolved segment makes the whole location unknown (empty → keep). The result
  is the union of the segments ("San Francisco, CA; London, United Kingdom" → {US, GB}; "Remote, US/CA" →
  {US, CA}). Per segment, country first:
  1. Country names/aliases found (`countries_in`) → those countries, plus the countries of a code after a comma
     that contradicts them ("Panama City, FL" → {PA, US}; "Lebanon, NH" → {LB, US}; "Austin, TX, USA" → {US}).
  2. A segment that is only an uppercase code ("CA", "NZ") → that code's countries.
  3. Else subdivision countries H and city countries C (union over every city name found; n-grams of up to 4
     words, longest first, non-overlapping). If both: C ∩ H, or C ∪ H when that is empty; H alone → H.
  4. Without H, only MAJOR cities count: their MAJOR countries ("London" → {GB}; "San Francisco" → {US}). A small
     town alone ("Kent", "Limburg", "Colonia, Alemania") leaves the segment unknown (doubt → keep).
  Examples: "San Francisco, CA" → {US}; "Cambridge, MA" → {US}; "Berlin, DE" → {DE}; "Toronto, ON" → {CA}.
  "New England" and "Port of Spain" are masked before looking for country names; "NZ" is an alias of New Zealand.
- For long texts (descriptions), uncached: `geo.countries_named(text)` (the `countries_in` rules without its
  cache) and `geo.major_city_countries(text)`: the same longest-first n-gram scan, but a name starts only at a
  capitalised word and counts only through its MAJOR countries, so small towns named like words ("Reading",
  "Bath", "Nice") never count.

## 5. Location pre-filter (before the keyword gate and the LLM)
Facts are computed once per candidate:
- `countries = location_countries(location_raw)`;
- `looks_remote` (existing: source flag, or the remote keyword match on title/location/description);
- `worldwide`: title or location contains worldwide / anywhere / global(ly) / international / "any location"; or
  the description contains a remote-scope phrase: "work from anywhere", "anywhere in the world", "remote
  worldwide|globally|anywhere", "worldwide|globally remote", "fully distributed", "location independent",
  "regardless of (your) location", "from any country|location", "(in|from) any time zone", "wherever you are",
  "wherever they are", "wherever you live", "wherever you're based", "from wherever", "hire (from) anywhere".
  "global leader", "fully remote", "100% remote" or "globally distributed team" alone do not count;
- `regions`: region names (Europe, EU, EEA, Schengen, EMEA, Americas, North America, LATAM/Latin America/South
  America, APAC/Asia-Pacific, Asia, Middle East/MENA, Africa, Oceania/ANZ) in the title or location, or in the
  same sentence as "remote" in the description;
- `utc_offset`: an explicit UTC/GMT offset ("UTC+2", "GMT-5") in the title/location or a remote sentence;
- `mentioned` (onsite and remote): countries the description names (`countries_named`) ∪ countries of the major
  cities it names (`major_city_countries`).

The description is scanned once per candidate, and only when the location is known (an unknown one is kept
anyway; a stored description is decompressed only then, and released again when the candidate is rejected or
fails the gate); regions and offsets are looked for in it only for remote jobs. ~1–1.5 ms per 7 KB description.

Per title-matched user, a candidate is kept when:
- `countries` is empty (unknown → doubt → keep), except that a remote job naming a region in its title or
  location counts as having a known location ("Remote (EMEA)" is not kept for a user residing in BD and targeting
  only JP); regions found only in the description never make a location known; or
- `countries` or `mentioned` contains a target country (the residence does not count for `mentioned`), or a target
  city is named in the location or anywhere in the description; or
- remote: `countries` contains the residence country, or `worldwide`, or `regions` overlaps the regions of the
  residence or a target country, or `utc_offset`, or the residence is unknown (cannot exclude).

A job kept for no user stays pending (unchanged behaviour), so a later user it fits can still get it.

## 6. Post-classification rule for remote jobs
`remote_label`: a remote job whose `remote_scope` is "unspecified" and whose extracted `locations` name at least
one country, none of them the user's residence or a target country, is not delivered. Other scope types are
unchanged. Already delivered rows are never removed (permanent log).

## 7. Rate-limit leftovers
- `RateControl.get`: a 429 slows the host down only on a request's first attempt; its retries do not compound.
- `refresh_dataset`: a failing `rollback()` after a database error is logged and never raised.
- `fetch_boards` (concurrency > 1): each worker posts its end-of-work sentinel in `finally`.

## Out of scope
Description trimming (rejected by owner); bulk cleanup of existing rows (operational step, owner's call);
GeoNames refresh automation (the file changes rarely; rerun the script).
