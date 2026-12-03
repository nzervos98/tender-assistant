from app.config import get_settings
from app.main import _LOGIN_FAILURES, _login_is_rate_limited, _record_login_failure, csrf_token
from app.services.auth import verify_csrf_token
from pathlib import Path
import shutil
import subprocess
import pytest


def test_multiple_job_storage_preserves_unrelated_jobs_and_migrates_legacy():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is needed for the browser-storage regression test')
    template = Path('app/templates/base.html').read_text(encoding='utf-8')
    functions = template[template.index('  function loadStoredJob()'):template.index('  function recordFromBox(box)')]
    script = """
const assert = require('node:assert/strict');
const storageKey = 'userA';
const values = new Map();
const window = { localStorage: {
 getItem: key => values.get(key) || null,
 setItem: (key, value) => values.set(key, value),
 removeItem: key => values.delete(key)
}};
""" + functions + """
values.set(storageKey, JSON.stringify({id:'first',streamUrl:'/first'}));
storeJob({id:'second',streamUrl:'/second'});
assert.equal(loadStoredJobs().length, 2);
clearStoredJob('first');
storeJob({id:'continuation',streamUrl:'/continuation'});
assert.deepEqual(loadStoredJobs().map(item => item.id), ['second','continuation']);
clearStoredJob('continuation');
assert.equal(loadStoredJobs()[0].id, 'second');
"""
    subprocess.run([node, '-e', script], check=True, capture_output=True, text=True)


def test_dynamic_post_forms_keep_csrf_protection():
    template = Path('app/templates/base.html').read_text(encoding='utf-8')
    assert 'function protectForm(form)' in template
    assert "document.addEventListener('submit'" in template
    assert '}, true);' in template
    assert 'new MutationObserver' in template
    assert "node.querySelectorAll('form').forEach(protectForm)" in template


def test_restored_job_does_not_redirect_to_previous_profile():
    template = Path('app/templates/base.html').read_text(encoding='utf-8')
    assert template.count('if (completeUrl && !restored)') == 2


class _Client:
    host = '127.0.0.1'


class _Request:
    client = _Client()


def test_csrf_token_is_signed(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    request = type('Req', (), {'cookies': {}, 'state': type('State', (), {})()})()
    token = csrf_token({'request': request})

    assert verify_csrf_token(token, 'dev-session-secret-change-me')
    get_settings.cache_clear()


def test_login_rate_limit_blocks_after_configured_failures(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LOGIN_RATE_LIMIT_ATTEMPTS', '5')
    monkeypatch.setenv('LOGIN_RATE_LIMIT_WINDOW_SECONDS', '300')
    get_settings.cache_clear()
    request = _Request()
    _LOGIN_FAILURES.clear()

    for _ in range(5):
        assert not _login_is_rate_limited(request, 'demo')
        _record_login_failure(request, 'demo')

    assert _login_is_rate_limited(request, 'demo')
    _LOGIN_FAILURES.clear()
    get_settings.cache_clear()
