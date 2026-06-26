# 03 — Query-time ranking: the v3 formula

> One linear formula, three weights that *slide* with a tiny classifier output, plus two multipliers. That's the whole thing.

## A) The formula in one block

```
sem_w = 0.70 - si · 0.55       # 0.70 → 0.26
src_w = 0.15 + si · 0.55       # 0.15 → 0.59
fre_w = 0.15                   # constant
                                ↑
                                three weights sum to 1.0 by construction

source_score = (M · macro_pct + G · geo_pct) / 5      # for macro lens
             = source_class / 5                       # for brazil lens

base_score   = semantic · sem_w + source_score · src_w + freshness · fre_w
final_score  = base_score · priority_mult · class_mult
```

| Symbol | Where it comes from | Range | Editable where |
|---|---|---|---|
| `si` (source_importance) | Haiku classifier, per query | `[0, 0.8]` | classifier prompt |
| `macro_pct` | Haiku classifier, per query | `[0, 1]` | classifier prompt |
| `geo_pct` | Haiku classifier, per query | `[0, 1]` (sums to 1 with macro_pct) | classifier prompt |
| `semantic` | Voyage cosine, per row | `[0, 1]` | embedding model |
| `M` | dashboard, per source | `1-5` | 8567 dashboard |
| `G` | dashboard, per source | `1-5` | 8567 dashboard |
| `source_class` | dashboard, per source (Brazil) | `1-5` | 8567 dashboard |
| `freshness` | computed per row | `[0.5, 1.0]` linear in time window | `compute_freshness()` |
| `priority_mult` | priority column | `{1.5, 1.0, 0.5}` for high/normal/low | 8567 dashboard |
| `class_mult` | Brazil only, derived from class | `{1.5, 1.25, 1.0, 0.75, 0.5}` | scoring_config.md |

Everything sliding, everything editable, everything traceable to either the dashboard or one Haiku call.

## B) The classifier — three floats that change everything

Per query, `query_understanding_agent.py` runs one Haiku call that includes (among other things) this instruction:

```
Output three additional fields:

1. macro_pct (float 0.0-1.0): How much is this query about macro-financial topics
   (rates, inflation, earnings, FX, bonds, stocks, economic data, central banks, fiscal policy).

2. geo_pct (float 0.0-1.0): How much is this query about geopolitics
   (war, conflict, sanctions, military, diplomacy, nuclear, territorial disputes).
   macro_pct + geo_pct must sum to 1.0.

3. source_importance (float 0.0-0.8): How much does source identity matter for this query.
   0.0 = generic query, content matters most ("what happened overnight?")
   0.3 = entity mentioned as secondary interest ("latest news, any views from BankNews1?")
   0.6 = entity is the primary focus ("what does BankNews1 think about rates?")
   0.8 = exclusive source request ("only BankNews1 research on inflation")
```

Calibration examples baked into the prompt (these are the ground-truth anchors):

| Query | macro_pct | geo_pct | source_importance |
|---|---|---|---|
| "Fed rate outlook" | 0.95 | 0.05 | 0.0 |
| "What does BankNews1 think about inflation?" | 0.95 | 0.05 | 0.6 |
| "Iran war impact on oil" | 0.35 | 0.65 | 0.0 |
| "Latest news, any views from BankNews1?" | 0.80 | 0.20 | 0.3 |
| "What happened overnight?" | 0.70 | 0.30 | 0.0 |
| "Only Provider2 research on China" | 0.80 | 0.20 | 0.8 |
| "What is Bremmer saying about Iran?" | 0.10 | 0.90 | 0.6 |
| "Brazil fiscal outlook" | 0.90 | 0.10 | 0.0 |

Three floats. Costs ~$0.0003 per query. Drives the entire ranking surface.

## C) The four canonical query archetypes

The slide of `sem_w` vs. `src_w` is the heart of v3. Here are the four anchor points laid out:

| Archetype | `si` | `sem_w` | `src_w` | `fre_w` | Behavioral meaning |
|---|---|---|---|---|---|
| Pure content | 0.0 | **0.70** | 0.15 | 0.15 | "What happened overnight?" — return best content from anyone |
| Content with a hint | 0.3 | 0.54 | 0.32 | 0.15 | "Latest news, any views from BankNews1?" — overview first, BankNews1 nudged up |
| Source-anchored | 0.6 | 0.37 | **0.48** | 0.15 | "What does BankNews1 think about rates?" — BankNews1 dominates rank |
| Exclusive source | 0.8 | 0.26 | **0.59** | 0.15 | "Only BankNews1 research on inflation" — almost only BankNews1 |

