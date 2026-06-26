#!/usr/bin/env python3
"""
Macro Relevance Ranker v2 - Improved scoring for US/Global Macro relevance
"""

import sqlite3
import os
import re
import anthropic
from datetime import datetime

DB_PATH = "/home/ubuntu/scrapers/data/news_feed.db"

def load_api_key(key_name):
    try:
        with open("/home/ubuntu/scrapers/api_vault.env", "r") as f:
            content = f.read()
        match = re.search(rf"^{key_name}=(.+)$", content, re.MULTILINE)
        if match:
            return match.group(1).strip()
    except:
        pass
    return None

ANTHROPIC_API_KEY = load_api_key("ANTHROPIC_API_KEY")
client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

RANKING_PROMPT = """Rate this news headline 0-10 for MACRO/MARKET RELEVANCE to investors.

SCORE 10: Federal Reserve, FOMC, Fed Chair, US monetary policy, interest rate decisions
SCORE 9-10: Trump economic policy, Treasury Secretary (Bessent), US fiscal policy, tariffs, trade war
SCORE 8-9: US economic data (GDP, CPI, jobs, inflation, consumer), central bank policy (ECB, BOJ, BOE)
SCORE 7-8: Stock market crashes/bubbles, major index moves (S&P, Nasdaq), market sentiment shifts
SCORE 7-8: Famous macro investors/analysts (Grantham, Druckenmiller, Dalio, Currie, El-Erian)
SCORE 7-8: Commodities supercycle, oil/gold/metals price moves, currency moves (dollar, yen)
SCORE 6-7: Major tech earnings WHEN market-moving (Microsoft, Apple billions lost/gained)
SCORE 6-7: Emerging market crises, China economy, global growth concerns
SCORE 5-6: Sector rotation, bond markets, yield curve, credit spreads
SCORE 4-5: Individual company earnings (not market-moving), sector-specific news
SCORE 2-3: M&A deals, PE/VC news, company-specific announcements
SCORE 0-1: Entertainment, sports, lifestyle, local crime, weather, celebrity

Headline: {headline}

Respond with ONLY a single number 0-10."""

def rank_headline(headline):
    try:
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=10,
            messages=[{"role": "user", "content": RANKING_PROMPT.format(headline=headline)}]
        )
        score_text = response.content[0].text.strip()
        match = re.search(r'(\d+)', score_text)
        if match:
            return min(10, max(0, int(match.group(1))))
        return None
    except Exception as e:
        print(f"  Error: {e}")
        return None

def rank_articles(limit=100, force_rerank=False):
    """Rank articles - optionally re-rank all"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    if force_rerank:
        c.execute("""SELECT id, headline, source FROM news_feed 
                     WHERE headline IS NOT NULL AND headline != '' 
                     ORDER BY email_date_utc3 DESC LIMIT ?""", (limit,))
    else:
        c.execute("""SELECT id, headline, source FROM news_feed 
                     WHERE macro_score IS NULL AND headline IS NOT NULL AND headline != ''
                     ORDER BY email_date_utc3 DESC LIMIT ?""", (limit,))
    
    articles = c.fetchall()
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Ranking {len(articles)} articles")
    
    scored = 0
    for i, (article_id, headline, source) in enumerate(articles):
        score = rank_headline(headline)
        if score is not None:
            c.execute("UPDATE news_feed SET macro_score = ? WHERE id = ?", (score, article_id))
            scored += 1
            if (i + 1) % 10 == 0:
                conn.commit()
                print(f"  [{i+1}/{len(articles)}] {scored} scored")
    
    conn.commit()
    conn.close()
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Done! {scored} articles scored")

if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    force = "--force" in sys.argv or "-f" in sys.argv
    rank_articles(limit, force)
