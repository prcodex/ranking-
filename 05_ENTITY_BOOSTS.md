# 05 — Entity boosts: the per-entity overlay

> When the user names a specific person, institution, or publication, the formula isn't enough. The entity overlay injects rows from that entity's own feed, ranked separately from the semantic pool.

> **Correction pass — 2026-07-09.** This doc was originally written against the April 2026 state. Five things have since changed or turned out to differ from the live behavior; three additional mechanisms were missing. All corrections are marked inline with `[UPDATED 2026-07-09]` tags. The corrections were made after diffing against `m3xa_rag_8550.py:291-410` (`_institution_boost` function) and `entity_registry.py` on R6G.

The system has **88 entity files** in the House MCP (one per entity, named `entity_<slug>.md`) as of July 2026 — up from ~63 at the original writing. Each one is a small YAML-frontmatter contract plus prose notes. The resolver detects an entity name in the query and uses the file to shape retrieval. [UPDATED 2026-07-09 — entity count refreshed.]

## A) Anatomy of an entity file

Here is the canonical shape, from `entity_schema.md`:

```yaml
---
name: Javier Blas
type: person                      # person | institution | publication | podcast | desk
scope: [macro, geopolitics, iran] # which RAG instances consider this entity
aliases: [blas, javierblas, "javier blas"]
entity_status: active

# Ranking overlay
boost_mode: boost                 # incidental | boost | anchor
boost_multiplier: 1.0             # global weight
scope_multiplier: {iran: 1.5}     # per-scope override
time_window_hours: 24             # starting retrieval window
importance_threshold: 0.5         # min source_importance to trigger anchor
max_boost_rows: 8                 # cap on injected rows
junk_bypass: true                 # equivalent of priority=high in DB

# Ingestion paths
ingestion:
  - method: twitter
    handle: javierblas
    source_id: javierblas
    weight: 1.0
    status: active

origins:
  added_on: 2026-03-14
  proposed_by: manual
  migrated_from: _INSTITUTION_KEYWORDS
  discovery_context: oil + sanctions specialist
  related_entities: [bloomberg, anasalhajji]
  soul_references: [soul_iran.md, soul_sources.md]
---

# NOTES (free prose for Haiku synth)

Oil-and-sanctions specialist at Bloomberg Opinion. Cite as "Blas (date) argues...".
On Hormuz / Iran energy: pair with @anasalhajji for oil-market view.
On general macro: lower weight; he's not a rates analyst.
```

## B) The three boost modes

This is the core decision: **how aggressively does naming this entity reshape the result?**

| Mode | Behavior | Use case |
|---|---|---|
| `incidental` | No injection. Entity name detected, but only naturally-matching rows are shown. | An entity that's frequently mentioned by others but rarely the primary source. ("Citi" before Citi got a Twitter feed.) |
| `boost` | Inject up to ~5 rows from the entity's `source_ids`. Prepended to the semantic result. | The default. ~80% of entities use this. |
| `anchor` | Inject up to `max_boost_rows` rows (typically 8-10). DIRECT rows fill first, CITED backfills any remaining slots. Prepended to the **top** of results. | Authoritative entity on the topic. BankNews1 on Fed, Provider2 on China, Blas on oil. |

**[UPDATED 2026-07-09 — anchor split correction.]** The original doc said anchor mode used a "60% direct, 40% cited" split. The live code doesn't do that. It does: **DIRECT fills first up to `max_boost_rows`, then CITED backfills whatever's left**. See `remaining = limit - len(extras)` at `m3xa_rag_8550.py:369`. So a query naming an active entity (Blas, Bremmer, DeItaone) with recent posts gets *all* DIRECT rows and zero CITED. A query naming a low-frequency entity (Pape, Ferguson) with no recent posts gets zero DIRECT and up to `limit` CITED. The 60/40 balance was never a real property; the code has always been direct-preferred with cited backfill.