Visually:

```mermaid
xychart-beta
    title "How sem_w and src_w slide with source_importance"
    x-axis "source_importance (si)" [0.0, 0.2, 0.4, 0.6, 0.8]
    y-axis "weight" 0 --> 0.8
    line [0.70, 0.59, 0.48, 0.37, 0.26]
    line [0.15, 0.26, 0.37, 0.48, 0.59]
```

(Top line = `sem_w`, bottom = `src_w`. They cross at `si ≈ 0.5`.)

The reason `si` caps at 0.8 (not 1.0): even on "only BankNews1 research", you don't want the **semantic** term to fully disappear. Cutting it would let an off-topic BankNews1 email rank above an on-topic BankNews1 email. The 0.26 floor keeps semantic anchoring meaningful.

## D) The source_score — where macro vs. geo enters

For the macro lens:
```python
source_score = (M · macro_pct + G · geo_pct) / 5.0
```

This is the single most elegant line in the system. The same `M` and `G` per source, with a query-dependent blend, produce a **per-query, per-source** quality number in `[0.2, 1.0]`.

Worked examples (assume a source with `M = 5`, `G = 3`):

| Query | macro_pct | geo_pct | source_score |
|---|---|---|---|
| "Fed rate outlook" | 0.95 | 0.05 | (5·0.95 + 3·0.05)/5 = 0.98 |
| "Iran war impact on oil" | 0.35 | 0.65 | (5·0.35 + 3·0.65)/5 = 0.74 |
| "What is Bremmer saying about Iran?" | 0.10 | 0.90 | (5·0.10 + 3·0.90)/5 = 0.64 |

For a geo-specialist source like Javier Blas (`M = 4`, `G = 5`):

| Query | macro_pct | geo_pct | source_score |
|---|---|---|---|
| "Fed rate outlook" | 0.95 | 0.05 | (4·0.95 + 5·0.05)/5 = 0.81 |
| "Iran war impact on oil" | 0.35 | 0.65 | (4·0.35 + 5·0.65)/5 = 0.93 |
| "Hormuz throughput" | 0.20 | 0.80 | (4·0.20 + 5·0.80)/5 = 0.96 |

Blas outranks the generic source the moment the query becomes geo-heavy. **No Iran filter, no Iran domain — just M and G blended by macro/geo intent.**

For the Brazil lens:
```python
source_score = source_class / 5.0
```
One number. No blending. The Brazil corpus is small enough and homogeneous enough (Portuguese-language Brazilian politics + economics) that the macro/geo split doesn't pay for itself there.

## E) Freshness — gentle, not aggressive

```python
def compute_freshness(doc_time, window_start, window_end):
    if doc_time is None or window_start is None or window_end is None:
        return 0.7  # safe middle
    window_span = (window_end - window_start).total_seconds()
    if window_span <= 0:
        return 0.85
    doc_age = max(0, min((window_end - doc_time).total_seconds(), window_span))
    return 0.5 + 0.5 * (1.0 - doc_age / window_span)
```

Newest = `1.0`, oldest = `0.5`. Linear, not exponential. And the weight on freshness is **always 15%**, regardless of `si`.

Why so gentle?
- An aggressive freshness decay would push out yesterday's BankNews1 note in favor of today's wire blip. That's the opposite of what a research-grade agent should do.
- The query-time **window** (e.g. last 24h, last 7d) is the primary recency control. Items outside the window simply aren't in the candidate set. Within the window, freshness is a tiebreaker.

There's a separate `time_decay` knob in `scoring_config.md` (half-life 48h) that is **currently disabled** (`enabled: false`). It's there as a future option but the linear `compute_freshness` is the live function.

## F) The two multipliers

After the base score is computed, two multipliers can amplify or demote:

```python
final_score = base_score · priority_mult · class_mult
```

- `priority_mult`: `1.5` (high), `1.0` (normal), `0.5` (low). Edit by changing the `priority` column in the dashboard. This is the curator's veto/promote knob: "I've decided this source is high-priority regardless of what the formula thinks."
- `class_mult` (Brazil only): derived from `source_class` via the table `5→1.5, 4→1.25, 3→1.0, 2→0.75, 1→0.5`.

A high-priority source on a relevant query effectively gets **1.5× the formula result**. A low-priority source gets `0.5×`. These multipliers stack with the formula but cannot rescue a source whose content has near-zero semantic similarity — the multiplication of something tiny is still tiny.

## G) End-to-end worked example

Query: **"Iran war impact on oil"**

Classifier outputs:
- `macro_pct = 0.35`
- `geo_pct = 0.65`
- `source_importance = 0.0` (no specific source mentioned)

