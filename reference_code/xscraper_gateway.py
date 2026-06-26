#!/usr/bin/env python3
"""
XSCRAPER Twitter Gateway v2 - Advanced Search Edition
=============================================================
Migrated from broken list/tweets endpoint to advanced_search (March 11, 2026).
The list endpoint was returning cached March 4 data for 7+ days.

Uses time-windowed advanced search with batched account queries:
  from:user1 OR from:user2 ... since:{last_check} until:{now}

Gateway handles: ALL internet ops (TwitterAPI.io, Claude scoring, Voyage vectors)
R6G handles: LanceDB storage via HTTP POST (8546 gateway-insert)

Schedule: 2,22,42 * * * * (every 20 minutes)
"""

import os
import sys
import json
import re
import time
import sqlite3
import requests
import fcntl
from datetime import datetime, timezone, timedelta

BASE_DIR = '/home/ubuntu/scrapers'
SENT_DB = os.path.join(BASE_DIR, 'data', 'xscraper_sent.db')
STATE_DB = os.path.join(BASE_DIR, 'data', 'xscraper_state.db')
LOCK_FILE = '/tmp/xscraper_gateway.lock'
R6G_INSERT_URL = 'http://52.32.238.253:8546/api/gateway-insert'
R6G_INSERT_SECRET = 'gw_insert_2026'
EMBEDDING_DIM = 2048

R6G_SOURCES_URL = 'http://52.32.238.253:8551/api/twitter-accounts'
BATCH_SIZE = 8

# Account data loaded at runtime from 8551 API (or fallback)
ALL_ACCOUNTS = []
ACCOUNT_META = {}  # username_lower -> {classification, priority, is_vip}


