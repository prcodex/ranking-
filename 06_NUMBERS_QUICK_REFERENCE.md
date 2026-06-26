# 06 — Numbers quick reference: every scale in the system

> One-page glossary. Every numeric column or output, what scale it uses, where it lives, and who edits it.

## Scales the system uses

| Variable | Scale | Where it lives | Set by | Editable how |
|---|---|---|---|---|
| `ai_score` (per tweet) | `1.0 - 10.0` (float) | `unified_feed` LanceDB row | `xscraper_gateway.py` Haiku call | Edit prompt in `xscraper_gateway.py` |
| `macro_score` (per RSS headline) | `0 - 10` (int) | `news_feed.db` row | `macro_ranker.py` Haiku call | Edit prompt in `macro_ranker.py` |
| `is_junk` | bool | `unified_feed` LanceDB row | xscraper regex + score≤3 rule | regex in xscraper, threshold in scoring |
| `classification` | `macro` / `brazil` | `source_classifications.db` | Curator via 8567 dashboard | 8567 dashboard |
| `domain` | `macro` / `brazil` | `unified_feed` LanceDB row | Inherited from `source_classifications.db` at ingest | Source DB |
| `priority` | `high` / `normal` / `low` | `source_classifications.db` | Curator | 8567 dashboard |
| `priority_mult` | `1.5` / `1.0` / `0.5` | derived | from `priority` | `scoring_config.md` |
| `M` (macro relevance per source) | `1 - 5` (int) | `source_classifications.db` | Curator | 8567 dashboard |
| `G` (geo relevance per source) | `1 - 5` (int) | `source_classifications.db` | Curator | 8567 dashboard |
| `source_class` (Brazil quality) | `1 - 5` (int) | `source_classifications.db` | Curator | 8567 dashboard |
| `class_mult` (Brazil scope) | `{1.5, 1.25, 1.0, 0.75, 0.5}` | derived from `source_class` | formula | `scoring_config.md` |
| `entity_name` | free text | `source_classifications.db` | Curator | 8567 dashboard |
| `has_vector` | `0.0` / `1.0` | `unified_feed` LanceDB row | Voyage embed step | Should always be 1.0 if vector present (wiki rule) |
| `semantic_score` | `0.0 - 1.0` (cosine) | computed per row | Voyage embed + cosine | model swap |
| `freshness` | `0.5 - 1.0` (linear) | computed per row | `compute_freshness()` | `scoring_config.md` |
| `macro_pct` | `0.0 - 1.0` | per-query Haiku output | `query_understanding_agent.py` | classifier prompt |
| `geo_pct` | `0.0 - 1.0` (sums to 1 with macro_pct) | per-query Haiku output | `query_understanding_agent.py` | classifier prompt |
| `source_importance` (`si`) | `0.0 - 0.8` | per-query Haiku output | `query_understanding_agent.py` | classifier prompt |
| `sem_w` | `0.26 - 0.70` | derived from `si` | formula | `scoring_config.md` |
| `src_w` | `0.15 - 0.59` | derived from `si` | formula | `scoring_config.md` |
| `fre_w` | `0.15` (constant) | constant | formula | `scoring_config.md` |
| `boost_mode` | `incidental` / `boost` / `anchor` | per entity | `entity_<slug>.md` | entity file |
| `boost_multiplier` | float, default `1.0` | per entity | `entity_<slug>.md` | entity file |
| `scope_multiplier` | dict `{scope: float}` | per entity | `entity_<slug>.md` | entity file |
| `time_window_hours` | int, default `24` | per entity | `entity_<slug>.md` | entity file (adaptive expansion to 168, 720) |
| `importance_threshold` | float, default `0.5` | per entity | `entity_<slug>.md` | entity file |
| `max_boost_rows` | int, default `5` (anchor `10`) | per entity | `entity_<slug>.md` | entity file |
| `junk_bypass` | bool, default `false` | per entity | `entity_<slug>.md` | entity file |
| `rag_context_limit` | int, default `200` | system | constant | `scoring_config.md` |
| `feed_cache_max_rows` | int, default `300000` | system | constant | `scoring_config.md` |
| `feed_cache_ttl` | int (seconds), default `900` | system | constant | `scoring_config.md` |
| `default_time_window` | int (hours), default `336` (14 days) | system | constant | `scoring_config.md` |
| Iran `escalation_level` | `1 - 10` | iran_conflict_tracker output | tracker agent | tracker prompt |

## The "ranking dashboard" (8567) at a glance

The single sheet a curator edits in production:

```
source_id      classification  domain   priority  class  macro  geo  entity_name
─────────────────────────────────────────────────────────────────────────────────
bn1_research    macro           macro    high      3      5      2    banknews1
brentdonnelly  macro           macro    high      3      5      2    donnelly
ianbremmer     macro           macro    high      3      3      5    bremmer
javierblas     macro           macro    high      3      4      5    blas
gateway_jpost  macro           macro    high      3      3      5    jpost
deltaone       macro           macro    high      3      5      3    deltaone
itau_brazil    brazil          brazil   high      5      —      —    itau
folha          brazil          brazil   normal    4      —      —    —
metropoles     brazil          brazil   normal    3      —      —    —
```

