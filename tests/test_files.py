import pytest

from homerig import files
from homerig.files import FileError, Folder


@pytest.fixture
def project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def main():\n    return 'hello'\n\nTIMEOUT = 30\n")
    (tmp_path / "README.md").write_text("# demo\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("TIMEOUT = 1\n")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\0\0binary")
    return tmp_path


def test_list_skips_noise(project):
    out = Folder(project).list()
    assert "src/" in out and "src/app.py" in out and "node_modules" not in out


def test_read_numbers_lines(project):
    out = Folder(project).read("src/app.py", 1, 2)
    assert "    1  def main():" in out and "    2      return 'hello'" in out and "TIMEOUT" not in out


def test_search_finds_matches_and_skips_binaries(project):
    out = Folder(project).search("TIMEOUT")
    assert out == "src/app.py:4: TIMEOUT = 30"


def test_invalid_regex_falls_back_to_literal(project):
    assert "src/app.py:1" in Folder(project).search("main(")


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "src/../../x"])
def test_cannot_escape_the_folder(project, path):
    with pytest.raises(FileError):
        Folder(project).read(path)


def test_reading_a_binary_is_refused(project):
    assert "binary" in files.call(Folder(project), "read_file", {"path": "logo.png"})


def test_read_only_folder_refuses_writes(project):
    assert files.call(Folder(project), "write_file", {"path": "x.txt", "content": "hi"}).startswith("error")
    assert not (project / "x.txt").exists()


def test_writable_folder_writes_and_replaces(project):
    f = Folder(project, writable=True)
    files.call(f, "write_file", {"path": "new/notes.txt", "content": "a b c"})
    assert (project / "new" / "notes.txt").read_text() == "a b c"
    files.call(f, "replace_in_file", {"path": "src/app.py", "old": "TIMEOUT = 30", "new": "TIMEOUT = 60"})
    assert "TIMEOUT = 60" in (project / "src" / "app.py").read_text()


def test_replace_must_match_exactly_once(project):
    out = files.call(Folder(project, writable=True), "replace_in_file", {"path": "src/app.py", "old": "nope", "new": "x"})
    assert "found 0 times" in out


def test_bad_arguments_come_back_as_text(project):
    assert files.call(Folder(project), "read_file", {}).startswith("error: bad arguments")