**[UPDATED 2026-07-09 — anchor upgrade rule softened.]** The original doc claimed a `boost` entity upgrades to `anchor` when `source_importance > importance_threshold`. In the live code, there's no such threshold check inside `_institution_boost`. The boost limit is passed in as a parameter from upstream. The actual behavior is closer to "if the entity's declared `boost_mode` is `anchor` and `source_importance` is meaningfully high, use `max_boost_rows`; else use the default 5-row limit." The threshold value in the entity file is documentation of intent, not a strict gate. So the upgrade rule is a target, not a mechanism.

## C) DIRECT vs. CITED rows

The boost has two flavors of injection, distinguished by *who* said the thing:

- **DIRECT**: rows whose `username` is in the entity's `source_ids`. ("A tweet FROM Blas about Hormuz.")
- **CITED**: rows whose `content_text` mentions the entity by canonical name. ("A Reuters wire that QUOTES Blas saying Hormuz throughput is down.")

Direct rows rank above cited. The actual mechanism, verified against `_institution_boost` at `m3xa_rag_8550.py:333-357`, is: **DIRECT fills first up to `max_boost_rows`; CITED fills any remaining slots via `remaining = limit - len(extras)`**. There is no fixed proportional split. [UPDATED 2026-07-09 — corrected the "60/40 balance" claim from the earlier version.]

Practical consequences of the direct-preferred fill:
- **High-frequency entities dominate their own boost slots.** For a query "Blas on Hormuz", Blas's recent tweets fill all 8 DIRECT slots and CITED never fires. You never see "Reuters citing Blas" alongside "Blas himself" in the same boost pool. This is fine when the entity is active; it's an issue when the entity is silent (see below).
- **Low-frequency entities can degenerate to CITED-only.** If Pape hasn't posted in a week and the query names him, DIRECT returns zero rows and CITED backfills all `max_boost_rows`. The response now leads with "as X, Y, and Z have all noted about Pape's argument..." rather than Pape's own voice. This is the biggest silent-failure mode of the current design; see recommendations in §K.

For a query like "What does BankNews1 think about Fed?":
- DIRECT (fires first): BankNews1's own emails, top-of-mind notes, tweets from bn1_research/bn1_markets. Typically fills most or all slots when the entity is active.
- CITED (backfills): only if DIRECT didn't fill. Reuters covering "BankNews1 raised its Fed forecast", Bloomberg quoting BankNews1 chief economist, etc.

Both, when present, end up in the response. The synthesizer (Sonnet) is told to attribute claims to *the entity* when the source row is from the entity's own feed, and to attribute to *the citing publication* when the row only mentions the entity.

## D) `boost_multiplier` and `scope_multiplier`

Two knobs to tune global vs. per-scope behavior.

`boost_multiplier` is a global weight applied on top of any boost mode. `1.0` = neutral. `>1.0` = promote across all scopes. `<1.0` = demote globally.

`scope_multiplier` is a per-scope override:
```yaml
scope_multiplier: {iran: 1.5, macro: 1.0}
```
On an Iran query, multiply this entity's boost contribution by 1.5×. On a macro query, leave it at 1.0×.

This is where you encode "this person matters more on Iran than on rates" without splitting them into two entities. Vali Nasr has `scope_multiplier: {iran: 1.5, macro: 0.8}` — strongly boosted on Iran queries, gently demoted on pure macro.

**[UPDATED 2026-07-09 — scope coverage narrowed.]** In practice, `scope_multiplier` is populated only on the subset of entities that need it — mostly dual-scope Iran entities (Blas, Alhajji, Vali Nasr, Ferguson) and a small number of Brazil-adjacent macro entities. The doc originally read as if every entity carried a `scope_multiplier`; most in fact don't. Entities without it default to 1.0 uniformly across scopes.

## E) `time_window_hours` — adaptive expansion

Every retrieval starts with a time window. `time_window_hours: 24` means: first try the last 24h. The resolver **adaptively expands** the window if fewer than 3 rows match:

```
24h → 168h (1 week) → 720h (30 days)
```

This is critical for low-frequency entities. Pape (war studies) doesn't tweet every day. A 24h-only window would silently drop him on a query that should surface him. The adaptive expansion catches that.