(— denotes "not used for that scope".)

A curator's daily workflow on this dashboard:
1. Notice from a Telegram footer that a source ranked unexpectedly.
2. Sort the dashboard by that source.
3. Adjust `M` or `G` by 1 (rarely more), or flip `priority`.
4. Wait 1h for cache refresh (or restart RAG).
5. Re-run the test query.

The whole tuning loop is well under 5 minutes per adjustment.

## Where each layer's scale shows up in the output

A typical Telegram response footer (when debugging is on):

```
[domain: macro | searched: 169,432/307,118 | si: 0.6 | M·macro_pct + G·geo_pct = 4.6/5 | freshness: 0.91]
[v3 weights: sem=0.37, src=0.48, fre=0.15]
[entity: banknews1 | mode: anchor | direct: 6 | cited: 3]
[top 5 sources: bn1_research, bn1_markets, codex_bn1_top_of_mind, reuters, bloomberg]
```

The footer **shows every number** the system used for that query. This is the system being transparent about its own ranking — and the input to the `#issue` correction loop when something looks wrong.

## What the user sees vs. what the system uses

| User-visible | Internal |
|---|---|
| "BankNews1 says X (today)" | `entity_name = banknews1`, `direct_row`, `final_score = 1.31` |
| "Bremmer notes Y (4h ago)" | `entity_anchor_top`, `boost_multiplier · scope_multiplier = 1.5` |
| "Reuters confirms Z" | `M=4, G=3`, `priority=normal`, `final_score = 0.83` |

The system surfaces editorial labels (entity name, recency); the curator works with the numbers underneath.

## Cheat sheet — "where do I edit X?"

| I want to change… | Edit |
|---|---|
| Whether a Twitter handle is tracked at all | Sources Manager 8551 (add/remove from the 8551 dashboard) |
| Whether a source is macro or brazil | `classification` column, 8567 dashboard |
| Whether a source pre-filters into macro or brazil corpus | `domain` column, 8567 dashboard (usually same as classification) |
| How "high priority" a source is | `priority` column, 8567 dashboard |
| How macro a source is | `M` column, 8567 dashboard |
| How geo a source is | `G` column, 8567 dashboard |
| Whether a Brazil source is high-class | `class` column, 8567 dashboard |
| The semantic vs. source vs. freshness blend | `sem_w` / `src_w` / `fre_w` formula coefficients, `scoring_config.md` |
| The slope of `si` impact | `0.55` constant in `sem_w = 0.70 - si·0.55`, `scoring_config.md` |
| Whether time decay is on | `time_decay.enabled` in `scoring_config.md` |
| How the classifier reads the query | classifier prompt in `query_understanding_agent.py` |
| Per-tweet junk threshold | `score <= 3` check in `xscraper_gateway.py` |
| Per-tweet AI score prompt | `quick_enrich_batch` Haiku prompt in `xscraper_gateway.py` |
| Per-headline ranker prompt | `RANKING_PROMPT` in `macro_ranker.py` |
| Whether an entity gets injection | `boost_mode` in the entity's `.md` file |
| How many rows the entity injects | `max_boost_rows` in the entity's `.md` file |
| The entity's per-scope weight | `scope_multiplier` in the entity's `.md` file |
| Whether the entity skips junk filter | `junk_bypass` in the entity's `.md` file |
| Default retrieval window | `default_time_window` in `scoring_config.md` |
| How many rows are returned per query | `rag_context_limit` in `scoring_config.md` |
| Whether soul layers are loaded | classifier output (`scope=iran` etc.) + bot identity |

## One-glance summary of how the scores compose

For a single macro/geo row at query time:

```
                              [ from source DB ]
                              ↓
    semantic ∈ [0,1]  ──┐    M ∈ [1,5]    G ∈ [1,5]
                       │     │             │
       sem_w·──────────│     │             │
                       │     │·macro_pct   │·geo_pct
                       │     ↓             ↓
                       │    source_score = (M·m_pct + G·g_pct) / 5  ∈ [0.2, 1.0]
                       │     │
                       │     src_w·
                       │     │
                       │  freshness ∈ [0.5, 1.0]
                       │     │
                       │     fre_w·  (=0.15)
                       │     │
                       ↓     ↓
                    base_score
                       │
                       ·priority_mult (1.5/1.0/0.5)
                       │
                       ·class_mult (Brazil only)
                       ↓
                  final_score
                       │
                       merge with entity overlay
                       ↓
              candidate row in top 200
```

Read top to bottom, it's: semantic + (source quality blended by intent) + freshness, scaled by curator priority, then arbitrated by entity overlay if the user named a specific source.

That's everything.
