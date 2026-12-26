"""Read-only inspection of stored attempts. No publish, refresh, rebind or store writes.

Run only in the verified service environment:
    python threads_diagnostics.py 2026-12-19 2026-12-26
The date interval is half-open and uses Asia/Yekaterinburg.
Only IDs, states, timestamps and numeric provider errors leave the process.
"""
import asyncio
import json
import os
import sys
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from redis.asyncio import Redis

from threads_client import ThreadsAPI, safe_diagnostic
from threads_store import ThreadsStore


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).split())


async def inspect_attempts(store, api, user_id, start, end):
    await api.identity(user_id)
    records, offset = [], 0
    while True:
        page = await store.list(offset)
        records.extend(page['data'])
        offset = page['next_offset']
        if offset is None:
            break
    attempts = [r for r in records if r.get('status') == 'needs_review'
                and r.get('account') == 'astro_orbi' and r.get('user_id') == user_id
                and start <= r['publish_at_ts'] < end and not r.get('reply_target')]
    posts, after, seen = [], '', set()
    while True:
        page = await api.posts(after)
        posts.extend(page['data'])
        cursor = page.get('after')
        # Stop only once the entire relevant time interval was scanned.
        before_start = page['data'] and min(datetime.fromisoformat(
            p['timestamp'].replace('Z', '+00:00')).timestamp() for p in page['data']) < start
        if not cursor or before_start:
            break
        if cursor in seen:
            raise ValueError('Repeated pagination cursor')
        seen.add(cursor)
        after = cursor
    results = []
    for r in sorted(attempts, key=lambda x: x['publish_at_ts']):
        result = {k: r.get(k) for k in ('id', 'publish_at', 'container_id', 'post_id')}
        result['profile_matches'] = [{k: p.get(k) for k in ('id', 'timestamp', 'permalink')}
            for p in posts if p.get('username', '').casefold() == 'astro_orbi'
            and normalized(p.get('text', '')) == normalized(r['text'])
            and start <= datetime.fromisoformat(p['timestamp'].replace('Z', '+00:00')).timestamp()]
        if r.get('container_id'):
            try:
                result['container_status'] = await api.container_status(r['container_id'])
            except Exception as exc:
                result['container_error'] = safe_diagnostic(exc)
        results.append(result)
    return results


async def main():
    tz = ZoneInfo('Asia/Yekaterinburg')
    start, end = [datetime.fromisoformat(s).replace(tzinfo=tz).timestamp() for s in sys.argv[1:3]]
    url = os.environ.get('THREADS_REDIS_URL') or os.environ['OAUTH_REDIS_URL']
    redis = Redis.from_url(url, decode_responses=True, socket_connect_timeout=5,
                           socket_timeout=5, max_connections=2)
    try:
        store = ThreadsStore(redis, os.environ['FASTMCP_SERVER_AUTH_OAUTH_PROXY_JWT_SIGNING_KEY'])
        auth = await store.get('auth')
        result = await inspect_attempts(store, ThreadsAPI(auth['token']), auth['user_id'], start, end)
        print(json.dumps({'account': 'astro_orbi', 'attempts': result}, ensure_ascii=False))
    finally:
        await redis.aclose()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        print(json.dumps({'inspection_error': safe_diagnostic(exc)}))
        sys.exit(1)