def load_accounts_from_8551():
    """Fetch tracked accounts from R6G 8551 Sources Manager."""
    try:
        resp = requests.get(R6G_SOURCES_URL, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        accounts = data.get('accounts', [])
        if not accounts:
            return None
        result = []
        meta = {}
        for a in accounts:
            uname = a['username']
            result.append(uname)
            meta[uname.lower()] = {
                'classification': a.get('classification', 'macro'),
                'priority': a.get('priority', 'normal'),
                'is_vip': a.get('is_vip', False),
            }
        return result, meta
    except Exception as e:
        log("8551 API unreachable: {} — using fallback".format(str(e)[:60]))
        return None


FALLBACK_ACCOUNTS = {
    'macro': [
        'DeItaone', 'FirstSquawk', 'financialjuice', 'zerohedge',
        'Reuters', 'WSJ', 'FT', 'FTMarkets', 'barronsonline',
        'WSJmarkets', 'fteconomics', 'FTAlphaville', 'ftbreakingnews',
        'CNBCnow', 'Bloomberg', 'ianbremmer', 'NickTimiraos', 'elerianm',
        'JavierBlas', 'robin_j_brooks', 'LizAnnSonders', 'donnelly_brent',
        'biancoresearch', 'AndreasSteno', 'ExanteData', 'conorsen',
        'charliebilello', 'jimbianco', 'TheStalwart', 'EconBerger',
        'michaelxpettis', 'Fullcarry', 'jmhorp', 'GoldmanSachs',
        'PantheonMacro', 'federalreserve', 'Brad_Setser', 'SecScottBessent',
    ],
    'brazil': [
        'Metropoles', 'CNNBrasil', 'folha', 'valoreconomico',
        'Estadao', 'infomoney', 'revistaoeste', 'o_antagonista',
        'Poder360', 'BlogdoNoblat', 'JotaInfo', 'EleicaoBr2026',
        'CentralDireitaB', 'Rconstantino', 'demori', 'CarlosBolsonaro',
        'laurojardim', 'ColunaCH', 'miriamleitao', 'radaronline',
    ],
}

FALLBACK_VIP = {
    'deitaone', 'firstsquawk', 'financialjuice', 'zerohedge',
    'nicktimiraos', 'elerianm', 'ianbremmer', 'javierblas',
    'robin_j_brooks', 'goldmansachs', 'lisaabramowicz1', 'jimbianco',
    'cnbcnow', 'unusual_whales', 'brad_setser', 'secscottbessent',
    'charliebilello', 'donnelly_brent', 'michaelxpettis', 'pantheonmacro',
}


def init_accounts():
    """Load accounts from 8551 API, fall back to hardcoded list."""
    global ALL_ACCOUNTS, ACCOUNT_META

    result = load_accounts_from_8551()
    if result:
        ALL_ACCOUNTS, ACCOUNT_META = result
        log("Loaded {} accounts from 8551 API".format(len(ALL_ACCOUNTS)))
    else:
        ALL_ACCOUNTS = []
        ACCOUNT_META = {}
        for cls, accts in FALLBACK_ACCOUNTS.items():
            for a in accts:
                ALL_ACCOUNTS.append(a)
                is_vip = a.lower() in FALLBACK_VIP
                ACCOUNT_META[a.lower()] = {
                    'classification': cls,
                    'priority': 'high' if is_vip else 'normal',
                    'is_vip': is_vip,
                }
        log("Using fallback: {} accounts".format(len(ALL_ACCOUNTS)))
LOOKBACK_MINUTES = 25
MAX_LOOKBACK_HOURS = 2


def load_api_keys():
    vault_path = os.path.join(BASE_DIR, 'config', 'api_vault.env')
    keys = {}
    if os.path.exists(vault_path):
        with open(vault_path) as f:
            for line in f:
                if '=' in line and not line.startswith('#'):
                    k, v = line.strip().split('=', 1)
                    keys[k] = v.strip('"\'')
    return keys


KEYS = load_api_keys()
TWITTERAPI_KEY = KEYS.get('TWITTERAPI_KEY', '')
ANTHROPIC_KEY = KEYS.get('ANTHROPIC_API_KEY', '')
VOYAGE_KEY = KEYS.get('VOYAGE_API_KEY', '')


def log(msg):
    print("[{}] {}".format(datetime.now().strftime('%H:%M:%S'), msg), flush=True)


# ═══════════════════════════════════════════════════════════════
# Dedup tracking via local SQLite
# ═══════════════════════════════════════════════════════════════

def init_sent_db():
    os.makedirs(os.path.dirname(SENT_DB), exist_ok=True)
    conn = sqlite3.connect(SENT_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS sent (
        id TEXT PRIMARY KEY,
        username TEXT,
        sent_at TEXT
    )""")
    conn.commit()
    return conn


def is_already_sent(conn, tweet_id):
    return conn.execute("SELECT 1 FROM sent WHERE id=?", (tweet_id,)).fetchone() is not None


def mark_sent(conn, tweet_id, username):
    conn.execute("INSERT OR IGNORE INTO sent (id, username, sent_at) VALUES (?, ?, ?)",
                 (tweet_id, username, datetime.now().isoformat()))
    conn.commit()


# ═══════════════════════════════════════════════════════════════
# State persistence — tracks last successful fetch time
# ═══════════════════════════════════════════════════════════════

def init_state_db():
    os.makedirs(os.path.dirname(STATE_DB), exist_ok=True)
    conn = sqlite3.connect(STATE_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS state (
        key TEXT PRIMARY KEY,
        value TEXT
    )""")
    conn.commit()
    return conn


def get_last_check_time(conn):
    """Return last check time as UTC datetime, or default lookback."""
    row = conn.execute("SELECT value FROM state WHERE key='last_check_utc'").fetchone()
    if row:
        try:
            dt = datetime.fromisoformat(row[0].replace('Z', '+00:00'))
            max_ago = datetime.now(timezone.utc) - timedelta(hours=MAX_LOOKBACK_HOURS)
            if dt < max_ago:
                return max_ago
            return dt
        except Exception:
            pass
    return datetime.now(timezone.utc) - timedelta(minutes=LOOKBACK_MINUTES)


def set_last_check_time(conn, dt):
    conn.execute("INSERT OR REPLACE INTO state (key, value) VALUES ('last_check_utc', ?)",
                 (dt.isoformat(),))
    conn.commit()


# ═══════════════════════════════════════════════════════════════
# Stage 1: Fetch tweets via Advanced Search API
# ═══════════════════════════════════════════════════════════════

def fetch_tweets_advanced_search(since_dt, until_dt):
    """Fetch tweets from tracked accounts using advanced_search.

    Note: twitterapi.io ignores intra-day time components (HH:MM:SS) in since/until.
    We use date-only queries and rely on xscraper_sent.db dedup to avoid reprocessing.
    """
    url = "https://api.twitterapi.io/twitter/tweet/advanced_search"
    headers = {"X-API-Key": TWITTERAPI_KEY}

    # Use date-only format — API silently ignores HH:MM:SS components
    since_str = since_dt.strftime("%Y-%m-%d")
    until_str = (until_dt + timedelta(days=1)).strftime("%Y-%m-%d")

    all_tweets = []
    batches = [ALL_ACCOUNTS[i:i+BATCH_SIZE] for i in range(0, len(ALL_ACCOUNTS), BATCH_SIZE)]

    for batch_idx, batch in enumerate(batches):
        from_clause = " OR ".join("from:{}".format(u) for u in batch)
        query = "({}) since:{} until:{}".format(from_clause, since_str, until_str)

        cursor = ""
        pages = 0
        batch_tweets = []

        while pages < 5:
            params = {"query": query, "queryType": "Latest"}
            if cursor:
                params["cursor"] = cursor

            try:
                resp = requests.get(url, headers=headers, params=params, timeout=30)
                if resp.status_code != 200:
                    log("  Batch {}: HTTP {} — {}".format(batch_idx, resp.status_code, resp.text[:100]))
                    break

                data = resp.json()
                tweets = data.get('tweets', [])
                if not tweets:
                    tweets = data.get('data', {}).get('tweets', []) if isinstance(data.get('data'), dict) else []

                batch_tweets.extend(tweets)
                pages += 1

                if data.get('has_next_page') and data.get('next_cursor'):
                    cursor = data['next_cursor']
                else:
                    break

            except Exception as e:
                log("  Batch {} error: {}".format(batch_idx, str(e)[:80]))
                break

            time.sleep(0.2)

        if batch_tweets:
            log("  Batch {} ({} accounts): {} tweets".format(batch_idx, len(batch), len(batch_tweets)))
        all_tweets.extend(batch_tweets)

        if batch_idx < len(batches) - 1:
            time.sleep(0.3)

    log("Fetched {} tweets across {} batches (since: {} until: {}, dedup via sent.db)".format(
        len(all_tweets), len(batches), since_str, until_str))
    return all_tweets


def parse_tweet(raw):
    """Convert raw TwitterAPI.io tweet to record format"""
    author = raw.get('author', {})
    username = author.get('userName', 'unknown')
    display_name = author.get('name', username)
    text = raw.get('text', '')
    tweet_id = "tweet_{}".format(raw.get('id', ''))

    created_str = raw.get('createdAt', '')
    try:
        created_at = datetime.strptime(created_str, "%a %b %d %H:%M:%S %z %Y")
        created_at_str = created_at.strftime('%Y-%m-%dT%H:%M:%SZ')
    except Exception:
        created_at_str = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    entities = raw.get('entities', {})
    urls_list = [u.get('expanded_url', u.get('url', '')) for u in entities.get('urls', [])]
    hashtags_list = [h.get('text', '') for h in entities.get('hashtags', [])]

    likes = float(raw.get('likeCount', 0))
    retweets = float(raw.get('retweetCount', 0))
    replies = float(raw.get('replyCount', 0))
    views = float(raw.get('viewCount', 0))

    content_text = "{name} (@{user}):\n{text}\n\nSource: Twitter | Likes: {likes:.0f} | RT: {rt:.0f} | Views: {views:.0f}".format(
        name=display_name, user=username, text=text,
        likes=likes, rt=retweets, views=views
    )
    if hashtags_list:
        content_text += "\nHashtags: {}".format(", ".join(hashtags_list))
    if len(content_text) < 110:
        content_text += "\n\nFetched via XSCRAPER Gateway at {}".format(datetime.now().strftime('%Y-%m-%d %H:%M'))

    meta = ACCOUNT_META.get(username.lower(), {})
    feed_type = meta.get('classification', 'macro')

    return {
        'id': tweet_id,
        'username': username,
        'display_name': display_name,
        'title': '',
        'text': text,
        'content_text': content_text,
        'body': text,
        'sender': username,
        'author': display_name,
        'urls': ','.join(urls_list) if urls_list else '',
        'created_at': created_at_str,
        'scraped_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'source_type': 'tweet',
        'source': 'twitter',
        'feed_type': feed_type,
        'likes': likes,
        'retweets': retweets,
        'replies': replies,
        'views': views,
        'hashtags': ','.join(hashtags_list) if hashtags_list else '',
        'is_junk': False,
        'ai_score': 5.0,
        'status': 'pending',
    }


# ═══════════════════════════════════════════════════════════════
# Stage 2: Quick Claude enrichment (score + junk detection)
# ═══════════════════════════════════════════════════════════════

JUNK_PATTERNS = [
    r'(?i)\b(giveaway|airdrop|nft drop|free mint)\b',
    r'(?i)\b(click link|sign up now|use code|promo)\b',
    r'(?i)follow .{0,20}retweet',
]


def quick_enrich_batch(records):
    """Score a batch of tweets with Claude Haiku"""
    if not ANTHROPIC_KEY or not records:
        return records

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    except Exception as e:
        log("Anthropic init error: {}".format(e))
        return records

    for rec in records:
        username = rec.get('username', '')
        text = rec.get('text', '')

        is_junk = False
        for pattern in JUNK_PATTERNS:
            if re.search(pattern, text):
                rec['is_junk'] = True
                rec['ai_score'] = 1.0
                rec['status'] = 'auto_junked'
                is_junk = True
                break

        if is_junk:
            continue

        acct_meta = ACCOUNT_META.get(username.lower(), {})
        if acct_meta.get('is_vip'):
            rec['ai_score'] = 7.0
            rec['status'] = 'vip_scored'
            continue

        try:
            prompt = """Score this financial tweet 1-10 for a macro/markets intelligence feed.
9-10: Central bank decisions, major policy, Fed/ECB/Copom
7-8: Market-moving data, earnings, macro indicators
5-6: Market commentary, analysis
3-4: General news, low relevance
1-2: Spam, promotion, irrelevant

@{}: {}

Return ONLY a JSON: {{"score": 7, "feed": "macro"}}""".format(username, text[:500])

            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=50,
                messages=[{"role": "user", "content": prompt}]
            )
            result = resp.content[0].text.strip()
            json_match = re.search(r'\{[^}]+\}', result)
            if json_match:
                data = json.loads(json_match.group())
                score = float(data.get('score', 5))
                rec['ai_score'] = score
                rec['is_junk'] = score <= 3
                rec['status'] = 'enriched'
        except Exception:
            pass

    return records


