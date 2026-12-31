"""make_release.py — build the files of one Aura release, exactly as a GitHub
release holds them:

    aura_agent-X.Y.Z-py3-none-any.whl the package the installers install
    aura_agent-X.Y.Z.tar.gz the source archive
    install.sh, install.ps1 with the release's tag written in
    SHA256SUMS one line per file above

Python scripts/make_release.py [--out DIR] [--uv PATH] [--beta DIR --beta-has FILE]

--beta DIR also writes the files of the release called "beta": the same
packages, with installers that always get the newest beta. Nothing is written
there when FILE (the beta's SHA256SUMS now) already names this version or a newer one.

The version comes from src/aura_agent/__init__.py (the one source). The release
workflow runs this same script, so what is tested here is what ships. Nothing
is uploaded — this only writes DIR (default dist/release).
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def version() -> str:
    m = re.search(r'^__version__ = "([^"]+)"', (ROOT / "src/aura_agent/__init__.py").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("✗ no __version__ in src/aura_agent/__init__.py")
    return m.group(1)


def stamp(text: str, tag: str, var: str) -> str:
    """Write the tag into the installer's `<var> = ""` line (exactly one)."""
    pat = re.compile(rf'^(\$?{var}\s*=\s*)""', re.M)
    if len(pat.findall(text)) != 1:
        sys.exit(f"✗ the installer has no single {var} line to stamp")
    return pat.sub(rf'\g<1>"{tag}"', text, count=1)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_frontends() -> None:
    """Build both current browser artifacts before any package is produced."""
    for script in ("build:team", "build"):
        result = subprocess.run(["pnpm", script], cwd=ROOT / "web")
        if result.returncode != 0:
            sys.exit(f"✗ the frontend build failed: pnpm {script}")


_BANNED_PUBLISH_TEXT = (
    b"gitlab.com/", b"noreply@", b"/users/king/", b"/home/king/",
)


def _neutral_member(name: str, data: bytes) -> list[str]:
    low = data.lower()
    return [f"{name}: recipient-visible {token.decode()!s}"
            for token in _BANNED_PUBLISH_TEXT if token in low]


def publish_check(out: Path) -> list[str]:
    """Return every recipient-visible leak in the wheel, sdist and installers."""
    import zipfile

    out = Path(out)
    errors: list[str] = []
    wheels = list(out.glob("aura_agent-*-py3-none-any.whl"))
    sdists = list(out.glob("aura_agent-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return ["release must contain exactly one wheel and one source archive"]
    with zipfile.ZipFile(wheels[0]) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.startswith("aura_agent/webui/dist/"):
                continue
            errors.extend(_neutral_member(info.filename, zf.read(info)))
    import tarfile
    with tarfile.open(sdists[0], "r:gz") as tf:
        for info in tf.getmembers():
            if not info.isfile():
                continue
            stream = tf.extractfile(info)
            data = stream.read() if stream is not None else b""
            errors.extend(_neutral_member(info.name, data))
    for name in ("install.sh", "install.ps1"):
        path = out / name
        if path.is_file():
            errors.extend(_neutral_member(name, path.read_bytes()))
    return errors


def write_installers(out: Path, tag: str) -> None:
    for name in ("install.sh", "install.ps1"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        text = stamp(text, tag, "AURA_TAG" if name.endswith(".sh") else "AuraTag")
        # .sh keeps LF (sh breaks on CRLF); .ps1 keeps what it has
        (out / name).write_bytes(text.encode("utf-8"))


def write_sums(out: Path, files: list[Path]) -> None:
    (out / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in files), encoding="utf-8", newline="\n")


def beta_files(out: Path, beta: Path, ver: str, has: str) -> bool:
    """The beta release's files, unless it already has this version or a newer one."""
    sys.path.insert(0, str(ROOT / "src"))
    from aura_agent.updater import newer, parse_sums
    now = parse_sums(has)
    if now and not newer(ver, now["version"]):
        print(f"beta stays at {now['version']}")
        return False
    beta.mkdir(parents=True)
    for p in out.glob("aura_agent-*"):
        shutil.copy2(p, beta / p.name)
    write_installers(beta, "beta")
    write_sums(beta, sorted(beta.iterdir()))
    print(f"beta: {now['version'] if now else 'nothing'} → {ver}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="build one Aura release's files")
    ap.add_argument("--out", default=str(ROOT / "dist" / "release"))
    ap.add_argument("--uv", default=shutil.which("uv") or "uv", help="the uv to build with")
    ap.add_argument("--beta", default="", help="also write the beta release's files here (a new folder)")
    ap.add_argument("--beta-has", default="", help="the beta release's SHA256SUMS as it is now")
    a = ap.parse_args()
    ver = version()
    tag = f"v{ver}"
    out = Path(a.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    build_frontends()
    r = subprocess.run([a.uv, "build", "--out-dir", str(out)], cwd=ROOT)
    if r.returncode != 0:
        sys.exit("✗ the build failed")
    # the hub's team page must ride the package (it is built, not kept in git)
    import zipfile
    wheel = out / f"aura_agent-{ver}-py3-none-any.whl"
    if wheel.exists() and "aura_agent/webui/team/team.html" not in zipfile.ZipFile(wheel).namelist():
        sys.exit("✗ the team page isn't in the package: build it first "
                 "(in web/: pnpm install, then pnpm build)")
    write_installers(out, tag)
    for junk in out.glob(".gitignore"):
        junk.unlink()
    files = sorted(p for p in out.iterdir() if p.is_file())
    want = {f"aura_agent-{ver}-py3-none-any.whl", f"aura_agent-{ver}.tar.gz", "install.sh", "install.ps1"}
    if {p.name for p in files} != want:
        sys.exit(f"✗ unexpected release files: {sorted(p.name for p in files)}")
    leaks = publish_check(out)
    if leaks:
        sys.exit("✗ the release is not publish-clean:\n  " + "\n  ".join(leaks))
    write_sums(out, files)
    print(f"\nrelease {tag} in {out}")
    for p in files + [out / "SHA256SUMS"]:
        print(f"  {p.name:42} {p.stat().st_size:>10,} bytes")
    if a.beta:
        has = Path(a.beta_has).read_text(encoding="utf-8") if a.beta_has and Path(a.beta_has).is_file() else ""
        beta_files(out, Path(a.beta).resolve(), ver, has)
    return 0


if __name__ == "__main__":
    sys.exit(main())
