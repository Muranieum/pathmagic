from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional, Union

PathLike = Union[str, os.PathLike]


# -------------------- env detection --------------------

@dataclass(frozen=True)
class RuntimeEnv:
    is_windows: bool
    is_posix: bool
    is_wsl: bool

    @staticmethod
    def detect() -> "RuntimeEnv":
        is_windows = (os.name == "nt")
        is_posix = not is_windows
        is_wsl = False
        if is_posix:
            if os.environ.get("WSL_DISTRO_NAME"):
                is_wsl = True
            else:
                try:
                    ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
                    is_wsl = ("microsoft" in ver) or ("wsl" in ver)
                except Exception:
                    is_wsl = False
        return RuntimeEnv(is_windows=is_windows, is_posix=is_posix, is_wsl=is_wsl)


# -------------------- regexes --------------------

# WSL UNC paths copied from Explorer:
#   \\wsl.localhost\Ubuntu\home\user\proj
#   \\wsl$\Ubuntu\home\user\proj
_WSL_UNC_RE = re.compile(r"^\\\\(wsl\.localhost|wsl\$)\\([^\\]+)\\(.*)$", re.IGNORECASE)

# Windows drive:
#   C:\..., C:/...
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


# -------------------- helpers --------------------

def _strip_quotes(s: str) -> str:
    return s.strip().strip('"').strip("'")


def _has(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()


def _normalise_style(style: Optional[str], env: RuntimeEnv) -> str:
    """
    Returns "windows" or "posix"
    """
    if style is None:
        return "windows" if env.is_windows else "posix"

    key = style.strip().lower()
    if key in {"windows", "win", "w"}:
        return "windows"
    if key in {"posix", "unix", "linux", "wsl", "u", "l", "p"}:
        return "posix"
    raise ValueError(f"Unknown style={style!r}. Use windows|win or posix|unix|linux|wsl.")


def _wslpath_convert(path_str: str, *, to: str, env: RuntimeEnv, distro: Optional[str]) -> str:
    """
    Convert using wslpath. `to` is "windows" or "posix".
    """
    if to not in {"windows", "posix"}:
        raise ValueError("to must be 'windows' or 'posix'")

    flag = "-w" if to == "windows" else "-u"

    if env.is_wsl:
        if not _has("wslpath"):
            raise RuntimeError("Running in WSL but 'wslpath' not found.")
        return _run(["wslpath", flag, path_str])

    if env.is_windows:
        if not _has("wsl.exe"):
            raise RuntimeError("Running on Windows but 'wsl.exe' not found. Is WSL installed?")
        cmd = ["wsl.exe"]
        # Optional distro routing (useful if you have multiple distros)
        if distro:
            cmd += ["-d", distro]
        cmd += ["wslpath", flag, path_str]
        return _run(cmd)

    # native non-WSL POSIX can't do WSL mapping
    raise RuntimeError("WSL path conversion requested, but this is not Windows or WSL.")


def _wsl_unc_to_posix(s: str) -> Optional[str]:
    m = _WSL_UNC_RE.match(s)
    if not m:
        return None
    tail = m.group(3).replace("\\", "/")
    return "/" + tail


def _looks_posix(s: str) -> bool:
    return s.startswith("/") or s.startswith("~") or s.startswith("./") or s.startswith("../")


def _looks_windows_drive(s: str) -> bool:
    return bool(_WIN_DRIVE_RE.match(s))


# -------------------- public API --------------------

def smart_path(
    p: PathLike,
    *,
    style: Optional[str] = None,
    resolve: bool = True,
    strict: bool = False,
    distro: Optional[str] = None,
) -> Union[Path, PureWindowsPath, PurePosixPath]:
    """
    Accepts almost any path input and returns a path object in the requested output style.

    - style=None: output matches the current runtime OS
    - style="windows"/"win"/"w": output is Windows style (PureWindowsPath if not running on Windows)
    - style="posix"/"unix"/"linux"/"wsl"/"p"/"u"/"l": output is POSIX style (PurePosixPath if not running on POSIX)

    Supports:
      - Windows drive paths: C:\\x\\y, C:/x/y
      - POSIX paths: /home/x, /mnt/c/x
      - Home/relative: ~/x, ./x, ../x  (expanded relative to CURRENT runtime)
      - WSL UNC: \\\\wsl.localhost\\Distro\\home\\... or \\\\wsl$\\Distro\\home\\...

    Notes:
      - For conversions that require WSL mapping, this calls wslpath:
          * in WSL: wslpath
          * in Windows: wsl.exe wslpath
      - resolve() only runs when the returned object is a concrete Path of the current runtime.
    """
    env = RuntimeEnv.detect()
    out_style = _normalise_style(style, env)

    s = os.fspath(p)
    s = _strip_quotes(s)
    if not s:
        raise ValueError("Empty path")

    # 1) Turn WSL UNC into POSIX (independent of runtime)
    posix_from_unc = _wsl_unc_to_posix(s)
    if posix_from_unc is not None:
        s = posix_from_unc

    # 2) Expand ~ and relative paths using CURRENT runtime semantics
    # (Because "~" and "./" only make sense relative to where this code is running.)
    if s.startswith("~") or s.startswith("./") or s.startswith("../"):
        s = str(Path(s).expanduser())

    # 3) Convert to requested output style if needed
    if out_style == "posix":
        if _looks_windows_drive(s):
            # Windows drive -> POSIX needs WSL mapping
            s = _wslpath_convert(s, to="posix", env=env, distro=distro)
        # else: already POSIX-ish or UNC-ish handled above
        out_obj: Union[Path, PurePosixPath]
        if env.is_posix:
            out_obj = Path(s)
        else:
            # On Windows, return a *pure* POSIX path object (don’t pretend it’s a real Windows path)
            out_obj = PurePosixPath(s)

    else:  # out_style == "windows"
        if _looks_posix(s) or s.startswith("/"):
            # POSIX -> Windows needs WSL mapping (best-effort via wslpath)
            # Special-case: /mnt/c/... converts cleanly even without distro knowledge.
            s = _wslpath_convert(s, to="windows", env=env, distro=distro)
        # else: already a Windows drive or UNC

        out_obj2: Union[Path, PureWindowsPath]
        if env.is_windows:
            out_obj2 = Path(s)
        else:
            # On POSIX/WSL, return a *pure* Windows path
            out_obj2 = PureWindowsPath(s)
        out_obj = out_obj2

    # 4) Optionally resolve (only when it’s a real Path in the current OS)
    if resolve and isinstance(out_obj, Path):
        try:
            return out_obj.resolve(strict=strict)
        except Exception:
            # Fallback: still return an absolute-ish path where possible
            return Path(os.path.abspath(str(out_obj)))

    return out_obj
