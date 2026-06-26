# 02 — Ingestion filtering: the two per-item 1-to-10 scores

> Before a tweet or article touches the vector store, it is graded by a small, dedicated Haiku call. This is the first place where a *machine* makes a ranking decision — and it's the cheapest place to throw something out.

There are **two** ingestion graders, one per input:

| Input | Grader script | Server | Scale | Prompt style |
|---|---|---|---|---|
| Tweets | `xscraper_gateway.py` | Gateway (44.227.226.179) | **1-10** | "Score this financial tweet for a macro/markets intelligence feed" |
| RSS headlines | `macro_ranker.py` | Gateway (same) | **0-10** | "Rate this news headline for MACRO/MARKET RELEVANCE to investors" |

Both call `claude-haiku-4-5`. Both write the score into a column that downstream stages read. **Both fire before vectorization** — junk never costs the Voyage spend.

The full files are checked in at [`reference_code/xscraper_gateway.py`](./reference_code/xscraper_gateway.py) and [`reference_code/macro_ranker.py`](./reference_code/macro_ranker.py).

---

## A) The tweet path — `xscraper_gateway.py`

Runs on cron `2,22,42 * * * *` (every 20 min). The Sources Manager dashboard at port 8551 exposes the **list of allowed accounts** plus per-account metadata: `classification` (macro/brazil), `priority` (high/normal/low), `is_vip` (boolean).

### The four gates, in order

```mermaid
flowchart LR
    A[fetch tweet via twitterapi.io advanced_search] --> B{junk regex?}
    B -->|yes| BJ[ai_score = 1.0<br/>is_junk = true<br/>status = auto_junked]
    B -->|no| C{is_vip?}
    C -->|yes| CV[ai_score = 7.0<br/>status = vip_scored<br/>SKIP LLM]
    C -->|no| D[Haiku 1-10 scoring]
    D --> E{score ≤ 3?}
    E -->|yes| EJ[is_junk = true]
    E -->|no| OK[ai_score = score<br/>status = enriched]
    BJ --> V[Voyage 2048d]
    CV --> V
    EJ --> V
    OK --> V

    classDef teal fill:#ccfbf1,stroke:#14b8a6
    classDef red fill:#fee2e2,stroke:#dc2626
    class D teal
    class BJ,EJ red
```

### Gate 1 — Junk regex (free)

Three patterns kill the obvious noise without an LLM call:

```python
JUNK_PATTERNS = [
    r'(?i)\b(giveaway|airdrop|nft drop|free mint)\b',
    r'(?i)\b(click link|sign up now|use code|promo)\b',
    r'(?i)follow .{0,20}retweet',
]
```

On match: `ai_score = 1.0`, `is_junk = true`, `status = 'auto_junked'`. The tweet is still stored — useful for audit and to detect new junk patterns later — but every downstream consumer treats `is_junk = true` as a hard cap.

> **Why store junk at all?** Because absence of evidence isn't evidence of junkness. Keeping the row makes "show me everything @SomeAccount posted in the last 24h" a real query rather than a debugging session.

### Gate 2 — VIP bypass (free, by design)

If `ACCOUNT_META[username.lower()]['is_vip']` is set, skip the Haiku call and stamp `ai_score = 7.0`, `status = 'vip_scored'`. The number 7 isn't arbitrary — it's deliberately *above* the junk threshold (3) but *below* the central-bank ceiling (9-10), so a VIP tweet ranks well by default but doesn't outrank a Fed press release.

**Why have a bypass at all?** Because if Pedro has already decided DeItaone is on the allowlist with `priority = high`, asking Haiku "is this a good tweet?" is a noise source — Haiku will sometimes say 4/10 for a one-line breaking-news squawk because it lacks context. The bypass says: *we already decided*.

This is the same principle as `junk_bypass: true` in the entity files (see `05_ENTITY_BOOSTS.md`).

### Gate 3 — Haiku 1-10 scoring

For non-VIP, non-junk tweets, a single Haiku call:

```
Score this financial tweet 1-10 for a macro/markets intelligence feed.
9-10: Central bank decisions, major policy, Fed/ECB/Copom
7-8:  Market-moving data, earnings, macro indicators
5-6:  Market commentary, analysis
3-4:  General news, low relevance
1-2:  Spam, promotion, irrelevant

@username: <tweet text, first 500 chars>

Return ONLY a JSON: {"score": 7, "feed": "macro"}
```

Output is parsed as JSON with a regex fallback. `max_tokens = 50` — the model is *forced* to be terse, which is what you want from a grader.

### Gate 4 — Hard floor at 3

If Haiku returns `score ≤ 3`, the tweet is flipped to `is_junk = true`. This is a *post-hoc* junk classification — useful when something slipped past the regex (a poorly-disguised promo tweet, a sports headline from a financial account).

