import pytest

from cella.core.input_policy import approval_reason


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ("pwd && sudo --user root env FLAG=1 /usr/bin/rm file\n", "rm"),
        ("git -C /repo reset --hard\n", "git reset"),
        ("git clean -fd\n", "git clean"),
        ("git push --delete origin feature", "git push"),
        ("git push -o -n --force-with-lease=main:abc origin main", "forced git push"),
        ("cat <<EOF\nnotes\nEOF\nrm file\n", "rm"),
        ("cat <<'EOF'\nrm file\nEOF\n", None),
        ("git push -o --force origin main", None),
        ("git push --dry-run --force\n", None),
    ],
)
def test_command_approval(payload, reason):
    result = approval_reason(payload)
    if reason is None:
        assert result is None
    else:
        assert result is not None and reason in result
