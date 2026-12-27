"""Run native document converters without network access or service secrets."""

import logging
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class SandboxExecutor:
    def __init__(self, default_timeout: int = 60):
        self.default_timeout = default_timeout

    def execute_in_sandbox(self, cmd: list[str]) -> tuple:
        if sys.platform == "win32":
            return self._portable_office(cmd)
        if sys.platform == "linux":
            launcher = [
                sys.executable,
                "-I",
                "-S",
                str(Path(__file__).with_name("offline_exec.py")),
            ]
        elif sys.platform == "darwin":
            launcher = [
                "/usr/bin/sandbox-exec",
                "-p",
                "(version 1)(allow default)(deny network*)",
            ]
        else:
            raise RuntimeError(
                "Offline document conversion is unavailable on this platform"
            )
        with tempfile.TemporaryDirectory() as home:
            env = {
                k: os.environ[k]
                for k in ("PATH", "LANG", "LC_ALL", "TZ", "OPENSSL_armcap")
                if k in os.environ
            }
            env.update(
                HOME=home, TMPDIR=home, XDG_CACHE_HOME=home, XDG_CONFIG_HOME=home
            )
            return self._run(launcher + cmd, env)

    def _portable_office(self, cmd):
        # Only the bundled converter. No shell, no interactive Office, no service credentials.
        from urllib.parse import urlsplit, unquote
        base = Path(os.environ["WEKNORA_ROOT"]).resolve()
        exe = base / "runtime/office/program/soffice.com"
        tmp = (base / "cache/tmp").resolve()
        if (len(cmd) != 8 or Path(cmd[0]).resolve() != exe or cmd[1] != "--headless"
            or not cmd[2].startswith("-env:UserInstallation=file:///") or cmd[3] != "--convert-to"
            or cmd[4] not in {"docx","xlsx","pptx"} or cmd[5] != "--outdir"):
            raise RuntimeError("Unsupported portable conversion")
        profile = Path(unquote(urlsplit(cmd[2].split("=",1)[1]).path).lstrip("/")).resolve()
        for p in (profile, Path(cmd[6]).resolve(), Path(cmd[7]).resolve()):
            if not p.is_relative_to(tmp) or p == tmp:
                raise RuntimeError("Converter path must be in the private temporary directory")
        prefs = profile / "user"
        prefs.mkdir(parents=True,exist_ok=True)
        (prefs / "registrymodifications.xcu").write_text('''<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/org.openoffice.Office.Jobs:Job['UpdateCheck']/Arguments"><prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>''',encoding='utf8')
        env = {k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","TEMP","TMP","PATH","APPDATA","LOCALAPPDATA","USERPROFILE") if k in os.environ}
        env.update(SAL_DISABLESKIA="1", SAL_DISABLE_OPENCL="1",SAL_DISABLE_JAVA="1")
        from .winconvert import convert
        return convert([cmd[0],"--norestore","--nodefault","--nofirststartwizard",*cmd[1:]],
                       profile,env,min(60,self.default_timeout))

    def _run(self, cmd, env):
        is_posix = os.name == "posix"
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            # On POSIX, start a fresh group so a timed-out command can be
            # terminated together with children it spawned (e.g. soffice.bin).
            start_new_session=is_posix,
        )
        # On POSIX start_new_session makes the direct child the group leader, so
        # retain this ID even if the direct child exits before cleanup starts.
        process_group_id = process.pid if is_posix else None

        try:
            stdout, stderr = process.communicate(timeout=self.default_timeout)
            return stdout, stderr, process.returncode
        except subprocess.TimeoutExpired:
            # Terminate the POSIX process group (or the direct child elsewhere),
            # then reap with a bounded wait. Do not drain pipes here:
            # communicate() waits for EOF and can hang if a descendant left
            # the group (setsid) or otherwise kept a PIPE writer open.
            try:
                self._kill_timed_out_command(process, process_group_id)
            finally:
                self._reap_timed_out_process(process)
            raise RuntimeError(
                f"Command execution timeout after {self.default_timeout} seconds"
            )

    def _kill_timed_out_command(
        self, process: subprocess.Popen, process_group_id: Optional[int]
    ) -> None:
        if process_group_id is None:
            try:
                process.kill()
            except OSError:
                pass
            return

        self._signal_process_group(process_group_id, signal.SIGTERM)
        grace_period = 0.5
        grace_deadline = time.monotonic() + grace_period
        try:
            process.wait(timeout=grace_period)
        except subprocess.TimeoutExpired:
            pass
        remaining_grace_period = grace_deadline - time.monotonic()
        if remaining_grace_period > 0:
            time.sleep(remaining_grace_period)
        # The direct child can exit after SIGTERM while a descendant
        # ignores it. Always finish the grace period with SIGKILL.
        self._signal_process_group(process_group_id, signal.SIGKILL)

    @staticmethod
    def _signal_process_group(process_group_id: int, sig: int) -> None:
        try:
            os.killpg(process_group_id, sig)
        except OSError:
            pass

    @staticmethod
    def _reap_timed_out_process(
        process: subprocess.Popen, timeout: float = 1.0
    ) -> None:
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                logger.warning(
                    "Timed-out command pid=%s did not exit after SIGKILL",
                    process.pid,
                )
        finally:
            for pipe in (process.stdout, process.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
