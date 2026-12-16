"""Check the packaged engine and prepare the versioned GitHub Release assets."""

import os
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import quote
import zipfile

from scripts import build_7zip as engine


def verify_bundle(archive, require_ci=False):
    """Verify actual PyInstaller bytes and exercise the engine with an empty PATH."""
    folder = engine.prepared_dir(require_ci)
    paths = {name.replace("\\", "/"): name for name in archive.toc}
    if archive.extract(paths[engine.NOTICES.name]) != engine.NOTICES.read_bytes():
        raise ValueError("Bundled third-party notices do not match the repository")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name in engine.FILES:
            data = archive.extract(paths[f"7zip/{name}"])
            if data != (folder / name).read_bytes():
                raise ValueError(f"Bundled {name} does not match the prepared Windows x64 build")
            (root / name).write_bytes(data)

        def run(*args):
            return subprocess.check_output(
                [root / "7z.exe", *args], cwd=root, env={**os.environ, "PATH": ""},
                stdin=subprocess.DEVNULL, timeout=30,
            )

        formats = run("i").split()
        if engine.VERSION.encode() not in formats:
            raise ValueError("Unexpected bundled 7-Zip version")
        for fmt in (b"7z", b"Rar", b"Rar5", b"Split"):
            if fmt not in formats:
                raise ValueError(f"Missing bundled archive format {fmt!r}")
        payload = bytes(range(256)) * 16
        (root / "payload.bin").write_bytes(payload)
        run("a", "-t7z", "-mx=0", "-v1k", "test.7z", "payload.bin")
        if not (root / "test.7z.002").is_file() or run("x", "-so", "test.7z.001") != payload:
            raise ValueError("Bundled 7-Zip failed the split archive round trip")


def prepare_release(repository, tag, token):
    """Use a stable link to the first matching public source. Never replace it on retries."""
    folder = engine.prepared_dir(require_ci=True)
    source = folder / engine.SOURCE
    engine.checked(source.read_bytes(), engine.SOURCE_HASH, engine.SOURCE)
    published = engine.release_assets(repository, token)
    base = f"https://github.com/{repository}/releases/download/{quote(tag, safe='')}"
    attachments = []
    if engine.SOURCE in published:
        asset = published[engine.SOURCE]
        if asset.get("digest") != f"sha256:{engine.SOURCE_HASH}":
            raise ValueError("Published 7-Zip source digest does not match the build")
        source_url = asset["browser_download_url"]
    else:
        source_url = f"{base}/{engine.SOURCE}"
        attachments.append(source)
    if engine.PREBUILD not in published:
        package = folder / engine.PREBUILD
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in engine.FILES:
                archive.write(folder / name, name)
            archive.write(engine.NOTICES, engine.NOTICES.name)
        attachments.append(package)

    notes = (engine.ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    first, heading, rest = notes.partition("\n## ")
    details = f"""<details>
<summary>第三方程序、许可证与源代码</summary>

KKTools 使用未经修改的 [7-Zip {engine.VERSION} 官方源码](https://www.7-zip.org/) 编译 Windows x64 版 `7z.exe` 和 `7z.dll`。

- [下载本次构建使用的完整源码（{engine.SOURCE}）]({source_url})
- [第三方程序版权声明与许可条款]({base}/{engine.NOTICES.name})
- SHA-256 `{engine.SOURCE_HASH}`

</details>"""
    (engine.ROOT / "build/RELEASE_NOTES.md").write_text(
        f"{first.rstrip()}\n\n{details}\n{heading}{rest}", encoding="utf-8"
    )
    return [p.relative_to(engine.ROOT).as_posix() for p in attachments]


if __name__ == "__main__":
    extra = prepare_release(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_REF_NAME"],
                            os.environ["GITHUB_TOKEN"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("attachments<<END", *extra, "END", sep="\n", file=output)