The flip side: high-frequency entities like @DeItaone need `time_window_hours: 6` so a "this week" query doesn't drown in 600 squawks. Each entity tunes its own start window.

## F) `junk_bypass: true`

This is the equivalent of `priority = high` in the source DB, but expressed at the **entity** level instead of the **source** level. With `junk_bypass: true`, the entity's rows are never demoted by:

- `ai_score ≤ 3` (the tweet-ingestion junk flag from doc 02)
- `priority = low` on the source row
- a low M / G combo on the source row

The entity file *overrides* all of these. The reasoning: if the entity is curated into the system, the curator already made the call.

Use sparingly: it disables the system's automatic quality controls. Reserved for entities like @DeItaone (whose breaking-news tweets are deliberately terse — Haiku scores them 4-5 because they look like fragments, but they're the *whole point*) or Bremmer (whose thread-starter tweets are short but anchor important threads).

## G) [ADDED 2026-07-09] Recency cutoff — the time gate the doc missed

The live `_institution_boost` function takes a `recency_cutoff_hours` parameter that hard-drops rows older than the cutoff **from both DIRECT and CITED layers**, before either fills. This is documented in `fix_9943279b_recency_marker.md` in the House.

```python
if recency_cutoff_hours and recency_cutoff_hours > 0 and 'created_at_dt' in df.columns:
    _cutoff = pd.Timestamp(datetime.utcnow() - timedelta(hours=recency_cutoff_hours))
    _before = len(df)
    df = df[df['created_at_dt'].notna() & (df['created_at_dt'] >= _cutoff)]
    print(f"[InstitutionBoost] recency cutoff {recency_cutoff_hours}h: {_before} -> {len(df)} rows")
```

**Why the cutoff exists.** Before the fix, "as of now" Iran queries were pulling March articles into the DIRECT layer because Bremmer's activity was thin in the recent 24h and the boost pool was reaching back to whatever the DB had. The cutoff was added to enforce recency at the retrieval layer instead of relying on freshness weight alone.

**Practical impact on the macro/geo agent.**
- On a "latest Iran take" query with a 24h cutoff and Bremmer as the resolved entity: if Bremmer hasn't tweeted in 24h, DIRECT returns zero rows. CITED then backfills with 24h-old wire mentions of Bremmer. If the wires haven't discussed Bremmer either, both layers return empty and the boost silently degrades to nothing.
- On a research-style query with no cutoff (or a 168h/720h cutoff): the historical DIRECT pool is available, and the boost typically fills.

**Interaction with `time_window_hours`.** The `time_window_hours: 24` field in the entity file is a *starting* window for the resolver's adaptive expansion (24h → 168h → 720h). The `recency_cutoff_hours` in `_institution_boost` is a *hard cap* independent of the entity file. They can conflict: an entity with `time_window_hours: 24` and adaptive expansion to 720h will still be trimmed to 24h at boost time if the call passes `recency_cutoff_hours=24`. In practice, the cutoff wins when both are set.

**Not in the entity file.** The `recency_cutoff_hours` is passed as a function argument, not read from `entity_*.md`. It's set upstream in the RAG entry point based on query intent (breaking-news queries get a short cutoff; research queries get none).

## H) [ADDED 2026-07-09] "Well-represented" short-circuit — the boost that doesn't fire

Before firing either layer, the code checks whether the top-20 semantic results already contain the entity:

```python
top_n = results_tweets[:20]
top_mentions = sum(1 for tweet in top_n
                   if any(v.lower() in str(tweet.get('text', '')).lower() for v in inst_variants))
top_direct = sum(1 for tweet in top_n
                 if str(tweet.get('username', '')).lower() in direct_usernames)

if top_mentions >= 3 and top_direct >= 1:
    print(f"[InstitutionBoost] {inst_key} well-represented: {top_mentions} mentions + {top_direct} direct — no boost needed")
    return []
```