### What the score is used for downstream

`ai_score` survives into the LanceDB row. It's read by:
- The **fallback scoring path** (when Voyage embedding is missing): `fallback_score = semantic·0.75 + time_decay·0.15 + ai_score·0.10`. So a tweet's Haiku 1-10 ingestion grade contributes ~10% of its fallback rank.
- The **8567 weights dashboard** — visible per row when debugging "why isn't this tweet showing up?"
- **Some Telegram footers** — `[domain: macro | searched: 170K | ai_score: 8 | …]`

### Reading the numbers — what does an `ai_score = 7` actually mean?

Concretely, in production:
- `ai_score = 1` → spam, retweet farm, automated repost. Vast majority filtered by regex.
- `ai_score = 3-4` → general business news from a financial account, but not market-moving. Earnings of a small company, M&A news.
- `ai_score = 5-6` → analyst commentary, opinion. "Why I think the Fed will be patient." Real signal but not breaking.
- `ai_score = 7-8` → market-moving data or material analyst takes. NFP print reaction, Donnelly Friday Speedrun, BankNews1 top-of-mind.
- `ai_score = 9-10` → Fed decision, FOMC statement, central bank surprise, Treasury announcement. Rare.

---

## B) The RSS / news path — `macro_ranker.py`

Runs on cron `37 */2 * * *` (37 minutes past every 2nd hour). The full file is 99 lines — short enough to reproduce here in spirit:

### The flow

```mermaid
flowchart LR
    A[RSS poll<br/>BBG · WSJ · FT · MW · RTRS · JPOST · BARN] --> B[news_feed.db<br/>headline + URL<br/>macro_score = NULL]
    B --> C[macro_ranker.py<br/>SELECT WHERE macro_score IS NULL]
    C --> D[Haiku 0-10 per headline]
    D --> E[UPDATE news_feed SET macro_score = ?]
    E --> F{score above<br/>extraction threshold?}
    F -->|yes| G[gold daemon worker<br/>ZenRows full-text scrape]
    F -->|no| H[skip extraction<br/>headline-only row]
    G --> V[Voyage 2048d]
    H -.-> V

    classDef teal fill:#ccfbf1,stroke:#14b8a6
    class D teal
```

### The Haiku prompt — verbatim

```
Rate this news headline 0-10 for MACRO/MARKET RELEVANCE to investors.

SCORE 10:   Federal Reserve, FOMC, Fed Chair, US monetary policy, interest rate decisions
SCORE 9-10: Trump economic policy, Treasury Secretary (Bessent), US fiscal policy, tariffs, trade war
SCORE 8-9:  US economic data (GDP, CPI, jobs, inflation, consumer), central bank policy (ECB, BOJ, BOE)
SCORE 7-8:  Stock market crashes/bubbles, major index moves (S&P, Nasdaq), market sentiment shifts
SCORE 7-8:  Famous macro investors/analysts (Grantham, Druckenmiller, Dalio, Currie, El-Erian)
SCORE 7-8:  Commodities supercycle, oil/gold/metals price moves, currency moves (dollar, yen)
SCORE 6-7:  Major tech earnings WHEN market-moving (Microsoft, Apple billions lost/gained)
SCORE 6-7:  Emerging market crises, China economy, global growth concerns
SCORE 5-6:  Sector rotation, bond markets, yield curve, credit spreads
SCORE 4-5:  Individual company earnings (not market-moving), sector-specific news
SCORE 2-3:  M&A deals, PE/VC news, company-specific announcements
SCORE 0-1:  Entertainment, sports, lifestyle, local crime, weather, celebrity

Headline: {headline}

Respond with ONLY a single number 0-10.
```

`max_tokens = 10` — single-digit-or-double-digit answer. Regex-parsed: `re.search(r'(\d+)', score_text)` → clamped to `[0, 10]`.

### What the score gates

The score is the **decision** for whether to spend ZenRows / cookies budget on full-text extraction:
- The gold daemon workers (`w1` BBG+MW, `w2` WSJ+FT+BARN, `w3` RTRS+JPOST) poll `news_feed.db WHERE macro_score >= threshold AND status = 'pending'`.
- Headlines that didn't clear the threshold stay in the DB as headline-only rows. They can still appear in search via headline-only embedding, but with a much lower content quality.

This is the cost-control mechanism. WSJ scraping costs real money (paid cookies, 14-25min rotation). Burning that on a sports headline would be wasteful. The Haiku grade is what keeps WSJ extraction focused on Fed coverage.

### Why a separate scale for news vs. tweets (0-10 vs. 1-10)?

