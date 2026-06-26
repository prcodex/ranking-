# 05 — Entity boosts: the per-entity overlay

> When the user names a specific person, institution, or publication, the formula isn't enough. The entity overlay injects rows from that entity's own feed, ranked separately from the semantic pool.

The system has **63 entity files** in the House MCP (one per entity, named `entity_<slug>.md`). Each one is a small YAML-frontmatter contract plus prose notes. The resolver detects an entity name in the query and uses the file to shape retrieval.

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
| `boost` | Inject ~5 rows from the entity's `source_ids`. Append-then-rerank with rest. | The default. ~80% of entities use this. |
| `anchor` | Inject up to `max_boost_rows` rows (typically 10). 60% from entity's own feed, 40% citing the entity. Boosted to the **top** of results. | Authoritative entity on the topic. BankNews1 on Fed, Provider2 on China, Blas on oil. |

The decision rule (from `scoring_config.md`): a `boost` entity *upgrades to `anchor`* when the Haiku classifier's `source_importance` exceeds the entity's `importance_threshold`. So "BankNews1 on rates?" (si=0.6) flips BankNews1 to anchor mode; "Macro news, any BankNews1 take?" (si=0.3) leaves it in boost mode.

## C) DIRECT vs. CITED rows

The boost has two flavors of injection, distinguished by *who* said the thing:

- **DIRECT**: rows whose `username` is in the entity's `source_ids`. ("A tweet FROM Blas about Hormuz.")
- **CITED**: rows whose `content_text` mentions the entity by canonical name. ("A Reuters wire that QUOTES Blas saying Hormuz throughput is down.")

Direct rows rank above cited. The 60/40 ratio is the default split for `anchor` mode. This is a curated balance: direct gives the entity's own voice; cited gives external validation and price action that doesn't quote the entity directly.

For a query like "What does BankNews1 think about Fed?":
- Direct: BankNews1's own emails, top-of-mind notes, tweets from bn1_research/bn1_markets.
- Cited: Reuters covering "BankNews1 raised its Fed forecast", Bloomberg quoting BankNews1 chief economist, etc.

Both end up in the response. The synthesizer (Sonnet) is told to attribute claims to *the entity* when the source row is from the entity's own feed, and to attribute to *the citing publication* when the row only mentions the entity.

## D) `boost_multiplier` and `scope_multiplier`

Two knobs to tune global vs. per-scope behavior.

`boost_multiplier` is a global weight applied on top of any boost mode. `1.0` = neutral. `>1.0` = promote across all scopes. `<1.0` = demote globally.

`scope_multiplier` is a per-scope override:
```yaml
scope_multiplier: {iran: 1.5, macro: 1.0}
```
On an Iran query, multiply this entity's boost contribution by 1.5×. On a macro query, leave it at 1.0×.

This is where you encode "this person matters more on Iran than on rates" without splitting them into two entities. Vali Nasr has `scope_multiplier: {iran: 1.5, macro: 0.8}` — strongly boosted on Iran queries, gently demoted on pure macro.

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

## G) The resolver in 60 seconds

The resolver is `entity_registry.py` on R6G. It runs three layers, in order, on the entity name detected by the Haiku query classifier:

1. **Exact alias** — `"raghavan"` matches `aliases: [raghavan, sudarsan_raghavan, raghavanreports]` from `entity_raghavan.md`.
2. **Substring** — `"what about raghavan today"` contains `raghavan`.
3. **Fuzzy** — `"raghvan"` (typo) matches via `SequenceMatcher` ≥ 0.82.

If all three miss: log to `entity_resolution.jsonl` as `layer = miss`, fall back to the (deprecated) hardcoded `_detect_institution()` path. The miss log is the input to the curator agent: "you have N queries this week that named entities we don't have files for."

## H) How the overlay merges with the formula

Order of operations at query time:

