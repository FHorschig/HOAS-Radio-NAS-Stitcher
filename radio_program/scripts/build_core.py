#!/usr/bin/env python3
"""Build the shared Rust core and generate UniFFI Python bindings."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path


def _cdylib_name() -> str:
    """Return platform-specific shared library filename for radio_core."""
    system = platform.system().lower()
    if system == "windows":
        return "radio_core.dll"
    if system == "darwin":
        return "libradio_core.dylib"
    return "libradio_core.so"


def _run(cmd: list[str], cwd: Path) -> None:
    """Execute a subprocess command and raise on non-zero exit."""
    print(f"+ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=cwd, check=True)


def _build_cdylib(crate_dir: Path, profile: str) -> Path:
    """Compile radio_core cdylib and return its output path."""
    cmd = ["cargo", "build", "--lib"]
    if profile == "release":
        cmd.append("--release")
    _run(cmd, cwd=crate_dir)
    lib_path = crate_dir / "target" / profile / _cdylib_name()
    if not lib_path.is_file():
        raise FileNotFoundError(f"Expected compiled library at {lib_path}")
    return lib_path


def _maybe_strip_lib(dst: Path, profile: str) -> None:
    """Strip unneeded symbols from copied release Linux .so after bindgen."""
    if profile != "release" or platform.system().lower() != "linux":
        return
    strip_bin = shutil.which("strip")
    if strip_bin:
        _run([strip_bin, "--strip-unneeded", str(dst)], cwd=dst.parent)


def _generate_bindings(crate_dir: Path, lib_path: Path, out_dir: Path) -> None:
    """Run uniffi-bindgen for Python and verify generated bindings."""
    out_dir.mkdir(parents=True, exist_ok=True)
    py_out = out_dir / "radio_core.py"
    py_out.unlink(missing_ok=True)
    _run(
        [
            "cargo",
            "run",
            "--release",
            "-p",
            "uniffi-bindgen",
            "--",
            "generate",
            "--library",
            str(lib_path),
            "--language",
            "python",
            "--out-dir",
            str(out_dir),
        ],
        cwd=crate_dir,
    )
    if not py_out.is_file() or py_out.stat().st_size == 0:
        raise RuntimeError(f"Empty or missing UniFFI output: {py_out}")


def _install_runtime_lib(lib_path: Path, out_dir: Path, profile: str) -> None:
    """Copy compiled shared library, strip release symbols, mark package."""
    dst = Path(shutil.copy2(lib_path, out_dir / lib_path.name))
    _maybe_strip_lib(dst, profile)
    (out_dir / "__init__.py").touch(exist_ok=True)
    print(f"Generated Python bindings in {out_dir}")


def main() -> int:
    """Compile radio_core and output Python bindings into radio_core_py/."""
    base_dir = Path(__file__).resolve().parent.parent
    crate_dir, out_dir = base_dir / "radio_core", base_dir / "radio_core_py"
    profile = "debug" if "--debug" in sys.argv else "release"
    lib_path = _build_cdylib(crate_dir, profile)
    _generate_bindings(crate_dir, lib_path, out_dir)
    _install_runtime_lib(lib_path, out_dir, profile)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
