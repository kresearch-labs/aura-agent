"""updater.py — updating Aura from its releases.

  check → what is installed, what the release has (no change)
  download(info) → the new package into ~/.aura/releases/<ver>/, its
                       SHA-256 checked against the release's SHA256SUMS
  install(path) → uv installs it (Windows: after Aura closes)
  rollback_target → the newest kept package older than this version

Where the release comes from: AURA_RELEASE_URL (a mirror or a test), else the
repository install.json names, on one of two paths:
  stable GitHub's "latest" release, which skips test versions (the default)
  beta the release called "beta": the release job puts the newest version
       there, a test version or a stable one, whichever is newer
An older version is never installed by an update, on either path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from . import __version__

VERSION_PATTERN = r"[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?"
VERSION_RE = re.compile(rf"^{VERSION_PATTERN}$")
WHEEL_RE = re.compile(
    rf"^([0-9a-f]{{64}})\s+\*?(aura_agent-({VERSION_PATTERN})-py3-none-any\.whl)\s*$")
DEFAULT_REPO = "kresearch-labs/aura-agent"
METADATA_MAX = 1 * 1024 * 1024
WHEEL_MAX = 128 * 1024 * 1024


def _home() -> Path:
    from .paths import aura_home
    return aura_home()


def layout() -> dict | None:
    from .lifecycle import layout as _l
    return _l()


def _vkey(v: str) -> tuple:
    """Version order: 0.10.0 > 0.9.2; a pre-release (0.2.0rc1) < 0.2.0."""
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", v.strip().lstrip("v"))
    if not m:
        return ((0,), 0, v, 0)
    nums = tuple(int(x) for x in m.group(1).split("."))
    nums = nums + (0,) * (4 - len(nums))
    kind, count = re.match(r"([a-z]*)(\d*)", m.group(2)).groups()
    return (nums, 0 if m.group(2) else 1, kind, int(count or 0))


def newer(a: str, b: str) -> bool:
    """Is version a newer than version b?"""
    return _vkey(a) > _vkey(b)


PATHS = ("stable", "beta")


def path(lay: dict | None = None) -> str:
    """Which versions this Aura gets: the choice made here, else what the
    installer put in (the beta address or a test version means beta)."""
    lay = lay if lay is not None else (layout() or {})
    if lay.get("channel") in PATHS:
        return lay["channel"]
    base = str(lay.get("release_base") or "").rstrip("/")
    return "beta" if base.endswith("/download/beta") or re.search(r"[a-z]", str(lay.get("version") or "")) else "stable"


def set_path(to: str) -> dict:
    """Remember the choice in install.json; the new record."""
    lay = dict(layout() or {})
    if lay.get("method") != "uv-tool":
        raise ValueError("this Aura wasn't installed by Aura's installer, so it can't update itself")
    if to not in PATHS:
        raise ValueError("stable or beta")
    lay["channel"] = to
    (_home() / "install.json").write_text(json.dumps(lay, indent=1), encoding="utf-8")
    (_home() / "update-check.json").unlink(missing_ok=True)   # Today's answer was for the other path
    return lay


def nothing_newer(info: dict) -> str:
    """What to say when the check found no newer version."""
    current, latest = info.get("current") or __version__, info.get("latest") or ""
    if info.get("path") == "stable" and latest and newer(current, latest):
        return (f"Aura {current} is newer than the newest stable version ({latest}). "
                "It stays, and the next newer stable version comes as an update")
    return f"Aura {current} is the newest {'beta' if info.get('path') == 'beta' else 'release'}"


def base_url(lay: dict | None = None) -> str:
    env = os.environ.get("AURA_RELEASE_URL", "").strip()
    if env:
        return env.rstrip("/")
    lay = lay if lay is not None else (layout() or {})
    repo = (lay.get("repo") or DEFAULT_REPO).strip("/")
    return f"https://github.com/{repo}/releases/" + (
        "download/beta" if path(lay) == "beta" else "latest/download")


def _get(url: str, timeout: float = 20.0, limit: int = METADATA_MAX) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"aura-agent/{__version__} (update)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 - https/our mirror only
        declared = r.headers.get("Content-Length")
        expected = None
        if declared is not None:
            text = str(declared).strip()
            try:
                if not text or not text.isascii() or not text.isdigit():
                    raise ValueError("non-decimal Content-Length")
                expected = int(text)
            except ValueError:
                raise ValueError("the download has an invalid Content-Length") from None
            if expected > limit:
                raise ValueError(f"the download is too large (over {limit} bytes)")
        data = r.read(limit + 1)
        if expected is not None and len(data) != expected:
            raise ValueError("the download Content-Length does not match its bytes")
    if len(data) > limit:
        raise ValueError(f"the download is too large (over {limit} bytes)")
    return data


def parse_sums(text: str) -> dict | None:
    """The one Aura package a SHA256SUMS names: {wheel, sum, version}."""
    hits = [m for m in (WHEEL_RE.match(ln.strip()) for ln in text.splitlines()) if m]
    if len(hits) != 1:
        return None
    m = hits[0]
    return {"sum": m.group(1), "wheel": m.group(2), "version": m.group(3)}


def check(lay: dict | None = None) -> dict:
    """{ok, current, latest, newer, base, wheel, sum, kind} or {ok: False, error}.
    Reads one small file; changes nothing."""
    lay = lay if lay is not None else (layout() or {})
    base = base_url(lay)
    out = {"current": __version__, "base": base, "path": path(lay), "kind": lay.get("kind") or ("folder" if lay else "")}
    try:
        info = parse_sums(_get(f"{base}/SHA256SUMS", limit=METADATA_MAX).decode("utf-8", "replace"))
    except Exception as e:                               # noqa: BLE001
        return {**out, "ok": False, "error": f"couldn't read the release ({base}/SHA256SUMS): {e}"}
    if not info:
        return {**out, "ok": False, "error": "the release's SHA256SUMS doesn't name exactly one Aura package"}
    return {**out, "ok": True, "latest": info["version"], "wheel": info["wheel"], "sum": info["sum"],
            "newer": newer(info["version"], __version__)}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _checked_package_sum(wheel: Path) -> str:
    sidecar = wheel.with_name(wheel.name + ".sha256")
    try:
        expected = sidecar.read_text(encoding="utf-8").strip()
        actual = _sha256(wheel)
    except (OSError, UnicodeError) as exc:
        raise ValueError("the checked package checksum could not be read") from exc
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None or expected != actual:
        raise ValueError("the package doesn't match its kept checksum")
    return expected


def _release_paths(info: dict) -> tuple[Path, Path]:
    version = info.get("latest")
    wheel = info.get("wheel")
    canonical = (isinstance(version, str) and isinstance(wheel, str)
                 and VERSION_RE.fullmatch(version) is not None
                 and wheel == f"aura_agent-{version}-py3-none-any.whl")
    if not canonical:
        raise ValueError("the release does not name a canonical Aura wheel")
    root = (_home() / "releases").resolve()
    keep = root / version
    dest = keep / wheel
    resolved_keep = keep.resolve()
    if resolved_keep.parent != root or dest.resolve().parent != resolved_keep:
        raise ValueError("the release path escapes the kept releases directory")
    return keep, dest


def download(info: dict) -> Path:
    """The release's package into releases/<ver>/, checked; raises on a
    mismatch (and deletes the bad file). A kept, still-matching copy is
    reused."""
    keep, dest = _release_paths(info)
    keep.mkdir(parents=True, exist_ok=True)
    keep, dest = _release_paths(info)
    if dest.exists() and _sha256(dest) == info["sum"]:
        (keep / (info["wheel"] + ".sha256")).write_text(info["sum"] + "\n", encoding="utf-8")
        return dest
    data = _get(f"{info['base']}/{info['wheel']}", timeout=120, limit=WHEEL_MAX)
    tmp = dest.with_suffix(".part")
    got = hashlib.sha256(data).hexdigest()
    if got != info["sum"]:
        raise ValueError(f"the package doesn't match the release's checksum (expected {info['sum']}, "
                         f"got {got}) — nothing was installed")
    tmp.write_bytes(data)
    tmp.replace(dest)
    (keep / (info["wheel"] + ".sha256")).write_text(info["sum"] + "\n", encoding="utf-8")
    return dest


def kept() -> list[tuple[str, Path]]:
    """Packages kept from earlier installs and updates, newest first —
    only those that still match the checksum saved beside them."""
    out = []
    root = _home() / "releases"
    if not root.is_dir():
        return out
    try:
        resolved_root = root.resolve()
        for d in root.iterdir():
            resolved_d = d.resolve()
            if resolved_d.parent != resolved_root:
                continue
            for w in d.glob("aura_agent-*-py3-none-any.whl"):
                s = d / (w.name + ".sha256")
                m = re.fullmatch(
                    rf"aura_agent-({VERSION_PATTERN})-py3-none-any\.whl", w.name)
                if not m or d.name != m.group(1):
                    continue
                resolved_w = w.resolve()
                if (resolved_w.parent != resolved_d
                        or s.resolve().parent != resolved_d):
                    continue
                try:
                    expected = s.read_text(encoding="utf-8").strip()
                    actual = _sha256(resolved_w)
                except (OSError, UnicodeError):
                    continue
                if re.fullmatch(r"[0-9a-f]{64}", expected) is None or expected != actual:
                    continue
                out.append((m.group(1), resolved_w))
    except (OSError, RuntimeError):
        return []
    out.sort(key=lambda t: _vkey(t[0]), reverse=True)
    return out


def rollback_target() -> tuple[str, Path] | None:
    """The newest kept package older than the version running now."""
    for v, w in kept():
        if newer(__version__, v):
            return v, w
    return None


def _spec(lay: dict, wheel: Path) -> str:
    url = wheel.resolve().as_uri()
    extras = lay.get("extras") or ""
    return f"aura-agent[{extras}] @ {url}" if extras else f"aura-agent @ {url}"


def _uv_argv(lay: dict, wheel: Path) -> list[str]:
    return [lay.get("uv", ""), "tool", "install", "--force", "--managed-python",
            "--python", str(lay.get("python") or "3.12"), _spec(lay, wheel)]


def _version_output_matches(output: str | None, version: str) -> bool:
    actual = (output or "").strip()
    return actual in {f"Aura v{version}", f"aura, version {version}"}


def _record(lay: dict, wheel: Path, version: str) -> None:
    lay = dict(lay)
    lay.update({"kind": "release", "source": str(wheel), "version": version, "at": int(time.time())})
    (_home() / "install.json").write_text(json.dumps(lay, indent=1), encoding="utf-8")


def result_file() -> Path:
    return _home() / "update-result.json"


def restart_file() -> Path:
    """The background pieces closed for an update, started again after it."""
    return _home() / "update-restart.json"


def previous_package() -> tuple[str, Path] | None:
    """The package of the version running now (to go back to if the new one
    doesn't start), else the newest older one kept."""
    for v, w in kept():
        if v == __version__:
            return v, w
    return rollback_target()


def _exe(lay: dict) -> Path:
    return Path(lay.get("bin_dir", "")) / ("aura.exe" if os.name == "nt" else "aura")


def _starts(lay: dict, version: str) -> tuple[bool, str]:
    """Does the installed aura command start, and is it the version wanted?"""
    try:
        v = subprocess.run([str(_exe(lay)), "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    out = ((v.stdout or "") + (v.stderr or "")).strip()
    exact = bool(re.match(r"^\d", version or ""))       # A folder install has no number here
    return v.returncode == 0 and (not exact or _version_output_matches(out, version)), out[:200]


def finish_restart() -> list[str]:
    """Start again the background pieces that were closed for the update (the
    team hub, the scheduled-jobs watcher…), with whatever version is now
    installed. Lines saying what happened."""
    from . import running as R
    f = restart_file()
    try:
        recs = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    f.unlink(missing_ok=True)
    out = []
    for r in recs:
        ok = R.start_again(r)
        out.append(f"{'started again' if ok else 'could not start again'}: "
                   f"{R.KINDS.get(r.get('kind'), r.get('kind'))}")
    return out


def install(wheel: Path, version: str, lay: dict | None = None, verb: str = "updated") -> dict:
    """Install a checked package, once everything of Aura is closed. {ok,
    now: bool, message}. The new aura command is started once to check it;
    if it doesn't start (or isn't that version) the version from before is
    put back by itself. Then the background pieces closed for it start again.
    Windows can't replace the Python Aura is running from, so there a small
    helper does all of it the moment this Aura exits, and leaves
    update-result.json (told at the next start)."""
    from .lifecycle import _uv_env
    lay = lay if lay is not None else (layout() or {})
    if lay.get("method") != "uv-tool" or not Path(lay.get("uv", "")).exists():
        return {"ok": False, "now": True,
                "message": "this Aura wasn't installed by Aura's installer, so it can't update itself"}
    try:
        expected_sum = _checked_package_sum(wheel)
    except ValueError as exc:
        return {"ok": False, "now": True, "message": str(exc)}
    if "channel" not in lay and layout():
        lay = {**lay, "channel": set_path(path(lay))["channel"]}
    prev = previous_package()
    if os.name == "nt":
        _install_after_exit(lay, wheel, version, expected_sum=expected_sum, prev=prev)
        return {"ok": True, "now": False,
                "message": f"Aura {version} is checked — it goes in the moment this Aura closes; the "
                           "next start says how it went (the version from before comes back by "
                           "itself if the new one doesn't start)"}
    r = subprocess.run(_uv_argv(lay, wheel), env=_uv_env(lay), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        good = False
        detail = "the install failed: " + (r.stderr or r.stdout).strip()[-400:]
    else:
        exe = Path(lay.get("bin_dir", "")) / "aura"
        v = subprocess.run([str(exe), "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if v.returncode != 0:
            good = False
            detail = ("the new aura command doesn't run: "
                      + (v.stderr or "").strip()[:200])
        elif not _version_output_matches(v.stdout, version):
            good = False
            detail = (f"the installed aura --version did not report requested version {version}: "
                      + (v.stdout or "").strip()[:160])
        else:
            good, detail = True, ""
    if good:
        _record(lay, wheel, version)
        lines = finish_restart()
        return {"ok": True, "now": True,
                "message": f"{verb} {__version__} → {version}; the new Aura starts and runs"
                           + ("; " + "; ".join(lines) if lines else "")
                           + " — open Aura again to use it"}
    back = ""
    if prev:
        pv, pw = prev
        rb = subprocess.run(_uv_argv(lay, pw), env=_uv_env(lay), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
        back = (f" — went back to {pv}" if rb.returncode == 0 and _starts(lay, pv)[0]
                else f" — and going back to {pv} failed too: aura update --rollback")
    lines = finish_restart()
    return {"ok": False, "now": True,
            "message": f"Aura {version} didn't start ({detail[:200]}){back}"
                       + ("; " + "; ".join(lines) if lines else "")}


def _install_after_exit(lay: dict, wheel: Path, version: str,
                        expected_sum: str | None = None,
                        prev: tuple[str, Path] | None = None) -> None:
    """Windows: a hidden helper waits for this Aura to exit, installs the
    checked package, checks the new aura command starts as that version (else
    puts the one from before back), starts the closed background pieces again
    and writes update-result.json."""
    from .lifecycle import _uv_env
    import tempfile
    if expected_sum is None:
        expected_sum = _checked_package_sum(wheel)
    home = _home()
    res = result_file()
    res.unlink(missing_ok=True)
    plan = {"argv": _uv_argv(lay, wheel), "env": {k: v for k, v in _uv_env(lay).items()
                                                  if k.startswith("UV_")},
            "pid": os.getpid(), "from": __version__, "to": version, "wheel": str(wheel),
            "sha256": expected_sum,
            "exe": str(Path(lay.get("bin_dir", "")) / "aura.exe"), "result": str(res),
            "layout": str(home / "install.json"),
            "back_argv": _uv_argv(lay, prev[1]) if prev else [], "back_to": prev[0] if prev else ""}
    pf = Path(tempfile.gettempdir()) / f"aura-update-{os.getpid()}.json"
    pf.write_text(json.dumps(plan), encoding="utf-8")
    # the helper runs on the uv-managed Python? no — that is the one being
    # replaced. It runs on PowerShell, which every Windows has.
    ps = r"""
$p = Get-Content -Raw -Path $args[0] | ConvertFrom-Json
while (Get-Process -Id $p.pid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 500 }
Start-Sleep -Seconds 1
foreach ($k in $p.env.PSObject.Properties) { Set-Item -Path ("env:" + $k.Name) -Value $k.Value }
$a = @($p.argv)
$out = "wheel checksum mismatch"
$hash = ""
try { $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $p.wheel).Hash.ToLowerInvariant() } catch {}
$ok = ($hash -ceq $p.sha256)
if ($ok) {
  $out = & $a[0] $a[1..($a.Count - 1)] 2>&1 | Out-String
  $ok = ($LASTEXITCODE -eq 0)
}
$ver = ""
if ($ok) { try { $ver = (& $p.exe --version 2>$null | Out-String).Trim()
  if ($LASTEXITCODE -ne 0) { $ok = $false } } catch { $ok = $false } }
$versionOk = $ok -and (($ver -ceq ("Aura v" + $p.to)) -or ($ver -ceq ("aura, version " + $p.to)))
$back = ""
if ($versionOk) {
  $l = Get-Content -Raw -Path $p.layout | ConvertFrom-Json
  $l | Add-Member -Force kind "release"; $l | Add-Member -Force source $p.wheel
  $l | Add-Member -Force version $p.to
  $l | ConvertTo-Json | Set-Content -Path $p.layout -Encoding UTF8
} elseif ($p.back_argv.Count -gt 0) {
  $b = @($p.back_argv)
  $backOk = $false
  try {
    $null = & $b[0] $b[1..($b.Count - 1)] 2>&1 | Out-String
    $backOk = ($LASTEXITCODE -eq 0)
  } catch { $backOk = $false }
  $backVer = ""
  if ($backOk) { try { $backVer = (& $p.exe --version 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { $backOk = $false } } catch { $backOk = $false } }
  $backVersionOk = $backOk -and (($backVer -ceq ("Aura v" + $p.back_to)) -or ($backVer -ceq ("aura, version " + $p.back_to)))
  if ($backVersionOk) { $back = $p.back_to }
}
try { $null = & $p.exe update --finish 2>&1 | Out-String } catch { }
$r = [ordered]@{ ok = [bool]$versionOk; from = $p.from; to = $p.to; version = $ver; went_back = $back
                 detail = $out.Substring([Math]::Max(0, $out.Length - 600)); at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
$r | ConvertTo-Json | Set-Content -Path $p.result -Encoding UTF8
Remove-Item -Force $args[0] -ErrorAction SilentlyContinue
"""
    sf = Path(tempfile.gettempdir()) / f"aura-update-{os.getpid()}.ps1"
    sf.write_text(ps, encoding="utf-8")
    detach(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-File", str(sf), str(pf)])


def detach(argv: list[str]) -> None:
    """Windows: start a helper that outlives Aura. The `aura.exe` launcher runs
    Aura inside a job that is closed — every process in it killed — when Aura
    exits, so the helper leaves the job (CREATE_BREAKAWAY_FROM_JOB); where a
    job doesn't allow that, it starts without it. Hidden with CREATE_NO_WINDOW,
    not DETACHED_PROCESS: PowerShell given no console at all quits at once
    without running anything.
    """
    base = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    quiet = {"close_fds": True, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
             "stderr": subprocess.DEVNULL}
    try:
        subprocess.Popen(argv, creationflags=base | breakaway, **quiet)
    except OSError:
        subprocess.Popen(argv, creationflags=base, **quiet)


CHECK_EVERY_S = 24 * 3600


def daily_notice(now: float | None = None) -> str | None:
    """With the `updates.check` setting on: at most once a day, one quiet line
    when a newer release is out. Never with AURA_NO_UPDATE_CHECK=1, never for
    an install that can't update itself; any failure stays silent (it is only a
    hint).
    """
    if os.environ.get("AURA_NO_UPDATE_CHECK", "").strip() in ("1", "true", "yes"):
        return None
    try:
        from .options import get
        if not get("updates.check"):
            return None
    except Exception:                                    # noqa: BLE001
        return None
    lay = layout() or {}
    if lay.get("method") != "uv-tool":
        return None
    now = time.time() if now is None else now
    rec_f = _home() / "update-check.json"
    try:
        rec = json.loads(rec_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    if now - float(rec.get("at") or 0) < CHECK_EVERY_S:
        latest = rec.get("latest") or ""
    else:
        info = check(lay)
        latest = info.get("latest", "") if info.get("ok") else ""
        try:
            rec_f.write_text(json.dumps({"at": now, "latest": latest}), encoding="utf-8")
        except OSError:
            pass
    if latest and newer(latest, __version__):
        return f"Aura {latest} is out (this is {__version__}) — say 'update' to get it"
    return None


def last_result() -> str | None:
    """Once, at the next start: how a Windows after-exit update went."""
    f = result_file()
    try:
        r = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    try:
        f.unlink()
    except OSError:
        pass
    if r.get("ok"):
        return f"updated {r.get('from')} → {r.get('to')} ✓"
    if r.get("went_back"):
        return (f"Aura {r.get('to')} didn't start after installing, so {r.get('went_back')} was put "
                f"back — this is the version running now. "
                f"({str(r.get('detail') or '').strip()[-200:]})")
    return (f"the update to {r.get('to')} didn't finish — the installed Aura version could not be verified. "
            f"Ask to update again. ({str(r.get('detail') or '').strip()[-200:]})")