```mermaid
flowchart TB
    Q[Query]
    QU[Haiku classifier<br/>macro_pct, geo_pct, source_importance]
    SEM[Semantic search<br/>top 200 by cosine]
    SCORE[v3 formula<br/>final = sem·sem_w + src·src_w + fresh·0.15]
    RES[Entity resolver<br/>detect entity in query]
    INJ{Entity hit?}
    DIR[Inject DIRECT rows<br/>5-10 from entity feed]
    CIT[Inject CITED rows<br/>3-5 mentioning entity]
    MERGE[Merge & dedupe]
    OUT[Top 200 → synthesizer]

    Q --> QU
    Q --> SEM
    QU --> SCORE
    SEM --> SCORE
    Q --> RES
    RES --> INJ
    INJ -->|yes| DIR
    INJ -->|yes| CIT
    INJ -->|no| MERGE
    SCORE --> MERGE
    DIR --> MERGE
    CIT --> MERGE
    MERGE --> OUT

    classDef teal fill:#ccfbf1,stroke:#14b8a6
    class QU,SCORE,RES teal
```

Crucially, the entity overlay runs **parallel** to the semantic pipeline, not before it. The semantic pipeline computes its own top 200 with the v3 formula; the entity overlay injects extra rows that may not have made the cut. Merge is by `id` (dedupe) and final length is capped at the retrieval limit (200 by default).

For `anchor` mode, the entity rows are placed **at the top** of the merged list, regardless of their `final_score`. The synthesizer reads top-down, so anchor mode ensures the entity's voice leads.

## I) Concrete example — "What is Bremmer saying about Iran?"

Classifier:
- `macro_pct = 0.1`, `geo_pct = 0.9`, `source_importance = 0.6`

Resolver hits `entity_ian_bremmer.md`:
- `boost_mode: boost` (default)
- `boost_multiplier: 1.0`
- `scope_multiplier: {iran: 1.5}`
- `time_window_hours: 24` → if <3 rows in 24h, expand to 168
- `max_boost_rows: 8`
- `junk_bypass: true`

`source_importance = 0.6` > `importance_threshold = 0.5` → **upgrade to anchor**.

Pipeline:
1. Semantic search returns top 200 macro rows about Iran in last 24h.
2. v3 formula scores them: source_score for Bremmer ((3·0.1 + 5·0.9)/5 = 0.96), Blas (0.96), Trofimov ((2·0.1 + 5·0.9)/5 = 0.92), JPOST (0.92), Reuters ((4·0.1 + 3·0.9)/5 = 0.62).
3. Entity overlay loads 8 DIRECT rows from `@ianbremmer` last 24h, plus up to 3 CITED rows (e.g. Reuters quoting Bremmer).
4. Anchor mode: Bremmer's 8 DIRECT rows go to the TOP of the merged list.
5. Below them: the formula-ranked rest (Blas, Trofimov, JPOST, then citing rows).
6. Synthesizer reads from the top — Bremmer's voice leads, others fill out the picture.

The user gets back: "Bremmer says X (Twitter, 4h ago). This aligns with Blas (Bloomberg Opinion, today) who notes the oil-market response. Trofimov (WSJ, 6h ago) adds on-the-ground reporting."

## J) When the overlay backstops a bad ranking

The formula can be wrong. Two examples where the entity overlay rescues it:

**Case 1: Source mis-rated.** Suppose someone accidentally sets Bremmer's M to 1 and G to 1 in the dashboard. The formula will rank him terribly. But the entity overlay still injects 8 DIRECT rows on any query that names him. The user sees Bremmer; the curator notices the formula-ranked rows are missing Bremmer; the curator fixes the M/G.

**Case 2: Semantic miss.** Suppose Bremmer's most recent Iran take is a thread-starter like "🧵 1/" with no real content yet. Semantic similarity to "Iran" might be only 0.4. The formula puts it at row 75. The entity overlay puts it at row 1 because `junk_bypass: true` overrides the low semantic score.

The overlay is a *trust layer*. It says: "if the user named this entity, the user wants this entity's recent rows, period."

## K) When to add a new entity

A new entity is justified when:
- The system surfaces a name the synthesizer struggles to attribute correctly.
- A high-frequency source needs a custom time window (DeItaone, Bremmer).
- A scope needs to be conditional (Vali Nasr on Iran vs. macro).
- A junk_bypass override is needed (DeItaone fragments).

A new entity is **not** needed when:
- The source has clean DB rows and the formula handles it well.
- The author is a one-off — just include them via the publication entity.

The discipline is the same as in the v3 formula: keep the number of hand-tuned overrides small. 63 entities for ~621 sources is the right order of magnitude. 200 entities would be over-fit; 20 would be too coarse.

---

Next: [`06_NUMBERS_QUICK_REFERENCE.md`](./06_NUMBERS_QUICK_REFERENCE.md) — every numeric scale in the system on one page.