**Behavior.** If the semantic layer already surfaced ≥3 rows mentioning the entity AND ≥1 row from the entity's own feed, the boost is skipped entirely. Zero extras injected.

**Why this exists.** When the query is naturally about the entity ("Goldman on Q3 rates"), the semantic retrieval usually surfaces enough Goldman rows organically. Injecting 8 more Goldman rows on top would over-represent Goldman at the expense of citing publications and market context. The short-circuit prevents that.

**Practical impact.** The doc originally read as if anchor mode always injects extras. The reality is *"extras only when semantic didn't already deliver."* A macro query like "what does BankNews1 think about Fed?" with a strong semantic match to BankNews1 rows may result in **zero boost injection** — the anchor guarantee doesn't fire because the semantic layer already did the job. This is a feature, not a bug, but it's a big departure from the mental model the doc originally gave.

**Debugging note.** If you can't find the `[InstitutionBoost]` log lines for a query that named an entity, the short-circuit fired. Grep the logs for `well-represented: {mentions} mentions + {direct} direct — no boost needed`.

## I) [ADDED 2026-07-09] Multi-entity co-boost — the both-sides mechanism

When the resolver hits an entity whose file lists `related_entities`, additional entities get co-boosted in the same query. From `m3xa_rag_8550.py:1920-1930`:

```
[EntityBoost] Multi-entity: primary=blas, additional=[anasalhajji, javierblas_pod],
total_source_ids=12, limit=8
```

The primary entity's `source_ids` are combined with the additional entities' `source_ids` into a single boost pool. The `_institution_boost` function then treats them as one combined set for DIRECT matching.

**Why this exists.** `soul_iran.md` requires "both sides" on Iran queries. A query resolving only to Bremmer would lead the response with Bremmer's Western perspective; a query resolving to a bundle of Bremmer + Blas + Marandi structurally injects the counterpoint at the retrieval layer. **This is the mechanism that makes the both-sides rule work — not the soul prompt alone, but the entity registry's co-injection.**

**How `related_entities` is populated.** Set at entity file authoring time. Example from `entity_javier_blas.md`:
```yaml
origins:
  related_entities: [bloomberg, anasalhajji]
```
Blas is related to Bloomberg (his publication home) and Alhajji (his oil-market pairing). On any query that names Blas, all three get co-boosted.

**Practical impact on macro/geo behavior.**
- Iran/oil queries: Blas + Alhajji fire together. Response reads "Blas notes X (Bloomberg Opinion, today) alongside Alhajji's view on the OPEC angle (chunk 4801)" — structurally, not by prompt cajoling.
- Iran/geopolitics queries: named entities pull in regime voices via `related_entities` bundling. Bremmer + Trofimov + Marandi in a single boost pool.
- Macro queries: rarely uses this. Bloomberg + Goldman aren't `related_entities` because their views on rates are independent.

**The doc originally described entity boost as single-entity.** It isn't. Multi-entity co-boost is a load-bearing mechanism for the macro/geo agent, particularly for the both-sides rule. Without it, Iran queries would need explicit prompt enforcement to include Tehran's perspective; with it, the counterpoint is in the candidate pool by default.

## J) The resolver in 60 seconds

The resolver is `entity_registry.py` on R6G. It runs three layers, in order, on the entity name detected by the Haiku query classifier:

1. **Exact alias** — `"raghavan"` matches `aliases: [raghavan, sudarsan_raghavan, raghavanreports]` from `entity_raghavan.md`.
2. **Substring** — `"what about raghavan today"` contains `raghavan`.
3. **Fuzzy** — `"raghvan"` (typo) matches via `SequenceMatcher` ≥ 0.82.

If all three miss: log to `entity_resolution.jsonl` as `layer = miss`, fall back to the (deprecated) hardcoded `_detect_institution()` path. The miss log is the input to the curator agent: "you have N queries this week that named entities we don't have files for."

## K) How the overlay merges with the formula

Order of operations at query time, updated to reflect the recency cutoff, the short-circuit, and multi-entity co-boost:

