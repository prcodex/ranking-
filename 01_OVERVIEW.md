# 01 — Overview: five filter stages, two inputs, two lenses

> One diagram. One paragraph per stage. Each stage's scoring scale is named.

```mermaid
flowchart LR
    subgraph IN ["Inputs"]
        T[Twitter accounts<br/>~185 via 8551 Sources Manager]
        R[RSS / wire feeds<br/>BBG · WSJ · FT · MW · RTRS · JPOST · BARN]
        E[Email research<br/>GS · Donnelly · Provider1 · Itau · Substack ×16 · ANZ]
        W[Web scrapers<br/>Reuters · ZH · MNI · FA · Atlantic · TWZ · BCA · NYT Iran · Blas]
        D[PDFs<br/>BankNews1 · BankNews2 · Provider2 · JPM · MS · Pantheon · Citi · HSBC · Barclays]
    end

    subgraph S1 ["Stage 1 — Source allowlist (binary)"]
        SC[source_classifications.db<br/>~621 sources<br/>classification: macro/brazil<br/>domain: macro/brazil<br/>priority: high/normal/low<br/>M: 1-5  ·  G: 1-5  ·  class: 1-5<br/>entity_name: free text]
    end

    subgraph S2 ["Stage 2 — Per-item ingestion score (1-10)"]
        X[xscraper_gateway.py<br/>tweet AI score 1-10<br/>+ junk regex<br/>+ VIP bypass]
        MR[macro_ranker.py<br/>headline AI score 0-10<br/>per RSS article]
    end

    subgraph S3 ["Stage 3 — Vectorization (0-1)"]
        V[Voyage-3-large<br/>2048d embeddings<br/>has_vector ∈ {0, 1}]
    end

    subgraph S4 ["Stage 4 — Domain pre-filter (binary)"]
        DF[where domain = 'macro' / 'brazil'<br/>pre-filter before semantic search]
    end

    subgraph S5 ["Stage 5 — Query-time ranking (continuous)"]
        Q[query_understanding_agent.py<br/>Haiku outputs:<br/>macro_pct ∈ [0,1]<br/>geo_pct ∈ [0,1]<br/>source_importance ∈ [0, 0.8]]
        F["v3 formula<br/>final = sem·sem_w + src·src_w + fresh·0.15<br/>sem_w = 0.70 - si·0.55<br/>src_w = 0.15 + si·0.55<br/>src = (M·macro_pct + G·geo_pct) / 5"]
        EB[Entity boost overlay<br/>63 entity_*.md files<br/>DIRECT + CITED row injection<br/>boost_mode · scope_multiplier]
    end

    T --> X
    R --> MR
    E --> MR
    W --> MR
    D --> V
    X --> SC
    MR --> SC
    SC --> V
    V --> DF
    DF --> Q
    Q --> F
    F --> EB

    classDef teal fill:#ccfbf1,stroke:#14b8a6,stroke-width:1.5px;
    classDef purple fill:#ede9fe,stroke:#8b5cf6;
    classDef gray fill:#f3f4f6,stroke:#9ca3af;
    class X,MR,F,Q teal;
    class SC,EB purple;
    class V,DF gray;
```

## The five stages, one paragraph each

### Stage 1 — Source allowlist

Every source the system *will ever consider* is registered in **`source_classifications.db`** (~621 rows) and edited via the 8567 weights dashboard. The columns that matter for ranking:
- `classification` — macro or brazil (the lens)
- `domain` — macro or brazil (the vector-DB column, used for pre-filter)
- `priority` — high / normal / low (becomes a 1.5× / 1.0× / 0.5× multiplier at rank time)
- `class` — 1-5 (Brazil scope only)
- `macro` (a.k.a. `M`) — 1-5, how relevant this source is for macro queries
- `geo` (a.k.a. `G`) — 1-5, how relevant this source is for geo queries
- `entity_name` — free-text grouping, used by the entity resolver

Everything downstream operates *only* on accounts present in this table. An account not on the list never reaches the bot.

### Stage 2 — Per-item ingestion score (the first 1-to-10)

This is where ranking actually *begins*, because it filters out junk before it costs anything.

