# 04 — Macro vs. Geo: one pool, two lenses

> Geo is not a separate corpus. There is no `domain = 'geo'` column. Geo is a *projection* of the macro pool, achieved by blending two per-source numbers — `M` (1-5) and `G` (1-5) — by the classifier's `macro_pct` and `geo_pct`.

This is the design choice most people get wrong on first reading. The system has **two** vector partitions in `unified_feed`: `macro` and `brazil`. There is no third. A geo query like "Iran war impact on oil" hits the **macro** partition and is shaped at rank time, not at filter time.

## A) Why no separate geo domain

Three reasons:

1. **Geo and macro overlap.** Oil supply shocks are both geo (Hormuz) and macro (Brent prices). Sanctions are both geo (Russia) and macro (USD reserves). A partition would force every row into one bucket, and the cross-domain queries would suffer.
2. **The sources overlap too.** Bremmer is geo. Donnelly is macro. Bloomberg is both. JPOST is mostly geo. A partition would force you to pick one classification per source — and you'd be wrong half the time.
3. **The blend solves it cleanly.** Two per-source numbers (`M`, `G`) and two per-query numbers (`macro_pct`, `geo_pct`) is enough. The same row gets a different *effective* quality score depending on the query.

## B) What `M` and `G` actually mean

Both live in `source_classifications.db`, both are integers `1-5`, both are editable inline via the 8567 weights dashboard.

`M` = "How much should this source's content count when the query is about macro/markets?"
- `M = 5`: pure macro source. BankNews1, BankNews2, Provider2, Donnelly, Provider1, Itaú macro, ANZ research, BBG, WSJ, FT.
- `M = 4`: macro-leaning but not exclusive. Reuters, MNI, Foreign Affairs, ZeroHedge.
- `M = 3`: dual-use. Bremmer, JPOST, NYT Iran, BCA Research.
- `M = 2`: incidental macro. The War Zone, Al Jazeera, Anadolu, Xinhua.
- `M = 1`: rarely macro-relevant.

`G` = "How much should this source's content count when the query is about geopolitics?"
- `G = 5`: pure geo source. Bremmer, JPOST, Al Jazeera, Anadolu, Xinhua, The War Zone, Iran International, Trofimov, Marandi, Vali Nasr, Alhajji (oil-geo), Pape, Jacobs ICG.
- `G = 4`: strong geo coverage. Blas (oil + sanctions), Foreign Affairs, Foreign Policy, NYT Iran.
- `G = 3`: regular geo coverage embedded in macro context. Bloomberg, WSJ, FT, Reuters.
- `G = 2`: occasional geo angle. BankNews1 top-of-mind, MNI.
- `G = 1`: no meaningful geo coverage. Most equity-focused desks.

**Single-classification sources are rare.** Most sources have both numbers > 1. The realism: a Bloomberg analyst tweeting about a Treasury auction is `M=5, G=2`; the same analyst tweeting about Iran sanctions is *also* `M=5, G=2`, and the *query* dictates whether that content is weighted up or down.

## C) Concrete examples from production

Here are ~30 sources with their dashboard ratings, organized by their effective lens:

### Pure macro (M=5, G=1-2)

| Source | M | G | priority | Why |
|---|---|---|---|---|
| BankNews1 (email + drive + tweets) | 5 | 2 | high | Macro research desk |
| BankNews2 (drive + podcast) | 5 | 1 | high | Macro research |
| Provider2 | 5 | 2 | high | Macro newsletter |
| Donnelly / Spectra Markets | 5 | 2 | high | FX + rates daily |
| Provider1 | 5 | 2 | high | Pre-market macro |
| Itaú macro / global / inflation | 5 | 1 | high | Bank macro research |
| ANZ "5 in 5" | 5 | 1 | high | AU/NZ macro |
| MNI Markets | 5 | 2 | normal | Fed/ECB news wire |
| Rosenberg Research | 5 | 1 | high | Macro views |
| Pantheon Macro | 5 | 1 | normal | US data |
| El-Erian | 5 | 3 | high | Macro + occasional geo |

