import re
import subprocess

from conftest import REPO, write_stub

DOCS = REPO / "docs/src"


def test_life_secrets_recreate_uses_the_break_glass_item(tmp_path, stub_env):
    """The recreate command must read the Bitwarden item that the break-glass page creates."""
    break_glass = (DOCS / "servers/identity-break-glass.md").read_text()
    frappe_item = re.search(r'\{type: 1, name: "([^"]+)"', break_glass).group(1)
    blocks = re.findall(r"```bash\n(.*?)```", (DOCS / "bitwarden.md").read_text(), re.S)
    (recreate,) = [b for b in blocks if "create secret generic life-secrets" in b]

    bindir, env = stub_env
    write_stub(
        bindir,
        "bw",
        '''case "$3" in
  "$FRAPPE_ITEM") echo frappe-pw ;;
  'life/life-secrets db-root-password') echo db-pw ;;
  *) echo "Not found: $3" >&2; exit 1 ;;
esac
''',
    )
    write_stub(
        bindir,
        "kubectl",
        '''for arg in "$@"; do
  case "$arg" in
    --from-file=*) v=${arg#--from-file=}; echo "${v%%=*}=$(cat "${v#*=}")" ;;
    apply) cat > "$APPLIED" ;;
  esac
done
''',
    )
    applied = tmp_path / "applied"
    env.update(FRAPPE_ITEM=frappe_item, APPLIED=str(applied))
    result = subprocess.run(["bash", "-c", recreate], env=env, text=True, capture_output=True)

    assert result.returncode == 0, result.stderr
    assert applied.read_text().splitlines() == ["db-root-password=db-pw", "admin-password=frappe-pw"]
