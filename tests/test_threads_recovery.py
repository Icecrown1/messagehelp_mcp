import asyncio
import time
import logging

import httpx
import pytest

from threads_client import ThreadsAPI, ThreadsError, safe_diagnostic
from test_threads import FakeAPI, queue, queued


@pytest.mark.asyncio
async def test_refresh_uses_documented_parameters_and_redacts_http_logs(caplog):
    caplog.set_level(logging.INFO, logger='httpx')
    paths = []

    def handler(request):
        paths.append(request.url.path)
        assert request.headers['Authorization'] == 'Bearer test-secret-only'
        if request.url.path == '/refresh_access_token':
            assert request.url.host == 'graph.threads.com'
            assert request.url.params['grant_type'] == 'th_refresh_token'
            assert request.url.params['access_token'] == 'test-secret-only'
            return httpx.Response(200, json={'access_token': 'rotated-test-only',
                                           'expires_in': 5184000})
        if request.url.path == '/v1.0/me':
            assert request.url.host == 'graph.threads.net'
            assert 'test-secret-only' not in str(request.url)
            return httpx.Response(200, json={'id': '1234', 'username': 'astro_orbi'})
        return httpx.Response(404, json={'error': {'code': 100}})

    api = ThreadsAPI('test-secret-only', transport=httpx.MockTransport(handler))
    assert (await api.refresh())['expires_in'] == 5184000
    await api.identity()
    assert paths == ['/refresh_access_token', '/v1.0/me']
    assert 'test-secret-only' not in caplog.text
    assert 'rotated-test-only' not in caplog.text
    assert 'credential URL withheld' in caplog.text


@pytest.mark.asyncio
async def test_provider_errors_expose_only_numeric_diagnostics():
    api = ThreadsAPI('test-secret-only', transport=httpx.MockTransport(lambda request:
        httpx.Response(400, json={'error': {'code': 190, 'error_subcode': 463,
            'message': 'test-secret-only private content', 'fbtrace_id': 'secret-url'}})))
    with pytest.raises(ThreadsError) as caught:
        await api.refresh()
    assert safe_diagnostic(caught.value) == {
        'kind': 'threads_api', 'http_status': 400, 'code': 190, 'subcode': 463}
    assert 'test-secret-only' not in str(caught.value)
    assert safe_diagnostic(ThreadsError('secret', code='secret', subcode=True)) == {'kind': 'threads_api'}
    assert safe_diagnostic(RuntimeError('secret')) == {'kind': 'internal'}


@pytest.mark.asyncio
async def test_original_post_waits_for_ready_container(queue, monkeypatch):
    module, calls = queue
    states = iter(['IN_PROGRESS', 'FINISHED'])

    async def status(self, container_id):
        state = next(states)
        calls.append(('status', state))
        return state

    async def sleep(seconds):
        calls.append(('sleep', seconds))

    monkeypatch.setattr(FakeAPI, 'container_status', status)
    monkeypatch.setattr(asyncio, 'sleep', sleep)
    draft = await queued(module)
    monkeypatch.setattr(time, 'time', lambda: draft['publish_at_ts'] + 2)
    await module.run_due()
    assert (await module.get_draft(draft['id']))['status'] == 'published'
    assert calls.index(('status', 'FINISHED')) < calls.index(('publish', '5678', '1234'))
    assert ('sleep', 4) in calls


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['ERROR', 'EXPIRED', 'PUBLISHED'])
async def test_terminal_or_already_published_container_is_never_republished(queue, monkeypatch, state):
    module, calls = queue

    async def status(self, container_id):
        return state

    monkeypatch.setattr(FakeAPI, 'container_status', status)
    draft = await queued(module)
    monkeypatch.setattr(time, 'time', lambda: draft['publish_at_ts'] + 2)
    await module.run_due()
    await module.run_due()
    result = await module.get_draft(draft['id'])
    assert result['status'] == 'needs_review'
    assert result['container_id'] == '5678'
    assert result['failure_diagnostic']['stage'] == 'wait_container'
    assert not any(c[0] == 'publish' for c in calls)