Computed weights:
- `sem_w = 0.70 - 0.0·0.55 = 0.70`
- `src_w = 0.15 + 0.0·0.55 = 0.15`
- `fre_w = 0.15`

Now consider three candidate rows:

| Row | Source | M | G | priority | semantic | freshness | source_score | base_score | final |
|---|---|---|---|---|---|---|---|---|---|
| A | Javier Blas tweet | 4 | 5 | high | 0.78 | 0.92 | (4·0.35 + 5·0.65)/5 = 0.85 | 0.78·0.70 + 0.85·0.15 + 0.92·0.15 = **0.81** | 0.81 · **1.5** = **1.21** |
| B | Generic Reuters wire | 4 | 3 | normal | 0.81 | 0.95 | (4·0.35 + 3·0.65)/5 = 0.67 | 0.81·0.70 + 0.67·0.15 + 0.95·0.15 = **0.81** | 0.81 · 1.0 = **0.81** |
| C | DeItaone breaking-news | 5 | 3 | high | 0.65 | 0.99 | (5·0.35 + 3·0.65)/5 = 0.74 | 0.65·0.70 + 0.74·0.15 + 0.99·0.15 = **0.71** | 0.71 · 1.5 = **1.07** |

Final rank: A > C > B.

Without the M/G blend, B (Reuters wire) would have edged out A on raw semantic. Without the priority multiplier, A and B tie at 0.81. The system is doing what it should: a known oil-and-geopolitics specialist outranks a generic wire on a geo-heavy query, even when the wire has slightly better semantic match.

Now change the query to **"Fed rate outlook"**:

Classifier outputs:
- `macro_pct = 0.95`
- `geo_pct = 0.05`
- `source_importance = 0.0`

| Row | M | G | priority | semantic | source_score | base | final |
|---|---|---|---|---|---|---|---|
| A (Blas) | 4 | 5 | high | 0.30 | 0.81 | 0.30·0.70 + 0.81·0.15 + 0.92·0.15 = **0.47** | 0.71 |
| B (Reuters) | 4 | 3 | normal | 0.81 | 0.79 | 0.81·0.70 + 0.79·0.15 + 0.95·0.15 = **0.83** | 0.83 |
| D (BankNews1 email) | 5 | 2 | high | 0.85 | 0.97 | 0.85·0.70 + 0.97·0.15 + 0.85·0.15 = **0.87** | **1.31** |

Now BankNews1 dominates, Reuters second, Blas drops to the bottom — exactly because the query is macro-heavy and Blas's `M = 4` doesn't compensate for the off-topic semantic score.

**Same corpus, same formula, completely different ranking** — and you can see exactly why.

## H) Fallback path (when Voyage is missing)

If `has_vector = 0` (embedding failed at ingestion), the row is invisible to vector search. But the **Brazil-relevance fallback** path can still rank text-only rows using:

```
fallback_score = semantic_keyword · 0.75 + time_decay · 10 · 0.15 + ai_score · 0.10
```

Here `semantic_keyword` is a cheap keyword-overlap score, and `ai_score` is the ingestion-time Haiku grade we computed in stage 2. This is where the per-tweet 1-10 ingestion grade earns ~10% of its keep at rank time, even when the row never made it through embedding.

## I) What changes if you swap the embedding model

The formula assumes `semantic ∈ [0, 1]` (it does — Voyage cosine is bounded). If you swap to a model with a different scale (e.g. dot product unbounded above), you need to **renormalize first** or the `sem_w · semantic` term blows up. The line:

```python
df['semantic_norm'] = df['semantic_score'].clip(0, 1)
```

…is the safety net for that. Don't remove it.

## J) Why not learn the weights?

The weights `(0.70, 0.55, 0.15)` are hand-set. They are not learned. Why?
- **No labeled training set yet.** The `#issue` / soul-amendment loop is building one — every approved correction is a labeled bad outcome. But the dataset is small.
- **Interpretability.** A curator can read the formula, edit a source's `M` from 4 to 5, and immediately reason about what changes. A neural reranker breaks that loop.
- **Stability under distribution shift.** New entity, new feed, new topic? The formula generalizes by changing M / G / priority, not by retraining.

The roadmap (per the soul amendment loop) is to use the labeled feedback to **tune** these weights on rejected/approved rankings rather than replace the formula. The formula is a feature, not a bug.

---

Next: [`04_MACRO_VS_GEO.md`](./04_MACRO_VS_GEO.md) — how a single corpus serves both lenses, with concrete `M`/`G` ratings from the dashboard.