# ═══════════════════════════════════════════════════════════════
# Stage 3: Voyage AI vectorization
# ═══════════════════════════════════════════════════════════════

def vectorize_batch(records):
    """Add Voyage AI embeddings to records"""
    if not VOYAGE_KEY or not records:
        for rec in records:
            rec['content_vector'] = [0.0] * EMBEDDING_DIM
            rec['has_vector'] = 0.0
        return records

    try:
        import voyageai
        client = voyageai.Client(api_key=VOYAGE_KEY)
    except Exception as e:
        log("Voyage init error: {} — using zero vectors".format(e))
        for rec in records:
            rec['content_vector'] = [0.0] * EMBEDDING_DIM
            rec['has_vector'] = 0.0
        return records

    texts = [r.get('text', '')[:10000] for r in records]

    try:
        BATCH = 25
        all_vectors = []
        for i in range(0, len(texts), BATCH):
            batch_texts = texts[i:i+BATCH]
            result = client.embed(batch_texts, model="voyage-3-large", output_dimension=2048)
            all_vectors.extend(result.embeddings)
            if i + BATCH < len(texts):
                time.sleep(0.5)

        for j, rec in enumerate(records):
            if j < len(all_vectors):
                rec['content_vector'] = all_vectors[j]
                rec['has_vector'] = 1.0
            else:
                rec['content_vector'] = [0.0] * EMBEDDING_DIM
                rec['has_vector'] = 0.0
        log("Vectorized {} tweets with Voyage AI".format(len(all_vectors)))
    except Exception as e:
        log("Voyage batch error: {} — using zero vectors".format(e))
        for rec in records:
            rec['content_vector'] = [0.0] * EMBEDDING_DIM
            rec['has_vector'] = 0.0

    return records


