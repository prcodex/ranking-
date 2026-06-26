# M3xA Ranking & Filtering — A Deep, Didactic Analysis

> How a production macro/geopolitics intelligence agent decides which tweet, which RSS headline, and which research note deserves a slot in its top-200 retrieval, on a query-by-query basis.

This repo is a teaching document. Every layer of the pipeline scores items on a small, explicit **numeric scale** — most of them 1-to-10, a few 1-to-5 — and every layer has a different *kind* of judgement attached. The point of writing it down is so the choices are inspectable, not magical.

It covers both **inputs**:
- **Twitter** (~185 accounts via the Sources Manager dashboard)
- **News / RSS** (gold-daemon-extracted wire articles + email research + web scrapers)

…and both **lenses**:
- **macro** (rates, central banks, FX, equities, commodities, fiscal)
- **geo** (Iran, Israel, Hormuz, China, Russia, conflict zones)

> Throughout: source/feed names are kept (DeItaone, BankNews1, Bremmer, JPOST, etc.) so you can map words back to your own corpus. API keys are referenced by env-var name only — no secrets in this repo.

---

## Read in this order

1. **[`01_OVERVIEW.md`](./01_OVERVIEW.md)** — the five filter stages on one page. One mermaid diagram showing where in the pipeline each scoring scale lives.

2. **[`02_INGESTION_FILTERING.md`](./02_INGESTION_FILTERING.md)** — what happens *before* a row reaches the vector store.
   - Tweet path: account allowlist → regex junk filter → VIP bypass → Haiku **1-10** AI score → Voyage embedding.
   - News path: RSS poll → URL queue → gold daemon extraction → `macro_ranker.py` headline Haiku **0-10** score → Voyage embedding.

3. **[`03_QUERY_TIME_RANKING.md`](./03_QUERY_TIME_RANKING.md)** — what happens at `/api/rag` time.
   The v3 formula:
   ```
   final_score = semantic·sem_w + source·src_w + freshness·0.15
   ```
   where `sem_w` and `src_w` slide with the Haiku classifier's `source_importance` (0.0 → 0.8). All the numbers explained, including the four worked examples ("What happened overnight?" → "Only BankNews1 on inflation").

4. **[`04_MACRO_VS_GEO.md`](./04_MACRO_VS_GEO.md)** — how the **same** macro pool serves both lenses.
   The per-source **M score (1-5)** and **G score (1-5)** in the 8567 dashboard are blended at query time by the classifier's `macro_pct` / `geo_pct`. There is no separate "geo" domain in the vector DB — geo is a *projection* of the macro pool, not a partition.

5. **[`05_ENTITY_BOOSTS.md`](./05_ENTITY_BOOSTS.md)** — the per-entity overlay.
   63 `entity_*.md` files in the House MCP carry `boost_mode`, `boost_multiplier`, `scope_multiplier`, `time_window_hours`, `junk_bypass`. The resolver detects entity mentions in the query and injects DIRECT + CITED rows on top of the semantic ranking.

6. **[`06_NUMBERS_QUICK_REFERENCE.md`](./06_NUMBERS_QUICK_REFERENCE.md)** — single-page glossary of every numeric scale in the system: what is 1-to-5 vs 1-to-10 vs 0-to-1, where it lives, and who edits it.

The live reference code (Gateway scrapers — `xscraper_gateway.py` and `macro_ranker.py`) is in [`reference_code/`](./reference_code/) for inspection. Keys load from a vault file path; no secrets are baked in.

---

## The one-paragraph summary

When a tweet or headline arrives, M3xA stamps it with a **Haiku-judged 1-10 macro relevance score** and discards or quarantines anything that looks like spam. When a query arrives, M3xA asks a separate Haiku call to decide *what kind of query this is* — outputting `macro_pct`, `geo_pct`, and `source_importance` — and then runs a vector search whose final ranking is a **linear blend** of three normalized components (semantic, source quality, freshness) where the blend coefficients **shift** based on the classifier's `source_importance`. Source quality itself blends a per-source M score and G score by the same macro_pct/geo_pct. On top of all that, named entities mentioned in the query trigger a small **row injection** from that entity's own feed. Every scale is small, every weight is editable, and nothing is hardcoded.

## Why this shape

The architecture was chosen for three reasons:

1. **Pre-filter > post-rank.** A junky tweet eats compute at every later stage; a Haiku 1-10 score at ingestion lets the system bypass low-signal items cheaply, before vectorization.
2. **Query-conditional weights > static weights.** "Iran war impact on oil" and "What does BankNews1 think about rates?" need different priors over the same corpus. A small classifier output (3 floats) lets one formula serve both.
3. **Per-source M/G > per-source category.** A source is rarely *only* macro or *only* geo. Bremmer is both. The dashboard lets a curator say "Bremmer macro=3, geo=5" and the formula handles the rest.

Read on for the layers.