### Macro-leaning with real geo coverage (M=4-5, G=3-4)

| Source | M | G | priority | Why |
|---|---|---|---|---|
| Bloomberg (wire + opinion) | 5 | 3 | high | Macro wire + geo desk |
| WSJ | 5 | 3 | high | Wide coverage |
| Financial Times | 5 | 3 | high | Wide coverage |
| Reuters | 4 | 3 | normal | Wire |
| Foreign Affairs | 3 | 4 | normal | Geo essays |
| BCA Research | 4 | 3 | high | Iran dashboard added Apr 2026 |

### Pure geo specialists (M=2-3, G=5)

| Source | M | G | priority | Why |
|---|---|---|---|---|
| Ian Bremmer | 3 | 5 | high | Geopolitics anchor |
| @yarotrof (Trofimov, WSJ) | 2 | 5 | high | Iran/Ukraine on-ground |
| @vali_nasr | 3 | 5 | high | Iran expert |
| @AnnaLeaJacobs (ICG) | 2 | 5 | high | Iran/ME policy |
| Robert Pape | 2 | 5 | high | War studies |
| Javier Blas (Bloomberg Opinion) | 4 | 5 | high | Oil + sanctions |
| The War Zone (TWZ) | 2 | 5 | normal | Military ops |
| Jerusalem Post (JPOST) | 3 | 5 | high | Israeli perspective |
| Anadolu Agency | 2 | 5 | normal | Turkish wire — Tehran access |
| Xinhua English | 2 | 5 | normal | Chinese wire — Tehran access |
| Al Jazeera (iran_intel) | 2 | 5 | normal | Iran FM quotes, IRGC |
| Iran International | 2 | 5 | normal | Iranian diaspora |
| Anas Alhajji | 3 | 5 | high | Oil-market impact of conflict |
| Marandi (s_m_marandi) | 2 | 5 | normal | Tehran POV |

### Geo with macro angle (M=3-4, G=4-5)

| Source | M | G | priority | Why |
|---|---|---|---|---|
| Howard Lutnick | 4 | 4 | high | Trade + tariffs (Commerce) |
| Scott Bessent | 5 | 3 | high | Treasury Sec — macro + tariffs |
| Hendriks / Spectator | 2 | 4 | normal | Russia angle |
| Spectator | 2 | 4 | normal | UK conservative POV |

### Reading these tables

A few things jump out:

- **`high` priority is widespread** for both lenses. The `priority` multiplier (1.5×) is used to surface curated allowlist sources; it's not a topic signal.
- **G=5 has more sources than M=5.** This reflects the editorial reality that "geopolitics" is a smaller pool of specialists than "macro/markets". The same sources cycle through every geo query.
- **The classifier doesn't see this table.** It outputs `macro_pct` and `geo_pct` based on the *query text* alone. The blend happens at scoring time, after both are known.

## D) The both-sides rule for Iran

`soul_iran.md` adds a *prompt-level* constraint when the query touches Iran:

> ALWAYS include Iran's own perspective and statements in any Iran war response.

Mechanically, this is enforced at **two layers**:

1. **Source allowlist** — the entity files for Khamenei, Pezeshkian, Araghchi, Ghalibaf, Marandi (regime voices) and the wire sources Anadolu / Xinhua / Al Jazeera / Iran International are all `G = 5, status = active`. They're in the candidate pool by default for any geo query.
2. **Synthesis prompt** — when `geo_pct > 0.4` and Iran-keywords detected, `soul_iran.md` is concatenated into the system prompt for Sonnet. That prompt explicitly says: cite Tehran's position; if absent, note "no Iranian statements found in this time window."

This is the system catching a known failure mode (Western-only narrative) at the *prompt* level, not at the ranking level. The ranking already includes regime-voice rows in the candidate set — the soul says "now actually use them."

