"""`.env` is data, never shell: Compose quoting, existing variables win, and only missing keys are added."""

import stat

import pytest

from director.setup_cli.env_file import EnvFileError, add_missing_keys, merge_env, parse_env, read_env_file


@pytest.mark.parametrize("line, value", [
    ("K=plain", "plain"),
    ("K=  padded  ", "padded"),
    ("  K = spaced", "spaced"),
    ("export K=exported", "exported"),
    ("K=a=b", "a=b"),
    ("K=", ""),
    ("K=value # comment", "value"),
    ("K=value#not-a-comment", "value#not-a-comment"),
    ("K= # only a comment", ""),
    ("K=#hash", "#hash"),
    ('K="quoted # kept" # comment', "quoted # kept"),
    (r'K="say \"hi\"\n\\done"', 'say "hi"\n\\done'),
    (r"K='literal \n # kept'", r"literal \n # kept"),
    (r"K='Let\'s go'", "Let's go"),
    ("K=$HOME $(whoami) `id`", "$HOME $(whoami) `id`"),
    ('K="$HOME"', "$HOME"),
    ('K="export value"', "export value"),
    ("K=run export now", "run export now"),
    ("export K='export value'", "export value"),
])
def test_values_follow_compose_quoting_and_are_never_expanded(line, value):
    assert parse_env(line) == {"K": value}


def test_comments_blank_lines_bare_keys_crlf_and_repeats():
    text = "\ufeff# comment\r\n\r\n  # indented\r\nPASSED_THROUGH\r\nA=1\r\nA=2\r\n"

    assert parse_env(text) == {"A": "2"}


@pytest.mark.parametrize("line", ['K="open', "K='open", 'K="closed" trailing', "1BAD=x", "bad key=x"])
def test_a_bad_line_is_named_by_number_without_its_content(line):
    with pytest.raises(EnvFileError) as caught:
        parse_env(f"OK=1\n{line}")

    assert "line 2" in str(caught.value)
    assert line not in str(caught.value) and "open" not in str(caught.value)


def test_a_missing_file_reads_as_empty(tmp_path):
    assert read_env_file(tmp_path / ".env") == {}


def test_a_directory_in_place_of_the_file_is_reported(tmp_path):
    with pytest.raises(EnvFileError):
        read_env_file(tmp_path)


def test_existing_environment_variables_win_even_when_empty():
    assert merge_env({"A": "file", "B": "file", "C": "file"}, {"A": "env", "B": ""}) == {
        "A": "env", "B": "", "C": "file"}


def test_a_new_file_is_owner_only_with_empty_placeholders(tmp_path):
    path = tmp_path / ".env"

    assert add_missing_keys(path, ["HOMEVIEW_HA_TOKEN"]) == ("HOMEVIEW_HA_TOKEN",)
    assert read_env_file(path) == {"HOMEVIEW_HA_TOKEN": ""}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("before, after", [(0o400, 0o400), (0o600, 0o600), (0o644, 0o600)])
def test_adding_keys_never_widens_an_existing_files_mode(tmp_path, before, after):
    path = tmp_path / ".env"
    path.write_text("A=1\n")
    path.chmod(before)

    add_missing_keys(path, ["B"])

    assert stat.S_IMODE(path.stat().st_mode) == after


def test_only_missing_keys_are_appended_and_the_rest_is_untouched(tmp_path):
    path = tmp_path / ".env"
    original = b"# mine\r\nA='keep me'\r\nB=2"  # no trailing newline
    path.write_bytes(original)

    assert add_missing_keys(path, ["A", "C"]) == ("C",)
    assert path.read_bytes().startswith(original)
    assert read_env_file(path) == {"A": "keep me", "B": "2", "C": ""}


def test_nothing_missing_leaves_the_file_alone(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n")
    path.chmod(0o644)
    before = path.stat()

    assert add_missing_keys(path, ["A"]) == ()
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_a_symlinked_file_is_written_through(tmp_path):
    target = tmp_path / "shared.env"
    target.write_text("A=1\n")
    link = tmp_path / ".env"
    link.symlink_to(target)

    add_missing_keys(link, ["B"])

    assert link.is_symlink()
    assert read_env_file(target) == {"A": "1", "B": ""}
