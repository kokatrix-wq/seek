"""Run Playwright outside the server event loop and own its process tree."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .base import ConnectorError


def windows_job(process):
    from ctypes import WinDLL, WinError, byref, sizeof, Structure, c_size_t
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LARGE_INTEGER, LPVOID, ULARGE_INTEGER

    class BasicLimits(Structure):
        _fields_ = [
            ("process_time", LARGE_INTEGER), ("job_time", LARGE_INTEGER),
            ("flags", DWORD), ("min_working_set", c_size_t),
            ("max_working_set", c_size_t), ("active_process_limit", DWORD),
            ("affinity", c_size_t), ("priority_class", DWORD),
            ("scheduling_class", DWORD),
        ]

    class ExtendedLimits(Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io_counters", ULARGE_INTEGER * 6),
            ("process_memory", c_size_t), ("job_memory", c_size_t),
            ("peak_process_memory", c_size_t), ("peak_job_memory", c_size_t),
        ]

    kernel = WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes, create.restype = (LPVOID, LPVOID), HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes, configure.restype = (HANDLE, DWORD, LPVOID, DWORD), BOOL
    assign = kernel.AssignProcessToJobObject
    assign.argtypes, assign.restype = (HANDLE, HANDLE), BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = (HANDLE,), BOOL

    handle = create(None, None)
    if not handle:
        raise WinError()
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not configure(handle, 9, byref(limits), sizeof(limits)) or not assign(
        handle, int(process._handle)
    ):
        error = WinError()
        close(handle)
        raise error
    return lambda: close(handle)


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


async def run_worker(request, timeout, on_events=None):
    with tempfile.TemporaryDirectory(prefix="seek-ft-web-") as dirname:
        folder = Path(dirname)
        input_file = folder / "request.json"
        output_file = folder / "results.jsonl"
        input_file.write_text(json.dumps(request), encoding="utf-8")
        on_windows = os.name == "nt"
        try:
            diagnostics = folder / "stderr.log"
            with diagnostics.open("wb") as error_stream:
                process = subprocess.Popen(
                    [
                        sys.executable, "-X", "utf8", "-m",
                        "backend.connectors.france_travail_web_worker",
                        str(input_file), str(output_file),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=error_stream,
                    creationflags=subprocess.CREATE_NO_WINDOW if on_windows else 0,
                    start_new_session=not on_windows,
                )
        except OSError as exc:
            raise ConnectorError(
                "Impossible de démarrer le processus France Travail (Web)."
            ) from exc
        cleanup = None
        warning = None
        position = 0
        def drain():
            nonlocal position
            if not on_events or not output_file.exists():
                return
            with output_file.open("rb") as stream:
                stream.seek(position)
                lines = []
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    lines.append(json.loads(line))
                    position += len(line)
                if lines:
                    on_events(lines)
        try:
            # The worker waits on stdin until its descendants can be cleaned up.
            cleanup = windows_job(process) if on_windows else lambda: stop_group(process)
            with process.stdin:
                process.stdin.write(b"1")
            async with asyncio.timeout(timeout):
                while process.poll() is None:
                    drain()
                    await asyncio.sleep(0.1)
            if process.returncode:
                with diagnostics.open("rb") as stream:
                    stream.seek(max(0, diagnostics.stat().st_size - 2048))
                    lines = stream.read().decode("utf-8", "replace").strip().splitlines()
                diagnostic = lines[-1][:240] if lines else "aucun diagnostic disponible"
                warning = f"Arrêt France Travail (Web), code {process.returncode} · {diagnostic}"
        except TimeoutError:
            warning = f"France Travail (Web) a atteint le délai maximal de {timeout:g} s."
        except OSError as exc:
            raise ConnectorError(
                "Impossible d’isoler le processus France Travail (Web)."
            ) from exc
        finally:
            process.stdin.close()
            if cleanup:
                cleanup()
            elif process.poll() is None:
                process.kill()
            await asyncio.to_thread(process.wait)

        events = []
        drain()
        if not on_events and output_file.exists():
            for line in output_file.read_bytes().splitlines(keepends=True):
                # A forced stop can interrupt the last write.
                if line.endswith(b"\n"):
                    events.append(json.loads(line))
        if warning:
            events.append({"warning": warning})
        return events