## E) Worked example — same query, three lens variations

Query: **"What's happening in oil markets?"**

This is genuinely dual-use. Let's see how three classifier outputs map to different rankings.

### Lens 1: "Pure macro" classifier output
- `macro_pct = 0.85`, `geo_pct = 0.15`, `si = 0.0`
- Weights: `sem_w = 0.70`, `src_w = 0.15`, `fre_w = 0.15`
- Effective source_score for **Bloomberg wire** (M=5, G=3): `(5·0.85 + 3·0.15)/5 = 0.94`
- Effective source_score for **Javier Blas** (M=4, G=5): `(4·0.85 + 5·0.15)/5 = 0.83`
- Bloomberg outranks Blas on source quality.

### Lens 2: "Mixed" classifier output
- `macro_pct = 0.50`, `geo_pct = 0.50`, `si = 0.0`
- Effective source_score for **Bloomberg wire**: `(5·0.5 + 3·0.5)/5 = 0.80`
- Effective source_score for **Javier Blas**: `(4·0.5 + 5·0.5)/5 = 0.90`
- **Blas now outranks Bloomberg** by 10 percentage points on source quality.

### Lens 3: "Geo dominant" classifier output
- `macro_pct = 0.20`, `geo_pct = 0.80`, `si = 0.0`
- Effective source_score for **Bloomberg wire**: `(5·0.2 + 3·0.8)/5 = 0.68`
- Effective source_score for **Javier Blas**: `(4·0.2 + 5·0.8)/5 = 0.96`
- **Blas dominates**, Bloomberg drops well behind.

Same query text → same vector pool → same semantic scores. **What changes is the source weight, by 30+ percentage points, purely from the classifier's two-float intent read.**

If you tilt the classifier slightly (say its prompt is biased toward macro), you get different rankings without changing any source rating. This is why the classifier prompt is a load-bearing artifact and lives in the House MCP for review.

## F) Brazil is genuinely separate

A few notes on why Brazil gets its own partition while geo doesn't:

- **Language barrier**: Brazil corpus is Portuguese-dominant; macro/geo is English-dominant. Cross-language semantic similarity is poor enough that a Brazil row scores low against a macro query *even when relevant*.
- **Topic isolation**: Brazilian fiscal/electoral/STF news rarely matters to a macro question and vice versa. The conflation cost is high; the dual-use rate is low.
- **Different vocabulary**: "Selic" is BCB only; "Copom" is BCB only; "STF" is judicial. No leakage into macro queries.

So Brazil gets `domain = 'brazil'` and a pre-filter. Geo doesn't, because the leakage *is* the point — a query about Hormuz wants both Bloomberg's tanker tracking and JPOST's strike coverage, ideally on the same page.

## G) When the M/G blend goes wrong

Failure modes seen in production:

- **Source mis-rated**: someone gives Bremmer `M = 5, G = 5`. Suddenly Bremmer outranks BankNews1 on a Fed query. Fix: revisit ratings periodically; the dashboard makes this a one-click edit.
- **Classifier wrong**: query "Fed reaction to Iran strike" — classifier says `macro_pct = 0.3, geo_pct = 0.7` (geo-heavy because of Iran), but the user wanted Fed analysis. Symptom: Bremmer outranks BankNews1. Fix: the classifier prompt is editable; add an example or refine the rubric.
- **Both wrong**: nothing in the ranking can rescue this. Fall back on entity boost — if "BankNews1" was named in the query, the entity overlay (next doc) forces a BankNews1 row injection regardless of source_score.

The system's robustness comes from having three orthogonal mechanisms (semantic, source_score, entity overlay) that overlap. If any one fails, the others usually compensate.

---

Next: [`05_ENTITY_BOOSTS.md`](./05_ENTITY_BOOSTS.md) — the per-entity overlay that backstops the formula.
