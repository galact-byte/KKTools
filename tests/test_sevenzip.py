"""Exercise the Windows build and release decisions without network or a compiler."""

import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

import pytest

from core import sevenzip
from scripts import build_7zip as build, bundle_7zip as bundle


def test_dev_engine_ignores_path_and_cwd(tmp_path, monkeypatch):
    folder = tmp_path / "build" / sevenzip.VERSION
    folder.mkdir(parents=True)
    monkeypatch.setattr(sevenzip, "DEV_DIR", folder)
    monkeypatch.setattr(sevenzip.sys, "frozen", False, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("7z.exe", "7z.dll"):
        (tmp_path / name).touch()
    with pytest.raises(ValueError, match="build_7zip.py"):
        sevenzip.engine()
    for name in ("7z.exe", "7z.dll"):
        (folder / name).touch()
    assert sevenzip.engine() == folder / "7z.exe"


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "OUTPUT", tmp_path / "build" / "7zip" / build.VERSION)
    monkeypatch.setattr(build, "NOTICES", tmp_path / "THIRD-PARTY-NOTICES.txt")
    build.NOTICES.write_text("notices", encoding="utf-8")
    (tmp_path / "RELEASE_NOTES.md").write_text("## Version\n\nNews\n\n## Download\n", encoding="utf-8")
    monkeypatch.delenv("KKTOOLS_7ZIP_SFX", raising=False)
    monkeypatch.setattr(build, "urlopen", lambda *a, **k: pytest.fail("unexpected network access"))
    return tmp_path


def fake_pe(name):
    return b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86" + name.encode()


def test_default_prebuild_and_integrity_checks(checkout, monkeypatch):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for name in build.FILES:
            z.writestr(name, fake_pe(name))
    data = archive.getvalue()
    asset = {"browser_download_url": "https://example.test/tool.zip",
             "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(build, "release_assets", lambda repo: {build.PREBUILD: asset})
    monkeypatch.setattr(build, "urlopen", lambda url, timeout: io.BytesIO(data))
    build.prepare()
    assert build.prepared_dir() == build.OUTPUT
    with pytest.raises(ValueError, match="cibuild"):
        build.prepared_dir(require_ci=True)
    asset["digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="SHA-256"):
        build.prepare()
    assert build.prepared_dir() == build.OUTPUT
    (build.OUTPUT / "7z.dll").write_bytes(fake_pe("changed"))
    with pytest.raises(ValueError, match="changed"):
        build.prepared_dir()


@pytest.fixture
def source_build(checkout, monkeypatch):
    source = checkout / build.SOURCE
    with tarfile.open(source, "w:xz") as archive:
        for name in ("DOC/License.txt", "CPP/7zip/UI/Console/makefile",
                     "CPP/7zip/Bundles/Format7zF/makefile"):
            item = tarfile.TarInfo(name)
            item.size = 4
            archive.addfile(item, io.BytesIO(b"data"))
    monkeypatch.setenv("KKTOOLS_7ZIP_SOURCE", str(source))
    monkeypatch.setattr(build, "SOURCE_HASH", hashlib.sha256(source.read_bytes()).hexdigest())
    monkeypatch.setattr(build, "nmake_command", lambda: ["nmake", "PLATFORM=x64"])

    def compile_project(command, cwd, check):
        assert check and command == ["nmake", "PLATFORM=x64"]
        assert (cwd / "makefile").is_file()
        name = {"Console": "7z.exe", "Format7zF": "7z.dll"}[cwd.name]
        (cwd / "x64").mkdir()
        (cwd / "x64" / name).write_bytes(fake_pe(name))

    monkeypatch.setattr(build.subprocess, "run", compile_project)
    build.prepare(from_source=True)
    assert build.prepared_dir(require_ci=True) == build.OUTPUT
    return source


def test_source_and_prebuild_published_once(source_build, monkeypatch):
    published = {}
    monkeypatch.setattr(build, "release_assets", lambda repo, token: published)
    extras = bundle.prepare_release("owner/repo", "v1", "test")
    assert [Path(x).name for x in extras] == [build.SOURCE, build.PREBUILD]
    assert (build.ROOT / extras[0]).read_bytes() == source_build.read_bytes()
    with zipfile.ZipFile(build.ROOT / extras[1]) as z:
        assert set(z.namelist()) == {*build.FILES, build.NOTICES.name}
    notes = build.ROOT / "build" / "RELEASE_NOTES.md"
    url = f"https://github.com/owner/repo/releases/download/v1/{build.SOURCE}"
    body = notes.read_text(encoding="utf-8")
    assert body.index("News") < body.index("<details>") < body.index(url) < body.index("## Download")
    published[build.SOURCE] = {"browser_download_url": url, "digest": "sha256:" + build.SOURCE_HASH}
    published[build.PREBUILD] = {}
    for tag in ("v1", "v2"):
        assert not bundle.prepare_release("owner/repo", tag, "test")
        body = notes.read_text(encoding="utf-8")
        assert url in body and f"/{tag}/{build.NOTICES.name}" in body
        assert body.count("<details>") == 1
    published[build.SOURCE]["digest"] = "sha256:invalid"
    with pytest.raises(ValueError, match="digest"):
        bundle.prepare_release("owner/repo", "v3", "test")


def test_ci_rejects_wrong_source_before_compilation(checkout, monkeypatch):
    source = checkout / build.SOURCE
    source.write_bytes(b"changed")
    monkeypatch.setenv("KKTOOLS_7ZIP_SOURCE", str(source))
    with pytest.raises(ValueError, match="SHA-256"):
        build.prepare(from_source=True)
    assert not (build.OUTPUT / "build.json").exists()


def test_release_lookup_paginates_and_skips_drafts(checkout, monkeypatch):
    asset = {"name": build.SOURCE, "state": "uploaded"}
    pages = [[{"draft": True, "assets": [asset]}] * 100, [{"draft": False, "assets": [asset]}]]

    def respond(request, timeout):
        assert request.full_url.endswith(f"page={3-len(pages)}")
        return io.BytesIO(json.dumps(pages.pop(0)).encode())

    monkeypatch.setattr(build, "urlopen", respond)
    assert build.release_assets("owner/repo") == {build.SOURCE: asset}
    assert not pages