Pure historical accident — tweet scoring shipped first with `1-10`, news scoring added later with `0-10`. **Both ranges produce the same downstream behavior** because:
- Tweets are evaluated against the `is_junk` threshold (≤3).
- News headlines are evaluated against an extraction threshold (typically 4-5).
- Both feed into the `ai_score` column in `unified_feed` after Voyage embedding.

If you're porting this: pick one scale, document it, and stick with it. The lesson is *that the score exists* and *that it gates downstream work*, not the specific scale.

### Reading the numbers — what does `macro_score = 6` mean?

- `0-1` — entertainment / sports / local crime / weather. Discarded.
- `2-3` — M&A, single-company news, niche industry. Sometimes extracted on slow days.
- `4-5` — sector news, smaller earnings. Extraction gated by source priority.
- `6-7` — China growth, EM crisis, bond markets, credit spreads. Always extracted.
- `8-9` — central bank policy, US data prints. Always extracted, often timeline-tagged.
- `10` — Fed / FOMC / Powell. Always extracted, always tagged for the `#summary` digest.

---

## C) Edge cases worth knowing

### Email research (BankNews1, Donnelly, Provider1, Itaú, Substack ×16)

Emails are pulled by per-source scripts (`gs_haiku`, `brent_donnelly`, etc.) on Gateway. They go through a **Haiku CLEANING** pass (extracts the actual research text from the email HTML wrapper, removes legal disclaimers, isolates the chart titles) but they do **not** go through `macro_ranker.py`. The implicit assumption: if Pedro subscribed to a BankNews1 macro-research email, every email is on-topic by definition. The cleaning step exists to make the *content* readable, not to grade *relevance*.

This is the cousin of the VIP bypass at the tweet level: a curated subscription doesn't need a grader.

### PDFs from Google Drive (BankNews1 / BankNews2 / Provider2 / JPM / MS / Pantheon / Citi / HSBC / Barclays / BofA / Santander)

PDFs go through Sonnet VLM extraction (Brent Donnelly's Friday Speedrun is the classic example — charts + commentary). They get tagged with the source name and inserted directly. Again, **no relevance gate** — the cost was already paid in subscribing to the research.

### Web scrapers (Reuters, ZH, MNI, FA, Atlantic, TWZ, BCA, NYT Iran, Blas, RBA, Trump Approval)

These are RSS/sitemap pulls that hit the same `news_feed.db` queue but, in practice, the extraction is so cheap (publicly available HTML) that the macro_ranker score is treated as advisory rather than gating. Everything from these feeds is extracted; the score lives in the row for query-time use.

### Brazil-specific feeds (UOL, CNN Brasil, Pesquisas)

There is a **separate Brazil ranker** path with a Portuguese prompt focused on Brazilian politics, fiscal, and electoral relevance. Same mechanic, different score column. Brazil scope uses `source_class` (1-5) at query time, not `M` and `G` — so the ingestion grade there contributes via a different formula. See `06_NUMBERS_QUICK_REFERENCE.md`.

### What if the Haiku call fails?

Both graders return `None` on exception. `xscraper_gateway` continues with `ai_score = 5.0` (the safe middle); `macro_ranker` leaves `macro_score = NULL` and tries again next cron run. Failure is **soft** by design — a transient API blip should never cause data loss.

---

## D) Why this design is the right shape

A few non-obvious calls:

**Two graders, not one.** Tweets and headlines are different beasts. A tweet is dense, short, and often a fragment. A headline is structured by the publisher. Forcing one prompt to grade both would be worse than two specialized prompts.

**Score the headline, not the body.** `macro_ranker` reads only the headline, not the article body. This is deliberate: a publisher's headline *is* the relevance signal. If a headline doesn't clear the bar, you don't want to fetch the body (and pay scrape cost) just to find out the body doesn't either.

**Hard regex before LLM.** Three lines of regex remove 80%+ of the junk (giveaways, click-bait, retweet farms). LLM calls scale at the per-item level; regex is O(1).

**Score is stored, not just used.** `ai_score` and `macro_score` survive into the vector store, which means:
- Query-time ranking can blend them (`fallback_score = … + ai_score · 0.10`).
- The dashboard can sort by them when debugging.
- A future re-ranker can use them as training signal.

If you only use the score to *gate* and then throw it away, you've thrown away a labeled dataset.

**The grader and the consumer are decoupled.** Nothing in `m3xa_rag_8550.py` calls Haiku to grade an item. By the time RAG sees a row, that work is done. This is the same principle as the `#issue` → soul amendment loop: detection runs on its own schedule, consumers read the result. It scales much better than tight coupling.

---

Next: [`03_QUERY_TIME_RANKING.md`](./03_QUERY_TIME_RANKING.md) — what the *retrieval* path does with everything we just stored.
