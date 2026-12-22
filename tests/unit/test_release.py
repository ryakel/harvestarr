import pytest
import release
from release import Change, following, notes, parse, read


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("feat: add x", ("feat", None, None)),
        ("fix(deps): bump yt-dlp from 1 to 2\n\nLong text", ("fix", "deps", None)),
        ("build(deps-dev): bump ruff", ("build", "deps-dev", None)),
        ("feat(api)!: drop v1", ("feat", "api", "drop v1")),
        (
            "fix: y\n\nBREAKING CHANGE: the port\nis different\n\nMore",
            ("fix", None, "the port is different"),
        ),
    ],
)
def test_reading_a_message(message, expected):
    change = read(message)
    assert (change.type, change.scope, change.breaking) == expected


@pytest.mark.parametrize(
    "message",
    ["Add x", "feature: x", "feat:x", "feat: ", "Feat: x", "feat (api): x", "wip", "", "chore: x"],
)
def test_other_messages_are_refused(message):
    assert read(message) is None


def changes(*messages):
    return [read(message, "0123456789") for message in messages]


@pytest.mark.parametrize(
    ("last", "messages", "expected"),
    [
        (None, [], (0, 1, 0)),
        ((0, 1, 0), ["fix: a", "docs: b"], (0, 1, 1)),
        ((0, 1, 9), ["fix: a", "feat: b"], (0, 2, 0)),
        ((0, 2, 3), ["feat!: a"], (0, 3, 0)),
        ((1, 2, 3), ["fix!: a"], (2, 0, 0)),
        ((1, 2, 3), ["perf: a"], (1, 2, 4)),
        ((1, 2, 3), ["docs: a", "ci: b", "build(deps-dev): c"], None),
        ((1, 2, 3), [], None),
    ],
)
def test_the_next_version(last, messages, expected):
    assert following(last, changes(*messages)) == expected


def test_notes_list_what_matters_to_users():
    text = notes((0, 1, 0), changes("feat(streams): a", "fix!: b", "docs: c"))
    assert text == (
        "### Breaking Changes\n\n- b (0123456)\n\n"
        "### Features\n\n- **streams:** a (0123456)\n\n"
        "### Bug Fixes\n\n- b (0123456)\n"
    )
    assert notes(None, [Change("feat", None, "a", None)]) == "The first release.\n"


@pytest.mark.parametrize("text", ["1.2", "1.2.3.4", "1.2.3-rc1", "01.2.3", "1.2.3; rm", ""])
def test_other_versions_are_refused(text):
    with pytest.raises(ValueError, match="not a version"):
        parse(text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "PR_TITLE"):
        monkeypatch.delenv(name, raising=False)
    release.git("init", "-q", "-b", "main")
    release.git("config", "user.name", "Test")
    release.git("config", "user.email", "test@example.com")
    release.git("config", "commit.gpgsign", "false")
    release.git("config", "tag.gpgsign", "false")

    def commit(message):
        release.git("commit", "-q", "--allow-empty", "-m", message)

    commit("Start")
    return commit


def test_planning_in_a_repository(repo, tmp_path, monkeypatch, capsys):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert release.plan("") == 0
    release.git("tag", "v0.9.0")
    repo("feat: a")
    release.git("tag", "v0.10.0")  # newer than 0.9, though it sorts before it as text
    release.git("tag", "vnext")
    repo("fix: b")
    assert release.plan("") == 0
    assert release.plan("1.0.0") == 0
    assert release.plan("0.10.0") == 1
    assert output.read_text().split() == [
        "version=0.1.0",
        "minor=0.1",
        "version=0.10.1",
        "minor=0.10",
        "version=1.0.0",
        "minor=1.0",
    ]
    assert "a (" not in (tmp_path / "release-notes.md").read_text()
    repo("docs: c")
    release.git("tag", "v0.10.1")
    capsys.readouterr()
    assert release.plan("") == 0
    assert "Nothing to release" in capsys.readouterr().out


def test_checking_a_branch(repo, monkeypatch, capsys):
    release.git("checkout", "-q", "-b", "topic")
    repo("feat: a")
    assert release.check("main", "topic") == 0
    monkeypatch.setenv("PR_TITLE", "Add a")
    assert release.check("main", "topic") == 1
    monkeypatch.setenv("PR_TITLE", "feat: a")
    repo("Oops")
    assert release.check("main", "topic") == 1
    assert "Oops" in capsys.readouterr().out
