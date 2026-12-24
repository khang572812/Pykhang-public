# -*- coding: utf-8 -*-
"""Pure helpers for direct REEMEBIM v1 (.reemebim) export from Pykhang.

IronPython 2.7 + CPython 3 compatible. No Revit imports so pytest can test it directly.
"""
import json
import os
import re
import shutil
import subprocess

CLI_SUBPATH = os.path.join("Pykhang", "tools", "reeme-bim", "v1", "reeme-bim.exe")
INSTALLED_VIEWER_CLI = os.path.join("REEME BIM VIEW", "reemebim", "reeme-bim.exe")
DEV_REPO_CLI = os.path.join("D:\\07. REEME BIM VIEW", "viewer", "reemebim-cli", "target", "dist", "reeme-bim.exe")


def output_name(document_title, view_name, stamp):
    """`<model>_<view>_<stamp>.reemebim` with Windows-unsafe characters replaced by `-`."""
    def clean(text):
        return re.sub(r'[\\/:*?"<>|{}\s]+', "-", text or "").strip("-") or "view"
    return u"{}_{}_{}.reemebim".format(clean(document_title), clean(view_name), stamp)


def unique_target_path(folder, filename, exists=os.path.exists):
    """Return a non-existing `.reemebim` path under `folder`, appending `_1`, `_2` if needed."""
    candidate = os.path.join(folder, filename)
    if not exists(candidate):
        return candidate
    stem = filename[:-9] if filename.lower().endswith(".reemebim") else filename
    number = 1
    while True:
        candidate = os.path.join(folder, u"{}_{}.reemebim".format(stem, number))
        if not exists(candidate):
            return candidate
        number += 1


def find_cli(env=None, exists=os.path.isfile):
    """Locate `reeme-bim.exe` from env override, AppData Pykhang tools, installed viewer, or dev repo."""
    environ = os.environ if env is None else env
    override = (environ.get("REEME_BIM_CLI") or "").strip()
    if override:
        if override.lower() == "off":
            return None
        return override if exists(override) else None
    candidates = []
    appdata = environ.get("APPDATA") or ""
    if appdata:
        candidates.append(os.path.join(appdata, CLI_SUBPATH))
    local_appdata = environ.get("LOCALAPPDATA") or ""
    if local_appdata:
        candidates.append(os.path.join(local_appdata, "Programs", INSTALLED_VIEWER_CLI))
    candidates.append(DEV_REPO_CLI)
    for path in candidates:
        if exists(path):
            return path
    return None


def pack_args(cli, raw_glb, tmp_output, source_name):
    return [
        cli,
        "pack-glb",
        "--input",
        raw_glb,
        "--output",
        tmp_output,
        "--source-name",
        source_name,
        "--progress-json",
    ]


def verify_args(cli, reemebim_path):
    return [cli, "inspect", reemebim_path, "--verify"]


def parse_progress_line(line):
    """Parse one `--progress-json` stdout line -> `(phase, done, total)` or `None`."""
    text = (line or "").strip()
    if not text or not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return (
        data.get("phase") or "",
        int(data.get("done", 0) or 0),
        int(data.get("total", 0) or 0),
    )


def _remove_quiet(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def pack_glb_subprocess(cli, raw_glb, target_path, source_name, on_progress=None, cancelled=None):
    """CPython/standard-subprocess pack + verify helper with atomic move and `.tmp` cleanup."""
    tmp_path = u"{}.{}.tmp".format(target_path, os.getpid())
    _remove_quiet(tmp_path)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            pack_args(cli, raw_glb, tmp_path, source_name),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        if proc.stdout is not None:
            while True:
                if cancelled is not None and cancelled():
                    proc.terminate()
                    proc.wait()
                    raise RuntimeError("Cancelled")
                raw_line = proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", "replace") if not isinstance(raw_line, str) else raw_line
                parsed = parse_progress_line(line)
                if parsed is not None and on_progress is not None:
                    on_progress(*parsed)
        stderr_bytes = proc.stderr.read() if proc.stderr is not None else b""
        rc = proc.wait()
        if rc != 0:
            err_text = stderr_bytes.decode("utf-8", "replace") if not isinstance(stderr_bytes, str) else stderr_bytes
            raise RuntimeError(err_text.strip() or "reeme-bim pack-glb exit {}".format(rc))

        verify = subprocess.Popen(
            verify_args(cli, tmp_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        v_out, v_err = verify.communicate()
        if verify.returncode != 0:
            v_text = v_err.decode("utf-8", "replace") if not isinstance(v_err, str) else v_err
            raise RuntimeError(v_text.strip() or "reeme-bim inspect --verify failed")
        summary_text = v_out.decode("utf-8", "replace") if not isinstance(v_out, str) else v_out
        summary = json.loads(summary_text)
        shutil.move(tmp_path, target_path)
        return summary
    finally:
        _remove_quiet(tmp_path)