```mermaid
flowchart TB
    Q[Query]
    QU[Haiku classifier<br/>macro_pct, geo_pct, source_importance]
    SEM[Semantic search<br/>top 200 by cosine]
    SCORE[v3 formula<br/>final = sem·sem_w + src·src_w + fresh·0.15]
    RES[Entity resolver<br/>detect entity in query]
    MULTI[Related entities<br/>pool source_ids]
    CUTOFF[Apply recency_cutoff_hours<br/>to boost candidate pool]
    SC{Well-represented?<br/>≥3 mentions AND ≥1 direct in top-20}
    DIR[DIRECT fills first<br/>up to max_boost_rows]
    CIT[CITED backfills<br/>remaining slots only]
    MERGE[Merge & dedupe · anchor rows at top]
    OUT[Top 200 → synthesizer]

    Q --> QU
    Q --> SEM
    QU --> SCORE
    SEM --> SCORE
    Q --> RES
    RES --> MULTI --> CUTOFF --> SC
    SC -->|yes| MERGE
    SC -->|no| DIR --> CIT --> MERGE
    SCORE --> MERGE
    MERGE --> OUT

    classDef teal fill:#ccfbf1,stroke:#14b8a6
    class QU,SCORE,RES,MULTI,CUTOFF teal
```

Crucially, the entity overlay runs **parallel** to the semantic pipeline, not before it. The semantic pipeline computes its own top 200 with the v3 formula; the entity overlay may inject extra rows on top. Merge is by `id` (dedupe) and final length is capped at the retrieval limit (200 by default).

For `anchor` mode, the injected rows are placed **at the top** of the merged list, regardless of their `final_score`. The synthesizer reads top-down, so anchor mode ensures the entity's voice leads — **when the boost actually fires** (the short-circuit means it sometimes doesn't).

## L) Concrete example — "What is Bremmer saying about Iran?" [UPDATED 2026-07-09]

Classifier:
- `macro_pct = 0.1`, `geo_pct = 0.9`, `source_importance = 0.6`

Resolver hits `entity_ian_bremmer.md`:
- `boost_mode: boost` (default)
- `boost_multiplier: 1.0`
- `scope_multiplier: {iran: 1.5}`
- `time_window_hours: 24` (starting window; resolver may adaptively expand)
- `max_boost_rows: 8`
- `junk_bypass: true`
- `related_entities: [eurasiagroup, trofimov, marandi]` (illustrative)

Because `source_importance = 0.6` is meaningfully high and the entity's declared `boost_mode` allows `anchor`, the boost is invoked with `limit = max_boost_rows = 8`. (Note: the "upgrade from boost to anchor" is a target described in the entity file, not a discrete state transition — the call site simply passes the higher limit.)

Pipeline:
1. Semantic search returns top 200 macro rows about Iran in last 24h.
2. v3 formula scores them: source_score for Bremmer ((3·0.1 + 5·0.9)/5 = 0.96), Blas (0.96), Trofimov ((2·0.1 + 5·0.9)/5 = 0.92), JPOST (0.92), Reuters ((4·0.1 + 3·0.9)/5 = 0.62).
3. Resolver pools Bremmer + related entities' `source_ids`. Combined DIRECT pool includes `@ianbremmer`, plus (if related) Trofimov's and Marandi's sources.
4. `recency_cutoff_hours = 24` is applied. If Bremmer has no post in 24h, DIRECT falls back to whatever the related entities posted; if none, CITED backfills.
5. Short-circuit check: does the semantic top-20 already contain ≥3 Bremmer mentions + ≥1 Bremmer source? For a query naming Bremmer with strong semantic match, this often triggers — and the boost is **skipped**. Zero extras injected. Response leads with Bremmer via semantic ranking alone.
6. If the short-circuit didn't fire: DIRECT fills first (say 6 rows from @ianbremmer + related), CITED backfills the remaining 2 slots (Reuters and Bloomberg quoting Bremmer). Total 8 extras prepended.
7. Synthesizer reads from the top — Bremmer's voice leads (via semantic or via boost), Blas + Trofimov + JPOST fill the counterpoint.