# ═══════════════════════════════════════════════════════════════
# Send to R6G
# ═══════════════════════════════════════════════════════════════

def send_to_r6g(records):
    """POST records to R6G 8546 /api/gateway-insert"""
    if not records:
        return 0

    inserted = 0
    BATCH = 10

    for i in range(0, len(records), BATCH):
        batch = records[i:i+BATCH]
        try:
            resp = requests.post(
                R6G_INSERT_URL,
                json=batch,
                headers={
                    'X-Gateway-Auth': R6G_INSERT_SECRET,
                    'Content-Type': 'application/json',
                },
                timeout=(30, 60),
            )
            if resp.status_code == 200:
                data = resp.json()
                inserted += data.get('inserted', 0)
                errors = data.get('errors', [])
                if errors:
                    for e in errors[:3]:
                        log("  R6G insert error: {}".format(e))
            else:
                log("  R6G HTTP {}".format(resp.status_code))
        except Exception as e:
            log("  R6G error: {}".format(str(e)[:80]))

    return inserted


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main():
    init_accounts()

    log("=" * 60)
    log("XSCRAPER GATEWAY v2 — Advanced Search (8551-driven)")
    vip_count = sum(1 for m in ACCOUNT_META.values() if m.get('is_vip'))
    log("Accounts: {} | VIP: {} | Batches of {}".format(len(ALL_ACCOUNTS), vip_count, BATCH_SIZE))
    log("=" * 60)

    lock_fd = open(LOCK_FILE, 'w')
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except IOError:
        log("Already running, exiting")
        return

    sent_conn = init_sent_db()
    state_conn = init_state_db()

    # Determine time window
    since_dt = get_last_check_time(state_conn)
    until_dt = datetime.now(timezone.utc)
    window_min = (until_dt - since_dt).total_seconds() / 60

    log("Time window: {:.0f} min ({} to {})".format(
        window_min, since_dt.strftime('%H:%M'), until_dt.strftime('%H:%M UTC')))

    # Stage 1: Fetch
    log("Stage 1: Fetching tweets via Advanced Search...")
    raw_tweets = fetch_tweets_advanced_search(since_dt, until_dt)

    set_last_check_time(state_conn, until_dt)

    if not raw_tweets:
        log("No new tweets in window")
        state_conn.close()
        sent_conn.close()
        return

    # Parse and dedup
    records = []
    skipped = 0
    for raw in raw_tweets:
        rec = parse_tweet(raw)
        if is_already_sent(sent_conn, rec['id']):
            skipped += 1
            continue
        records.append(rec)

    log("Parsed: {} new, {} already sent".format(len(records), skipped))

    if not records:
        log("All tweets already processed")
        state_conn.close()
        sent_conn.close()
        return

    # Stage 2: Claude enrichment
    log("Stage 2: AI enrichment ({} tweets)...".format(len(records)))
    records = quick_enrich_batch(records)
    scored = sum(1 for r in records if r.get('status') != 'pending')
    junked = sum(1 for r in records if r.get('is_junk'))
    log("Scored: {}, Junked: {}".format(scored, junked))

    # Stage 3: Vectorize
    log("Stage 3: Vectorizing ({} tweets)...".format(len(records)))
    records = vectorize_batch(records)

    # Stage 4: Send to R6G
    log("Stage 4: Sending to R6G...")
    inserted = send_to_r6g(records)

    for rec in records:
        mark_sent(sent_conn, rec['id'], rec.get('username', ''))

    state_conn.close()
    sent_conn.close()

    log("")
    log("=" * 60)
    log("SUMMARY: Window={:.0f}min Fetched={} New={} Scored={} Junked={} Inserted={}".format(
        window_min, len(raw_tweets), len(records), scored, junked, inserted))
    log("=" * 60)


if __name__ == '__main__':
    main()
