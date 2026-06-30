from __future__ import annotations

import asyncio
from pathlib import Path

from domain.adapter_models import AdapterConfig, CommandResult


class PrivilegedCommandRunner:
    """Runs only allowlisted privileged helper commands through PolicyKit."""

    def __init__(self, helper_path: Path | str, pkexec_binary: str = "pkexec"):
        self.helper_path = Path(helper_path).resolve()
        self.pkexec_binary = pkexec_binary

    async def run_init_can(self, config: AdapterConfig) -> CommandResult:
        cfg = config.validated()
        command = (
            self.pkexec_binary,
            str(self.helper_path),
            cfg.interface,
            str(cfg.bitrate),
            str(cfg.restart_ms),
            cfg.loopback_arg,
        )

        if not self.helper_path.exists():
            return CommandResult(command=command, returncode=127, stderr=f"helper not found: {self.helper_path}")

        return await self._run(command)

    async def run_down_can(self, config: AdapterConfig) -> CommandResult:
        cfg = config.validated()
        command = (
            self.pkexec_binary,
            str(self.helper_path),
            "down",
            cfg.interface,
        )

        if not self.helper_path.exists():
            return CommandResult(command=command, returncode=127, stderr=f"helper not found: {self.helper_path}")

        return await self._run(command)

    async def _run(self, command: tuple[str, ...]) -> CommandResult:
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            return CommandResult(command=command, returncode=127, stderr=str(exc))

        stdout_bytes, stderr_bytes = await process.communicate()
        return CommandResult(
            command=command,
            returncode=process.returncode or 0,
            stdout=stdout_bytes.decode(errors="replace"),
            stderr=stderr_bytes.decode(errors="replace"),
        )
