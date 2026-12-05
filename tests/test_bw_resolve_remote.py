import subprocess

import pytest

from conftest import REPO, write_stub

# Local fake bw: serves vault lookups for the API key and the master password
# from $STUB_API_ID / $STUB_API_SECRET / $STUB_MASTER (a missing one is
# "not found"), and fails `unlock --raw` so bw-unlock.sh only succeeds through
# a BW_SESSION in the environment.
BW_STUB = r'''
case "$1 $2 $3" in
  "get username bw-api-key") [ -n "${STUB_API_ID:-}" ] && printf '%s' "$STUB_API_ID" ;;
  "get password bw-api-key") [ -n "${STUB_API_SECRET:-}" ] && printf '%s' "$STUB_API_SECRET" ;;
  "get password James Bitwarden") [ -n "${STUB_MASTER:-}" ] && printf '%s' "$STUB_MASTER" ;;
  "status  "*|"status "*) printf '{"status":"locked"}\n' ;;
  *) exit 1 ;;
esac
'''

# Fake ssh: the remote command is the last argument. Argv goes to $STUB_LOG
# and stdin to $STUB_DIR/<step>.stdin, so tests can tell what travelled where.
SSH_STUB = r'''
echo "$*" >> "$STUB_LOG"
cmd="${@: -1}"
stdin=$(cat)
case "$cmd" in
  *"bw status"*) printf '%s\n' "${STUB_REMOTE_STATUS:-}" ;;
  *"bw login --apikey"*) printf '%s' "$stdin" > "$STUB_DIR/login.stdin"; echo "bw: logged in" ;;
  *"--passwordenv"*) printf '%s' "$stdin" > "$STUB_DIR/unlock.stdin"; printf '%s\r\n' "${STUB_REMOTE_SESSION:-}" ;;
  *"bw unlock --raw"*) printf '%s\r\n' "${STUB_TTY_SESSION:-}" ;;
  *) exit 99 ;;
esac
'''


@pytest.fixture
def remote(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "bw", BW_STUB)
    write_stub(bindir, "ssh", SSH_STUB)
    log = tmp_path / "ssh.log"
    log.touch()
    env.update(STUB_LOG=str(log), STUB_DIR=str(tmp_path), STUB_REMOTE_STATUS='{"status":"locked"}',
               BW_SESSION="local-session", BW_SESSION_CACHE=str(tmp_path / "bw_session"))
    return env, tmp_path, log


def resolve(env, *args):
    return subprocess.run(["bash", str(REPO / "scripts" / "bw-resolve.sh"), *args], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)


def test_remote_requires_a_host(remote):
    env, _, log = remote
    r = resolve(env, "remote")
    assert (r.returncode, r.stdout) == (1, "")
    assert "requires a hostname" in r.stderr
    assert log.read_text() == ""


def test_unknown_mode_is_rejected(remote):
    env, _, _ = remote
    r = resolve(env, "sideways")
    assert (r.returncode, r.stdout) == (1, "")
    assert "Unknown mode: sideways" in r.stderr


def test_locked_remote_unlocks_with_master_password_over_stdin(remote):
    env, tmp, log = remote
    env.update(STUB_MASTER="m@ster pass", STUB_REMOTE_SESSION="remote-session")
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "remote-session")  # CR/LF from ssh stripped, no export prefix
    assert (tmp / "unlock.stdin").read_text() == "m@ster pass"
    assert "m@ster pass" not in log.read_text()  # never on a command line (ps on the target)
    assert "ssh -t" not in log.read_text()  # no interactive fallback needed
    assert not (tmp / "login.stdin").exists()  # locked, not unauthenticated: no API-key login


def test_missing_master_password_falls_back_to_interactive_unlock(remote):
    env, tmp, log = remote
    env.update(STUB_TTY_SESSION="typed-session")
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "typed-session")
    assert not (tmp / "unlock.stdin").exists()
    assert "-t kerala" in log.read_text()
    assert "enter master password" in r.stderr


def test_empty_noninteractive_unlock_falls_back_to_interactive(remote):
    env, tmp, log = remote
    env.update(STUB_MASTER="pw", STUB_REMOTE_SESSION="", STUB_TTY_SESSION="typed-session")
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "typed-session")
    assert (tmp / "unlock.stdin").read_text() == "pw"  # the non-interactive attempt did happen


def test_no_local_session_skips_vault_lookups_and_prompts_remotely(remote):
    env, tmp, log = remote
    env.pop("BW_SESSION")  # bw-unlock.sh now has nothing: no env, no cache, `unlock --raw` fails
    env.update(STUB_MASTER="pw", STUB_TTY_SESSION="typed-session")
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "typed-session")
    assert not (tmp / "unlock.stdin").exists()


def test_unlock_failure_everywhere_exits_1_with_no_stdout(remote):
    env, _, _ = remote
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (1, "")
    assert "Could not unlock BW on kerala" in r.stderr


def test_unauthenticated_remote_logs_in_with_api_key_over_stdin(remote):
    env, tmp, log = remote
    env.update(STUB_REMOTE_STATUS='{"status":"unauthenticated"}', STUB_API_ID="user.id-1",
               STUB_API_SECRET="s3cr3t", STUB_MASTER="pw", STUB_REMOTE_SESSION="remote-session")
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "remote-session")  # login chatter must not reach stdout
    assert (tmp / "login.stdin").read_text() == "user.id-1\ns3cr3t"  # id and secret on separate lines
    assert "bw: logged in" in r.stderr
    logged = log.read_text()
    assert "user.id-1" not in logged and "s3cr3t" not in logged
    assert logged.index("bw login --apikey") < logged.index("--passwordenv")  # login first, then unlock


def test_unauthenticated_without_api_key_warns_and_skips_login(remote):
    env, tmp, _ = remote
    env.update(STUB_REMOTE_STATUS='{"status":"unauthenticated"}', STUB_API_ID="user.id-1",
               STUB_TTY_SESSION="typed-session")  # id without a secret is not usable
    r = resolve(env, "remote", "kerala")
    assert (r.returncode, r.stdout) == (0, "typed-session")
    assert "No 'bw-api-key' item" in r.stderr
    assert not (tmp / "login.stdin").exists()
