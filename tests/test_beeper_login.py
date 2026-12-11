import importlib.util
import io
import json
import urllib.error
from email.message import EmailMessage

import pytest

from conftest import REPO

SPEC = importlib.util.spec_from_file_location('beeper_login', REPO / 'units/beeper-login/beeper_login.py')
bl = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bl)


class Clock:
    """time.time/time.sleep pair where sleeping is what moves time forward."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(bl.time, 'time', c.time)
    monkeypatch.setattr(bl.time, 'sleep', c.sleep)
    return c


def raw_mail(subject='', plain=None, html=None):
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = 'no-reply@beeper.com'
    if plain is not None:
        msg.set_content(plain)
        if html is not None:
            msg.add_alternative(html, subtype='html')
    elif html is not None:
        msg.set_content(html, subtype='html')
    return msg.as_bytes()


# --- extract_code -----------------------------------------------------------

def test_extract_code_from_subject():
    assert bl.extract_code(raw_mail(subject='Your code is 123456')) == '123456'


def test_extract_code_from_plain_body():
    assert bl.extract_code(raw_mail(subject='Sign in', plain='Enter 654321 to continue')) == '654321'


def test_extract_code_from_html_only_body():
    assert bl.extract_code(raw_mail(subject='Sign in', html='<p>Code: <b>246810</b></p>')) == '246810'


def test_extract_code_prefers_subject_over_body():
    assert bl.extract_code(raw_mail(subject='111111', plain='222222')) == '111111'


def test_extract_code_none_when_no_six_digit_run():
    assert bl.extract_code(raw_mail(subject='Welcome', plain='Order 12345 and 1234567 shipped')) is None


def test_extract_code_none_for_empty_message():
    assert bl.extract_code(raw_mail()) is None


# --- api --------------------------------------------------------------------

class FakeResponse:
    def __init__(self, payload):
        self.buf = io.BytesIO(json.dumps(payload).encode())

    def __enter__(self):
        return self.buf

    def __exit__(self, *exc):
        return False


def test_api_get_sends_public_bearer_and_no_body(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout):
        seen.update(req=req, timeout=timeout)
        return FakeResponse({'state': 'ready'})

    monkeypatch.setattr(bl.urllib.request, 'urlopen', fake_urlopen)
    assert bl.api('GET', '/v1/app/setup') == {'state': 'ready'}
    req = seen['req']
    assert req.get_method() == 'GET'
    assert req.full_url == bl.BASE + '/v1/app/setup'
    assert req.data is None
    assert req.get_header('Authorization') == f'Bearer {bl.PUBLIC_TOKEN}'
    assert seen['timeout'] == 30


def test_api_post_serialises_body_and_uses_given_token(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout):
        seen['req'] = req
        return FakeResponse({'ok': True})

    monkeypatch.setattr(bl.urllib.request, 'urlopen', fake_urlopen)
    bl.api('POST', '/v1/app/setup/email', {'email': 'a@b.c'}, token='tok')
    req = seen['req']
    assert req.get_method() == 'POST'
    assert json.loads(req.data) == {'email': 'a@b.c'}
    assert req.get_header('Authorization') == 'Bearer tok'
    assert req.get_header('Content-type') == 'application/json'


def test_api_http_error_exits_with_truncated_detail(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, 'Unauthorized', {}, io.BytesIO(b'x' * 500))

    monkeypatch.setattr(bl.urllib.request, 'urlopen', fake_urlopen)
    with pytest.raises(SystemExit) as exc:
        bl.api('POST', '/v1/app/setup/response', {})
    message = str(exc.value.code)
    assert message.startswith('POST /v1/app/setup/response failed: HTTP 401 ')
    assert message.endswith('x' * 200)
    assert 'x' * 201 not in message


# --- wait_for_api -----------------------------------------------------------

def test_wait_for_api_retries_until_the_api_answers(monkeypatch, clock):
    answers = [OSError('refused'), OSError('refused'), {'state': 'needs-login'}]

    def fake_api(method, path, *a, **k):
        assert (method, path) == ('GET', '/v1/app/setup')
        item = answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(bl, 'api', fake_api)
    assert bl.wait_for_api(90) == {'state': 'needs-login'}
    assert clock.sleeps == [2, 2]


def test_wait_for_api_does_not_retry_an_http_error(monkeypatch, clock):
    calls = []

    def fake_api(*a, **k):
        calls.append(1)
        raise SystemExit('GET /v1/app/setup failed: HTTP 500 boom')

    monkeypatch.setattr(bl, 'api', fake_api)
    with pytest.raises(SystemExit, match='HTTP 500'):
        bl.wait_for_api(90)
    assert calls == [1]
    assert clock.sleeps == []


def test_wait_for_api_gives_up_after_the_timeout(monkeypatch, clock):
    def fake_api(*a, **k):
        raise OSError('refused')

    monkeypatch.setattr(bl, 'api', fake_api)
    with pytest.raises(SystemExit, match='did not come up'):
        bl.wait_for_api(5)
    assert sum(clock.sleeps) >= 5


# --- IMAP helpers -----------------------------------------------------------

class FakeImap:
    """Mailbox of {uid: raw message}; `late` messages appear after the first search."""

    def __init__(self, messages, late=None):
        self.messages = dict(messages)
        self.late = dict(late or {})
        self.searches = 0
        self.fetched = []
        self.noops = 0

    def noop(self):
        self.noops += 1

    def uid(self, command, *args):
        if command == 'search':
            assert args == (None, 'FROM', '"beeper"')
            self.searches += 1
            if self.searches > 1:
                self.messages.update(self.late)
                self.late = {}
            return 'OK', [' '.join(str(u) for u in sorted(self.messages)).encode()]
        assert command == 'fetch'
        uid, part = args
        assert part == '(BODY.PEEK[])'
        self.fetched.append(int(uid))
        return 'OK', [(b'hdr', self.messages[int(uid)])]


def test_newest_uid_is_the_highest_match():
    assert bl.newest_uid(FakeImap({3: b'', 9: b'', 7: b''})) == 9


def test_newest_uid_is_zero_for_an_empty_mailbox():
    assert bl.newest_uid(FakeImap({})) == 0


def test_wait_for_code_returns_code_from_the_newest_message(clock):
    m = FakeImap({1: raw_mail(subject='old 111111'), 2: raw_mail(subject='new 222222')})
    assert bl.wait_for_code(m, 0, 30) == '222222'
    assert m.fetched == [2]
    assert m.noops == 1


def test_wait_for_code_ignores_messages_at_or_below_the_baseline(clock):
    m = FakeImap({4: raw_mail(subject='stale 444444')}, late={5: raw_mail(subject='fresh 555555')})
    assert bl.wait_for_code(m, 4, 30) == '555555'
    assert 4 not in m.fetched
    assert clock.sleeps == [3]


def test_wait_for_code_skips_a_new_message_without_a_code(clock):
    m = FakeImap({6: raw_mail(subject='Welcome'), 7: raw_mail(subject='Update', plain='no digits')})
    m.late = {8: raw_mail(subject='Your code 888888')}
    assert bl.wait_for_code(m, 5, 30) == '888888'
    assert m.fetched[:2] == [7, 6]


def test_wait_for_code_times_out_when_nothing_new_arrives(clock):
    m = FakeImap({1: raw_mail(subject='old 111111')})
    with pytest.raises(SystemExit, match='no Beeper sign-in code'):
        bl.wait_for_code(m, 1, 10)
    assert m.fetched == []
    assert sum(clock.sleeps) >= 10


# --- main -------------------------------------------------------------------

EMAIL_ENV = {
    'BEEPER_EMAIL': 'user@example.com',
    'BEEPER_RECOVERY_KEY': 'RECOVERY-KEY-SECRET',
    'BEEPER_API_WAIT': '7',
    'BEEPER_CODE_WAIT': '11',
}


class Flow:
    """Scripted Beeper Desktop API plus a recording mailbox."""

    def __init__(self, monkeypatch, state='needs-login', start=None, done=None, recovery=None):
        self.calls = []
        self.waits = {}
        self.logged_out = False
        self.state = state
        self.start = start if start is not None else {'setupRequestID': 'rid1', 'signInMethods': ['email']}
        self.done = done if done is not None else {
            'matrix': {'accessToken': 'TOKEN'}, 'session': {'state': 'ready'}}
        self.recovery = recovery
        for key, value in EMAIL_ENV.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr(bl, 'api', self.api)
        monkeypatch.setattr(bl, 'wait_for_api', self.wait_for_api)
        monkeypatch.setattr(bl, 'mailbox', self.mailbox)
        monkeypatch.setattr(bl, 'newest_uid', lambda m: 41)
        monkeypatch.setattr(bl, 'wait_for_code', self.wait_for_code)

    def wait_for_api(self, timeout):
        self.waits['api'] = timeout
        return {'state': self.state}

    def mailbox(self):
        flow = self

        class Box:
            def logout(self):
                flow.logged_out = True

        return Box()

    def wait_for_code(self, m, after_uid, timeout):
        self.waits['code'] = (after_uid, timeout)
        return '135790'

    def api(self, method, path, body=None, token=bl.PUBLIC_TOKEN):
        self.calls.append((method, path, body, token))
        if path == '/v1/app/setup/start':
            return self.start
        if path == '/v1/app/setup/response':
            return self.done
        if path == '/v1/app/setup/verification/recovery-key':
            return self.recovery
        return {}


def test_main_already_signed_in_touches_nothing_else(monkeypatch, capsys):
    flow = Flow(monkeypatch, state='ready')
    assert bl.main() == 0
    assert 'ready: already signed in' in capsys.readouterr().out
    assert flow.calls == []
    assert flow.waits == {'api': 7}


@pytest.mark.parametrize('state', ['needs-recovery-key', 'needs-first-sync', 'weird'])
def test_main_signed_in_but_not_unlocked_exits_3_without_signing_in(monkeypatch, capsys, state):
    flow = Flow(monkeypatch, state=state)
    assert bl.main() == 3
    err = capsys.readouterr().err
    assert f'state {state}: signed in but not unlocked' in err
    assert flow.calls == []


def test_main_email_sign_in_that_lands_ready_skips_the_recovery_key(monkeypatch, capsys):
    flow = Flow(monkeypatch)
    assert bl.main() == 0
    assert capsys.readouterr().out.strip() == 'state: ready'
    assert flow.calls == [
        ('POST', '/v1/app/setup/start', None, bl.PUBLIC_TOKEN),
        ('POST', '/v1/app/setup/email', {'setupRequestID': 'rid1', 'email': 'user@example.com'}, bl.PUBLIC_TOKEN),
        ('POST', '/v1/app/setup/response', {'setupRequestID': 'rid1', 'response': '135790'}, bl.PUBLIC_TOKEN),
    ]
    assert flow.waits == {'api': 7, 'code': (41, 11)}
    assert flow.logged_out


def test_main_unlocks_with_the_recovery_key_using_the_session_token(monkeypatch, capsys):
    flow = Flow(
        monkeypatch,
        done={'matrix': {'accessToken': 'TOKEN'}, 'session': {'state': 'needs-recovery-key'}},
        recovery={'session': {'state': 'ready'}},
    )
    assert bl.main() == 0
    assert capsys.readouterr().out.strip() == 'state: ready'
    assert flow.calls[-1] == (
        'POST', '/v1/app/setup/verification/recovery-key', {'recoveryKey': 'RECOVERY-KEY-SECRET'}, 'TOKEN')


def test_main_needs_first_sync_is_success(monkeypatch, capsys):
    Flow(
        monkeypatch,
        done={'matrix': {'accessToken': 'TOKEN'}, 'session': {'state': 'needs-recovery-key'}},
        recovery={'session': {'state': 'needs-first-sync'}},
    )
    assert bl.main() == 0
    assert capsys.readouterr().out.strip() == 'state: needs-first-sync'


def test_main_unexpected_final_state_is_failure(monkeypatch, capsys):
    Flow(
        monkeypatch,
        done={'matrix': {'accessToken': 'TOKEN'}, 'session': {'state': 'needs-recovery-key'}},
        recovery={'session': {'state': 'broken'}},
    )
    assert bl.main() == 1
    assert capsys.readouterr().out.strip() == 'state: broken'


def test_main_refuses_when_email_sign_in_is_not_offered(monkeypatch):
    flow = Flow(monkeypatch, start={'setupRequestID': 'rid1', 'signInMethods': ['phone']})
    with pytest.raises(SystemExit, match="email sign-in not offered: \\['phone'\\]"):
        bl.main()
    assert [c[1] for c in flow.calls] == ['/v1/app/setup/start']
    assert 'code' not in flow.waits


def test_main_refuses_when_no_sign_in_methods_are_listed(monkeypatch):
    Flow(monkeypatch, start={'setupRequestID': 'rid1'})
    with pytest.raises(SystemExit, match='email sign-in not offered: None'):
        bl.main()


@pytest.mark.parametrize('done', [
    {'session': {'state': 'ready'}},
    {'matrix': None, 'session': {'state': 'ready'}},
    {'matrix': {}, 'session': {'state': 'ready'}},
])
def test_main_exits_when_sign_in_returns_no_token(monkeypatch, done):
    flow = Flow(monkeypatch, done=done)
    with pytest.raises(SystemExit, match='did not return a token'):
        bl.main()
    assert all('recovery-key' not in c[1] for c in flow.calls)


def test_main_never_prints_the_code_recovery_key_or_token(monkeypatch, capsys):
    Flow(
        monkeypatch,
        done={'matrix': {'accessToken': 'TOKEN'}, 'session': {'state': 'needs-recovery-key'}},
        recovery={'session': {'state': 'ready'}},
    )
    bl.main()
    out = capsys.readouterr()
    for secret in ('135790', 'RECOVERY-KEY-SECRET', 'TOKEN', 'user@example.com'):
        assert secret not in out.out + out.err


def test_main_uses_documented_default_waits(monkeypatch):
    flow = Flow(monkeypatch)
    monkeypatch.delenv('BEEPER_API_WAIT')
    monkeypatch.delenv('BEEPER_CODE_WAIT')
    bl.main()
    assert flow.waits == {'api': 90, 'code': (41, 120)}
