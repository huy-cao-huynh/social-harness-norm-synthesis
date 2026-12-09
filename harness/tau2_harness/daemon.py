"""One worker's sharnessd: its database, its process, and a client identity per task.

Each task runs in its own conversation, so it gets its own client subject: an
instance a failed task leaves open can never block the next task. Subjects
carry a prefix unique to the run and worker, so a client name, which the daemon
derives from the subject, identifies one conversation across all workers and
runs.

Local tokens are fixed when the daemon starts and expire an hour later, so the
daemon is restarted with a fresh batch of subjects and tokens when the batch runs out or
the generation is GENERATION_SECONDS old. The check runs only when a task
starts, so GENERATION_SECONDS leaves room for the longest simulation to finish
inside the hour. Restarts keep the database, so every
conversation of the run stays in it until export.

Tokens live only in the daemon's environment and this process's memory; the
settings file names the variables that hold them.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from tau2_harness.mcp_client import McpClient

SERVER_SUBJECT = "server"
GENERATION_SECONDS = 40 * 60


@dataclass
class ClientIdentity:
    """A task's client: its subject, agent name and MCP session."""

    subject: str
    name: str
    client: McpClient


class WorkerDaemon:
    """Owns one worker's database and the daemon generations that serve it."""

    def __init__(
        self,
        *,
        sharnessd: Path,
        norms_dir: Path,
        port: int,
        database: str,
        work_dir: Path,
        subjects_per_generation: int = 50,
        subject_prefix: str = "t",
        decision_provider: dict | None = None,
    ):
        self.sharnessd = sharnessd
        self.norms_dir = norms_dir
        self.port = port
        self.database = database
        self.work_dir = work_dir
        self.subjects_per_generation = subjects_per_generation
        self.subject_prefix = subject_prefix
        self.decision_provider = decision_provider
        self.url = f"http://127.0.0.1:{port}/mcp"
        self._process: subprocess.Popen | None = None
        self._generation = 0
        self._started_at = 0.0
        self._next_subject = 1
        self._unused: list[str] = []
        self._tokens: dict[str, str] = {}
        self._server: McpClient | None = None

    @property
    def database_url(self) -> str:
        user = os.environ.get("PGUSER", getpass.getuser())
        host = os.environ.get("PGHOST", "localhost")
        port = os.environ.get("PGPORT", "5432")
        return f"postgres://{user}@{host}:{port}/{self.database}"

    def start(self) -> None:
        """Creates the worker's database, which must not exist yet, and starts a generation."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["createdb", self.database], check=True)
        self._launch()

    def server(self) -> McpClient:
        assert self._server is not None, "the daemon is not running"
        return self._server

    def new_client(self) -> ClientIdentity:
        """Gives the next task a fresh client identity, restarting the daemon if needed."""
        age = time.monotonic() - self._started_at
        if not self._unused or age > GENERATION_SECONDS:
            self._stop_process()
            self._launch()
        subject = self._unused.pop(0)
        client = McpClient(self.url, self._tokens[subject])
        name = client.call_ok("status")["agentName"]
        return ClientIdentity(subject=subject, name=name, client=client)

    def stop(self) -> None:
        self._stop_process()

    def discard(self) -> None:
        """Stops the daemon and drops its database without exporting it."""
        self._stop_process()
        subprocess.run(["dropdb", "--if-exists", self.database], check=False)

    def export(self, dest: Path, drop: bool = True) -> None:
        """Writes messages.csv and firewall_checks.jsonl to dest, then drops the database."""
        dest.mkdir(parents=True, exist_ok=True)
        messages = dest / "messages.csv"
        subprocess.run(
            ["psql", "-q", "-d", self.database, "-c",
             f"\\copy (select * from messages order by sequence) to '{messages}' csv header"],
            check=True,
        )
        with open(dest / "firewall_checks.jsonl", "w") as out:
            subprocess.run(
                ["psql", "-q", "-At", "-d", self.database, "-c",
                 "select record from firewall_checks order by sequence"],
                check=True, stdout=out,
            )
        if drop:
            subprocess.run(["dropdb", self.database], check=True)

    def _launch(self) -> None:
        self._generation += 1
        subjects = [
            f"{self.subject_prefix}-t{n:05d}" for n in range(
                self._next_subject, self._next_subject + self.subjects_per_generation
            )
        ]
        self._next_subject += self.subjects_per_generation
        self._tokens = {s: secrets.token_hex(24) for s in [SERVER_SUBJECT, *subjects]}
        token_env = {
            s: f"SHARNESS_TOKEN_{re.sub(r'[^A-Z0-9]', '_', s.upper())}" for s in self._tokens
        }
        settings = {
            "host": "127.0.0.1",
            "port": self.port,
            "authentication": {"mode": "local", "tokenEnvBySubject": token_env},
            "serverAgent": {"name": "server", "subject": SERVER_SUBJECT},
            "normsDirectory": str(self.norms_dir),
        }
        if self.decision_provider is not None:
            # Its key reaches the daemon as SHARNESS_DECISION_PROVIDER_KEY, inherited
            # from this process's environment.
            settings["decisionProvider"] = self.decision_provider
        settings_path = self.work_dir / "settings.json"
        settings_path.write_text(json.dumps(settings, indent=2) + "\n")
        env = {
            **os.environ,
            "SHARNESS_CONFIG_FILE": str(settings_path),
            "SHARNESS_DATABASE_URL": self.database_url,
            **{token_env[s]: t for s, t in self._tokens.items()},
        }
        log_path = self.work_dir / f"daemon-g{self._generation}.log"
        log = open(log_path, "w")
        self._process = subprocess.Popen(
            ["node", str(self.sharnessd)], env=env, stdout=log, stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + 30
        while "listening" not in log_path.read_text():
            if self._process.poll() is not None or time.monotonic() > deadline:
                self._stop_process()
                raise RuntimeError(
                    f"sharnessd did not start on port {self.port}:\n{log_path.read_text()}"
                )
            time.sleep(0.2)
        self._started_at = time.monotonic()
        self._unused = subjects
        self._server = McpClient(self.url, self._tokens[SERVER_SUBJECT])

    def _stop_process(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._process = None
