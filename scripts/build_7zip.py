"""Prepare the project-local Windows x64 7-Zip pair. No system 7-Zip required."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile


ROOT = Path(__file__).resolve().parents[1]
config = run_path(str(ROOT / "core" / "sevenzip.py"))
VERSION, OUTPUT = config["VERSION"], config["DEV_DIR"]
NOTICES = ROOT / "THIRD-PARTY-NOTICES.txt"
PREFIX = "7z" + VERSION.replace(".", "")
SOURCE = f"{PREFIX}-src.tar.xz"
PREBUILD = f"{PREFIX}-windows-x64.zip"
SFX = f"{PREFIX}-x64.exe"
UPSTREAM = f"https://github.com/ip7z/7zip/releases/download/{VERSION}"
FILES = ("7z.exe", "7z.dll", "License.txt")
# https://github.com/ip7z/7zip/releases/expanded_assets/26.06
SOURCE_HASH = "a4e374c8f864f51df48c2cfd0e1413ec3b2ea030deae852d6a655402ebb61ac4"
SFX_HASH = "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec"
EXTRACTOR_HASH = "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc"
OFFICIAL_HASHES = {
    "7z.exe": "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76",
    "7z.dll": "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e",
    "License.txt": "519ac0a4bded9c18ea02e0afb71f663d8c47373bd9facd3ac96a79f51d77765d",
}


def checked(data, expected, name):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch for {name}")
    return data


def download(url, digest, local=None):
    if local:
        data = Path(local).read_bytes()
    else:
        with urlopen(url, timeout=60) as response:
            data = response.read(8 * 1024**2)
    return checked(data, digest, local or url)


def release_assets(repository, token=None):
    """Find the earliest published copy of each versioned attachment, across pages."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    page, found = 1, {}
    while True:
        url = f"https://api.github.com/repos/{repository}/releases?per_page=100&page={page}"
        with urlopen(Request(url, headers=headers), timeout=30) as response:
            releases = json.load(response)
        for release in releases:
            if release["draft"]:
                continue
            for asset in release["assets"]:
                name = asset["name"]
                if name in (SOURCE, PREBUILD) and asset["state"] == "uploaded":
                    found[name] = asset
        if len(releases) < 100:
            return found
        page += 1


def official_prebuild(work):
    """Bootstrap before KKTools publishes a matching development ZIP. Never run the SFX."""
    for name, digest, variable in [
        (SFX, SFX_HASH, "KKTOOLS_7ZIP_SFX"),
        ("7zr.exe", EXTRACTOR_HASH, "KKTOOLS_7ZR"),
    ]:
        (work / name).write_bytes(download(f"{UPSTREAM}/{name}", digest, os.getenv(variable)))
    for name, digest in OFFICIAL_HASHES.items():
        data = subprocess.check_output(
            [work / "7zr.exe", "e", "-so", "-bd", work / SFX, name],
            cwd=work, stdin=subprocess.DEVNULL, timeout=30,
        )
        (work / name).write_bytes(checked(data, digest, name))


def prebuild(work):
    asset = None
    if not os.getenv("KKTOOLS_7ZIP_SFX"):
        try:
            asset = release_assets("galact-byte/KKTools").get(PREBUILD)
        except HTTPError as exc:
            if exc.code not in (403, 404, 429):
                raise
    if not asset:
        print("Using pinned 7-Zip binaries from ip7z/7zip")
        official_prebuild(work)
        return
    data = download(asset["browser_download_url"], asset["digest"].removeprefix("sha256:"))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in FILES:
            (work / name).write_bytes(archive.read(name))


def nmake_command():
    args = ["nmake.exe", "/nologo", "PLATFORM=x64"]
    if os.getenv("VSCMD_ARG_TGT_ARCH") == "x64" and shutil.which("nmake.exe"):
        return args
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    location = subprocess.check_output([
        vswhere, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
        "-property", "installationPath", "-utf8",
    ]).decode("utf-8-sig").strip() if vswhere.is_file() else ""
    if not location:
        raise RuntimeError("需要 MSVC x64 C++ 生成工具和 Windows SDK，请从 x64 Native Tools 命令提示符重试")
    setup = Path(location) / "VC/Auxiliary/Build/vcvars64.bat"
    return [os.environ["COMSPEC"], "/d", "/c", "call", str(setup), "&&", *args]


def cibuild(work):
    """Only the pinned, unmodified source archive can enter this build."""
    source = download(f"{UPSTREAM}/{SOURCE}", SOURCE_HASH, os.getenv("KKTOOLS_7ZIP_SOURCE"))
    (work / SOURCE).write_bytes(source)
    src = work / "src"
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:xz") as archive:
        archive.extractall(src, filter="data")
    command = nmake_command()
    for target, name in [("UI/Console", "7z.exe"), ("Bundles/Format7zF", "7z.dll")]:
        project = src / "CPP/7zip" / target
        subprocess.run(command, cwd=project, check=True)
        shutil.copyfile(project / "x64" / name, work / name)
    shutil.copyfile(src / "DOC/License.txt", work / "License.txt")


def validate(folder):
    for name in FILES[:2]:
        data = (folder / name).read_bytes()
        offset = int.from_bytes(data[60:64], "little")
        if not data.startswith(b"MZ") or data[offset:offset+6] != b"PE\0\0\x64\x86":
            raise ValueError(f"Expected a Windows x64 binary: {name}")
    if not (folder / "License.txt").stat().st_size:
        raise ValueError("Missing 7-Zip license")
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in FILES}


def prepared_dir(require_ci=False):
    metadata = json.loads((OUTPUT / "build.json").read_text(encoding="utf-8"))
    if require_ci and metadata["mode"] != "cibuild":
        raise ValueError("CI requires python scripts/build_7zip.py --cibuild")
    if metadata["version"] != VERSION or validate(OUTPUT) != metadata["files"]:
        raise ValueError("7-Zip files changed. Run python scripts/build_7zip.py again.")
    return OUTPUT


def prepare(from_source=False):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as temp:
        work = Path(temp)
        if from_source:
            cibuild(work)
        else:
            prebuild(work)
        metadata = {"version": VERSION, "mode": "cibuild" if from_source else "prebuild",
                    "files": validate(work)}
        (work / "build.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        if from_source:
            (work / SOURCE).replace(OUTPUT / SOURCE)
        for name in (*FILES, "build.json"):
            (work / name).replace(OUTPUT / name)
    print(f"7-Zip {VERSION} {metadata['mode']} -> {OUTPUT}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prebuild", action="store_true", help="use Windows x64 prebuilt files (default)")
    mode.add_argument("--cibuild", action="store_true", help="compile the official sources with MSVC x64")
    prepare(parser.parse_args().cibuild)
