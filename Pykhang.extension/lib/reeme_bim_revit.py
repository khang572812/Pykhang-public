# -*- coding: utf-8 -*-
"""Revit/IronPython runner for REEMEBIM v1 packaging via reeme-bim.exe."""
import json
import os
import time

from System.Diagnostics import Process, ProcessStartInfo
from System.IO import File
from System.Text import Encoding

import reeme_bim
import reeme_glb_revit

POLL_MS = 200


def _start_info(args):
    info = ProcessStartInfo(args[0])
    info.UseShellExecute = False
    info.CreateNoWindow = True
    info.RedirectStandardOutput = True
    info.RedirectStandardError = True
    info.StandardOutputEncoding = Encoding.UTF8
    info.StandardErrorEncoding = Encoding.UTF8
    for arg in args[1:]:
        info.ArgumentList.Add(arg)
    return info


def _remove_quiet(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def pack_reemebim(cli, raw_glb, target_path, source_name, progress=None, cancelled=None):
    """Run `reeme-bim.exe pack-glb` + `inspect --verify` under UTF-8 .NET Process, atomically saving `target_path`."""
    tmp_path = u"{}.{}.tmp".format(target_path, os.getpid())
    _remove_quiet(tmp_path)
    try:
        proc = Process.Start(_start_info(reeme_bim.pack_args(cli, raw_glb, tmp_path, source_name)))
        try:
            err_task = proc.StandardError.ReadToEndAsync()
            while not proc.HasExited:
                while not proc.StandardOutput.EndOfStream:
                    line = proc.StandardOutput.ReadLine()
                    parsed = reeme_bim.parse_progress_line(line)
                    if parsed is not None and progress is not None:
                        progress(*parsed)
                if cancelled is not None and cancelled():
                    proc.Kill(True)
                    proc.WaitForExit()
                    raise reeme_glb_revit.Cancelled()
                time.sleep(POLL_MS / 1000.0)
            while not proc.StandardOutput.EndOfStream:
                line = proc.StandardOutput.ReadLine()
                parsed = reeme_bim.parse_progress_line(line)
                if parsed is not None and progress is not None:
                    progress(*parsed)
            proc.WaitForExit()
            err_text = err_task.Result or u""
            if proc.ExitCode != 0:
                raise RuntimeError(err_text.strip() or u"reeme-bim thoát với mã lỗi {}".format(proc.ExitCode))
        finally:
            proc.Dispose()

        if cancelled is not None and cancelled():
            raise reeme_glb_revit.Cancelled()

        verify = Process.Start(_start_info(reeme_bim.verify_args(cli, tmp_path)))
        try:
            v_out_task = verify.StandardOutput.ReadToEndAsync()
            v_err_task = verify.StandardError.ReadToEndAsync()
            verify.WaitForExit()
            if verify.ExitCode != 0:
                raise RuntimeError((v_err_task.Result or u"").strip() or u"Kiểm tra toàn vẹn REEMEBIM thất bại.")
            summary = json.loads(v_out_task.Result)
        finally:
            verify.Dispose()

        if os.path.exists(target_path):
            raise RuntimeError(u"File đích đã tồn tại: {}".format(target_path))
        File.Move(tmp_path, target_path)
        return summary
    finally:
        _remove_quiet(tmp_path)