**The correction to the earlier version**: it said "8 DIRECT + 3 CITED = 11 rows injected." The real numbers are "up to 8 total, DIRECT first, CITED backfills only if DIRECT falls short." And on many queries where semantic already delivered Bremmer, **zero rows are injected** because the short-circuit fires.

## M) When the overlay backstops a bad ranking

The formula can be wrong. Two examples where the entity overlay rescues it — assuming the short-circuit didn't fire and DIRECT could fill:

**Case 1: Source mis-rated.** Suppose someone accidentally sets Bremmer's M to 1 and G to 1 in the dashboard. The formula will rank him terribly. If the semantic layer also fails to surface Bremmer (i.e. the short-circuit doesn't trigger), the entity overlay injects up to 8 DIRECT rows on any query that names him. The user sees Bremmer; the curator notices the low M/G; the curator fixes the ratings.

**Case 2: Semantic miss.** Suppose Bremmer's most recent Iran take is a thread-starter like "🧵 1/" with no real content yet. Semantic similarity to "Iran" might be only 0.4. The formula puts it at row 75. The entity overlay puts it at row 1 because `junk_bypass: true` overrides the low semantic score — provided (a) the row is within `recency_cutoff_hours` and (b) the short-circuit didn't fire because the semantic top-20 lacked Bremmer rows.

**Case 3 (silent failure — added in the correction pass).** Suppose Pape hasn't tweeted in 5 days and a query names him with `recency_cutoff_hours = 48`. DIRECT returns zero rows because everything is outside the cutoff. CITED backfills only if the wires happened to mention Pape in 48h — otherwise it also returns empty. **The overlay silently degrades to nothing**, and the query falls back on pure semantic. The user sees a response with no direct Pape content; the curator doesn't know unless they check logs.

The overlay is a *trust layer* when it fires, but the trust guarantee is conditional on: (a) the short-circuit not firing, (b) recency cutoff not eliminating the pool, (c) DIRECT or CITED actually having candidates. When all three hold, the trust is real. When one doesn't, the guarantee weakens.

## N) When to add a new entity

A new entity is justified when:
- The system surfaces a name the synthesizer struggles to attribute correctly.
- A high-frequency source needs a custom time window (DeItaone, Bremmer).
- A scope needs to be conditional (Vali Nasr on Iran vs. macro).
- A junk_bypass override is needed (DeItaone fragments).
- A `related_entities` bundle is needed to structurally inject a counterpoint (Iran's both-sides rule).

A new entity is **not** needed when:
- The source has clean DB rows and the formula handles it well.
- The author is a one-off — just include them via the publication entity.

The discipline is the same as in the v3 formula: keep the number of hand-tuned overrides small. 88 entities for ~621 sources (as of July 2026) is a reasonable operating point. 200 entities would be over-fit; 20 would be too coarse.

## O) [ADDED 2026-07-09] Recommended follow-ups from the correction pass

Three code-side changes are worth flagging that would tighten the mental model against the reality:

1. **Log the short-circuit consistently.** The current `no boost needed` line is easy to miss during debugging. Emit a structured trace event whenever the short-circuit fires so it's queryable ("how often did short-circuit fire on Bremmer queries this week?").

2. **Log the silent-empty-anchor case.** When both DIRECT and CITED return empty after the recency cutoff, emit a distinctive log line so operators can spot low-frequency entities being silently starved. Consider a soul-rule that hedges the response when this happens ("Bremmer's primary channel was silent in the requested time window").

3. **Consider a `cited_floor` per entity.** Currently CITED only backfills if DIRECT falls short. For anchor entities where the citing coverage is analytically valuable (Blas being quoted by wires *is* the signal on oil-supply days), a floor of e.g. 2 CITED rows even when DIRECT filled would preserve the both-sides picture.

---

Next: [`06_NUMBERS_QUICK_REFERENCE.md`](./06_NUMBERS_QUICK_REFERENCE.md) — every numeric scale in the system on one page.
