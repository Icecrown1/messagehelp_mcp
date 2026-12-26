import copy

import pytest

from threads_client import ThreadsError
from threads_diagnostics import inspect_attempts


@pytest.mark.asyncio
async def test_every_container_is_inspected_without_writes_or_secret_output():
    rows = [dict(id=str(n), account='astro_orbi', user_id='1234', status='needs_review',
                 publish_at_ts=101+n, publish_at='scheduled', container_id=str(n+100),
                 post_id=None, text=f'private content {n}') for n in range(13)]
    original = copy.deepcopy(rows)

    class Store:
        async def list(self, offset):
            return {'data': rows[offset:offset+5],
                    'next_offset': offset+5 if offset+5 < len(rows) else None}

    class API:
        seen = []

        async def identity(self, expected):
            assert expected == '1234'

        async def posts(self, after):
            if not after:
                return {'data': [{'id': '9012', 'username': 'astro_orbi',
                                 'timestamp': '1970-01-01T00:02:00+00:00',
                                 'text': 'private content 0', 'permalink': 'verified'}], 'after': 'next'}
            assert after == 'next'
            return {'data': [], 'after': None}

        async def container_status(self, cid):
            self.seen.append(cid)
            if cid == '112':
                raise ThreadsError('private token', http_status=400, code=100)
            return 'PUBLISHED' if cid == '100' else 'EXPIRED'

    api = API()
    result = await inspect_attempts(Store(), api, '1234', 100, 200)
    assert len(result) == len(api.seen) == 13
    assert result[0]['profile_matches'][0]['id'] == '9012'
    assert result[0]['container_status'] == 'PUBLISHED'
    assert result[-1]['container_error'] == {'kind': 'threads_api', 'http_status': 400, 'code': 100}
    assert not result[1]['profile_matches']
    assert 'private' not in repr(result)
    assert rows == original


@pytest.mark.asyncio
async def test_startup_audit_reads_existing_auth_and_exposes_only_safe_results(monkeypatch):
    import threads_diagnostics
    from threads_module import ThreadsModule

    calls = []

    class Store:
        async def get(self, record_id):
            calls.append(('get', record_id))
            return {'token': 'synthetic-private-token', 'user_id': '1234'}

    async def inspect(store, api, user_id, start, end):
        assert api == 'synthetic-private-token' and user_id == '1234'
        assert end - start == 7 * 86400
        calls.append(('inspect',))
        return [{'id': 'synthetic-id', 'container_status': 'EXPIRED'}]

    monkeypatch.setattr(threads_diagnostics, 'inspect_attempts', inspect)
    module = ThreadsModule(Store(), 'unused-seed', True, api_factory=lambda token: token)
    await module.inspect_recent_attempts()
    assert module.recovery_inspection['status'] == 'complete'
    assert module.recovery_inspection['attempts'][0]['container_status'] == 'EXPIRED'
    assert 'synthetic-private-token' not in repr(module.recovery_inspection)
    assert calls == [('get', 'auth'), ('inspect',)]