**Tweets** flow through `xscraper_gateway.py` on the Gateway server. Each tweet hits four gates:
1. **Junk regex** — patterns like `giveaway|airdrop|click link|promo|follow.+retweet` immediately set `ai_score = 1.0`, `is_junk = true`, `status = auto_junked`. Cheap, no LLM call.
2. **VIP bypass** — if the account has `is_vip` (mirrors `priority = high`), set `ai_score = 7.0` and skip the LLM call. Saves cost and avoids the model second-guessing a curated allowlist.
3. **Haiku 1-10 scoring** — for the rest, a short Haiku call grades the tweet on a `1-10` macro/markets relevance scale: 9-10 central banks, 7-8 market-moving data, 5-6 commentary, 3-4 low relevance, 1-2 spam. Output is JSON `{"score": 7, "feed": "macro"}`.
4. **Hard floor** — `score ≤ 3` flips `is_junk = true`. Junk rows are still stored but down-weighted everywhere downstream.

**RSS / wire articles** flow through `macro_ranker.py` on the Gateway server. The system polls headlines, queues them in `news_feed.db` with `macro_score = NULL`, and a Haiku call grades each headline `0-10` — 10 = Fed/FOMC, 9-10 = Trump econ/tariffs/Bessent, 8-9 = US data / other central banks, 7-8 = market moves / famous macro voices / commodities, 5-6 = bond markets, 2-3 = M&A, 0-1 = entertainment/sports/weather. The score is written back to `news_feed.macro_score`. The gold daemon workers extract full text *only* for articles above a threshold; lower-scored articles never get scraped, saving ZenRows credits.

### Stage 3 — Vectorization

Items that pass Stage 2 get embedded with Voyage-3-large (2048d) and POSTed to R6G:8546 `/api/gateway-insert`. The `has_vector` field is set to `1.0` if vectorization succeeded, `0.0` otherwise. **Anything with `has_vector = 0` is invisible to semantic search** — this is the most common silent failure mode, and the reason the wiki rule "always set `has_vector = 1.0` in any scraper record that includes vectors" exists.

### Stage 4 — Domain pre-filter

The LanceDB table `unified_feed` (~307K rows) carries a `domain` column (`macro` / `brazil`). At query time, the search runs `.where("domain = 'brazil'", prefilter=True)` before computing cosine similarity. This is binary, but it's the most consequential single filter — a Brazil query searches ~93K docs instead of ~307K, removing the entire Fed/Treasury surface from contention. **Geo queries route to the macro pool** — there is no separate geo partition.

### Stage 5 — Query-time ranking (the v3 formula)

This is where the per-query intelligence lives. A second Haiku call (`query_understanding_agent.py`) reads the query and outputs three floats:
- `macro_pct ∈ [0, 1]` — how macro this query is
- `geo_pct ∈ [0, 1]` — how geo this query is (must sum to 1.0 with macro_pct)
- `source_importance ∈ [0, 0.8]` — how much source identity matters

Those three numbers drive everything:

```
sem_w = 0.70 - si · 0.55       # 0.70 → 0.26
src_w = 0.15 + si · 0.55       # 0.15 → 0.59
fre_w = 0.15                   # constant

source_score = (M · macro_pct + G · geo_pct) / 5     # for macro lens
final = semantic · sem_w + source_score · src_w + freshness · fre_w
```

Then the result is multiplied by the `priority` multiplier (1.5× / 1.0× / 0.5×) and, for Brazil, the `class` multiplier (5→1.5×, 4→1.25×, etc.). Finally the **entity boost** overlay injects rows from any entity mentioned in the query.

## What changes between macro and geo

| Aspect | Macro query | Geo query |
|---|---|---|
| Vector-DB partition | macro pool (~170K) | macro pool (~170K) — same |
| Pre-filter | `domain = 'macro'` | `domain = 'macro'` — same |
| `macro_pct` from classifier | ~0.9 | ~0.3 |
| `geo_pct` from classifier | ~0.1 | ~0.7 |
| Effective source weight per item | `M · 0.9 + G · 0.1` | `M · 0.3 + G · 0.7` |
| Soul layer | `soul_global.md` | `soul_global.md` + `soul_iran.md` (when Iran-related) |
| Entity overlay | macro entities (BankNews1, Donnelly…) | geo entities (Bremmer, Blas, Trofimov, Marandi…) |
| Tier 1 agent data injected | markets dashboard | iran_proxies + hormuz_monitor + conflict_tracker + polymarket |

The bot looks like a different system per lens, but it's the **same vector pool and the same formula** — only the three classifier floats and the entity overlay change.

---

Next: [`02_INGESTION_FILTERING.md`](./02_INGESTION_FILTERING.md) — the two per-item 1-to-10 scores in detail.
