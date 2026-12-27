import subprocess

import pytest

from scripts.guard import check_git, inspect_file


@pytest.mark.parametrize("name", ["tests/x.py", "docs/example.md", "examples/bolt.csv"])
def test_allowed(name):
    inspect_file(name, b'value = "# unit"\n')


@pytest.mark.parametrize(
    "name",
    [
        "web/.env",
        "tests/real.csv",
        "docs/tests.dt",
        "src/key.pem",
        "docs/price.xlsx",
        "web/node_modules/file.js",
    ],
)
def test_private_file(name):
    with pytest.raises(ValueError):
        inspect_file(name, b"x")


def test_machine_path():
    with pytest.raises(ValueError):
        inspect_file("docs/book.md", b"/U" + b"sers/example/secrets")


def test_forced_add_and_old_commit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    (tmp_path / "README.md").write_text("ghp_" + "Z" * 36)
    subprocess.run(["git", "add", "README.md"], check=True)
    with pytest.raises(ValueError, match="секрет"):
        check_git(False)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "fixture"],
        check=True,
    )
    (tmp_path / "README.md").write_text("safe")
    subprocess.run(["git", "add", "README.md"], check=True)
    assert check_git(False) == 1
    with pytest.raises(ValueError, match="секрет"):
        check_git(True)


@pytest.mark.parametrize("code", [b"x = 1  # comment", b'def test():\n    """notes"""'])
def test_comment(code):
    with pytest.raises(ValueError):
        inspect_file("tests/a.py", code)


def test_owner_only():
    from scripts.guard import authorship

    principal = "Project <project@example.test>"
    outsider = "Second <second@example.test>"
    authorship(principal, principal, "Заголовок", principal)
    for author, committer, message in [
        (outsider, principal, ""),
        (principal, outsider, ""),
        (principal, principal, "Заголовок\n\nCo-Authored-By: " + outsider),
    ]:
        with pytest.raises(ValueError, match="владельца"):
            authorship(author, committer, message, principal)
