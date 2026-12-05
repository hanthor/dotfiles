import json
import subprocess

import pytest

from conftest import REPO, write_stub

SEARCH = REPO / "roles/pi/files/skills/tavily-search/scripts/search.sh"

# Fake curl: record argv and the request body, then answer with CURL_REPLY.
CURL = r'''
printf "%s\n" "$@" > "$CURL_ARGS"
while [ $# -gt 0 ]; do
  if [ "$1" = "-d" ]; then printf "%s" "$2" > "$CURL_BODY"; fi
  shift
done
printf "%s" "$CURL_REPLY"
'''


def run_search(env, *args):
    return subprocess.run(["bash", str(SEARCH), *args], env=env,
                          capture_output=True, text=True, timeout=30)


def setup(stub_env, tmp_path, reply):
    bindir, env = stub_env
    write_stub(bindir, "curl", CURL)
    env.update(TAVILY_API_KEY="tvly-key", CURL_REPLY=reply,
               CURL_ARGS=str(tmp_path / "args"), CURL_BODY=str(tmp_path / "body"))
    return env


def test_missing_api_key_fails_before_any_request(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, "{}")
    del env["TAVILY_API_KEY"]
    r = run_search(env, "q")
    assert r.returncode != 0
    assert "TAVILY_API_KEY not set" in r.stderr
    assert not (tmp_path / "args").exists()


def test_no_arguments_prints_usage(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, "{}")
    r = run_search(env)
    assert r.returncode == 1
    assert "Usage:" in r.stdout
    assert not (tmp_path / "args").exists()


def test_unknown_flag_prints_usage(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, "{}")
    r = run_search(env, "q", "--bogus")
    assert r.returncode == 1
    assert "Usage:" in r.stdout
    assert not (tmp_path / "args").exists()


def test_defaults_are_sent_in_request_body(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, '{"results": []}')
    r = run_search(env, "rust async")
    assert r.returncode == 0
    body = json.loads((tmp_path / "body").read_text())
    assert body == {"api_key": "tvly-key", "query": "rust async",
                    "max_results": 5, "search_depth": "basic"}
    args = (tmp_path / "args").read_text().splitlines()
    assert "https://api.tavily.com/search" in args


def test_max_and_depth_flags_override_defaults(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, '{"results": []}')
    r = run_search(env, "q", "--max", "12", "--depth", "advanced")
    assert r.returncode == 0
    body = json.loads((tmp_path / "body").read_text())
    assert body["max_results"] == 12
    assert body["search_depth"] == "advanced"


def test_query_with_quotes_stays_one_json_string(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, '{"results": []}')
    query = 'say "hi" $HOME \\ done'
    r = run_search(env, query)
    assert r.returncode == 0
    assert json.loads((tmp_path / "body").read_text())["query"] == query


def test_results_are_projected_and_content_truncated(stub_env, tmp_path):
    reply = json.dumps({"results": [
        {"title": "T1", "url": "https://a.example", "content": "x" * 500,
         "score": 0.9},
        {"title": "T2", "url": "https://b.example", "content": "short"},
    ]})
    env = setup(stub_env, tmp_path, reply)
    r = run_search(env, "q")
    assert r.returncode == 0
    dec = json.JSONDecoder()
    out, pos = [], 0
    text = r.stdout
    while pos < len(text):
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        obj, pos = dec.raw_decode(text, pos)
        out.append(obj)
    assert out == [
        {"title": "T1", "url": "https://a.example", "content": "x" * 200},
        {"title": "T2", "url": "https://b.example", "content": "short"},
    ]


# A non-numeric --max makes the jq body build fail inside $(...), which does not
# trip set -e/pipefail, so curl POSTs an empty body and the script exits 0.
# strict: the fixer removes this mark when the script validates --max.
@pytest.mark.xfail(strict=True, reason="bad --max sends an empty request and exits 0")
def test_non_numeric_max_is_rejected_without_request(stub_env, tmp_path):
    env = setup(stub_env, tmp_path, '{"results": []}')
    r = run_search(env, "q", "--max", "lots")
    assert r.returncode != 0
    assert not (tmp_path / "body").exists()
