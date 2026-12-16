import pytest

from cella.core.input_policy import POLICY_PATH, approval_reason, load_policy


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ("pwd && sudo --user root env FLAG=1 /usr/bin/rm file\n", "rm"),
        ("git -C /repo reset --hard\n", "git reset"),
        ("git clean -fd\n", "git clean"),
        ("git push --delete origin feature", "git push"),
        ("git push -o -n --force-with-lease=main:abc origin main", "git push --force-with-lease"),
        ("cat <<EOF\nnotes\nEOF\nrm file\n", "rm"),
        ("cat <<'EOF'\nrm file\nEOF\n", None),
        ("git push -o --force origin main", None),
        ("git push --dry-run --force\n", None),
        ("git clean -fn", None),
        ("git push origin +main:main", "git push +*"),
    ],
)
def test_command_approval(payload, reason, input_policy):
    result = approval_reason(payload, input_policy)
    if reason is None:
        assert result is None
    else:
        assert result is not None and reason in result


def test_custom_command_lists(tmp_path):
    path = tmp_path / "policy.toml"
    lists = 'blacklist = ["custom-clean", "env"]\nwhitelist = ["ls", "rg", "git", "custom-clean"]\n'
    path.write_text(lists, encoding="utf-8")
    blacklist = load_policy(path)
    assert approval_reason("custom-clean", blacklist)
    assert approval_reason("env ls", blacklist)
    assert approval_reason("ls", blacklist) is None
    assert approval_reason("rm file", blacklist) is None

    path.write_text('mode = "whitelist"\n' + lists, encoding="utf-8")
    whitelist = load_policy(path)
    assert approval_reason("ls | rg file", whitelist) is None
    assert approval_reason("ls && pwd", whitelist)
    assert approval_reason("custom-clean", whitelist)
    assert approval_reason("git reset --hard", whitelist) is None
    assert approval_reason('ls "$(pwd)"', whitelist)
    assert approval_reason("./ls", whitelist)


def test_default_policy_loads():
    assert load_policy().path == POLICY_PATH.resolve()


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('blacklist = []\nwhitelist = ["ls -l"]\n', "command names"),
        ('blacklist = ["demo !operand"]\n', "flag exclusions"),
    ],
)
def test_invalid_policy_does_not_fall_back_to_defaults(tmp_path, contents, message):
    path = tmp_path / "policy.toml"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_policy(path)
