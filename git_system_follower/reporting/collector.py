# Copyright 2024-2025 NetCracker Technology Corporation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Mutable accumulator for building an :class:`ExecutionReport` during a run.

Call sites (install/uninstall flows) record per-branch and per-package outcomes
here.  The CLI owns the lifetime: create at start, record during execution,
generate in ``finally``.
"""

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from git_system_follower import __version__
from .models import ExecutionReport, BranchReport, RunContext


class ReportCollector:
    """Accumulate execution results and render them into an :class:`ExecutionReport`.

    Not a global singleton -- the CLI creates one instance per invocation so
    tests and parallel runs are isolated.
    """

    def __init__(self, command: str, run_id: Optional[str] = None, repo_url: str = "") -> None:
        self.command = command
        self.run_id = run_id or uuid4().hex
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.finished_at: Optional[str] = None
        self.exit_code = 0
        self.overall_status: str = "SUCCESS"
        self.repo_url = repo_url
        self.run_context: RunContext = {
            "pid": os.getpid(),
            "ppid": os.getppid(),
            "cwd": str(Path.cwd()),
        }
        self.branches: list[BranchReport] = []
        self.errors: list[str] = []

    # ------------------------------------------------------------------ #
    # recording helpers
    # ------------------------------------------------------------------ #
    def add_branch(
        self,
        repo_url: str,
        branch: str,
        action: str,
        outcome: str,
        *,
        change_status: str = "no_change",
        merge_request_url: Optional[str] = None,
        merge_status: Optional[str] = None,
        pipeline_url: Optional[str] = None,
        pipeline_status: Optional[str] = None,
        error: Optional[str] = None,
        cicd_variables: Optional[dict] = None,
        template_variables: Optional[dict] = None,
    ) -> BranchReport:
        entry: BranchReport = {
            "branch": branch,
            "action": action,
            "outcome": outcome,
            "change_status": change_status,
            "merge_request_url": merge_request_url,
            "merge_status": merge_status,
            "pipeline_url": pipeline_url,
            "pipeline_status": pipeline_status,
            "packages": [],
            "cicd_variables": cicd_variables,
            "template_variables": template_variables,
            "error": error,
        }
        self.branches.append(entry)
        return entry

    def add_repository(self, *args, **kwargs) -> BranchReport:
        """Backward-compatible alias for :meth:`add_branch`."""
        return self.add_branch(*args, **kwargs)

    def add_package(
        self,
        repo_url: str,
        branch: str,
        name: str,
        version: str,
        action: str,
        outcome: str,
        *,
        error: Optional[str] = None,
        apiVersion: Optional[str] = None,
        cicd_variables: Optional[dict] = None,
        template_variables: Optional[dict] = None,
    ) -> None:
        entry = next(
            (
                r
                for r in self.branches
                if r.get("branch") == branch
            ),
            None,
        )
        if entry is None:
            entry = self.add_branch(
                repo_url, branch, action, "SKIPPED", change_status="no_change"
            )
        packages = entry.setdefault("packages", [])
        packages.append(
            {
                "name": name,
                "version": version,
                "action": action,
                "outcome": outcome,
                "error": error,
                "apiVersion": apiVersion,
                "cicd_variables": cicd_variables,
                "template_variables": template_variables,
            }
        )

    def add_error(self, message: str) -> None:
        self.errors.append(message)
        if self.overall_status == "SUCCESS":
            self.overall_status = "FAILED"

    # ------------------------------------------------------------------ #
    # build
    # ------------------------------------------------------------------ #
    def build(self) -> ExecutionReport:
        self.finished_at = self.finished_at or datetime.now(timezone.utc).isoformat()
        overall = self.overall_status
        if overall == "SUCCESS" and self.branches:
            outcomes = {r.get("outcome", "SUCCESS") for r in self.branches}
            if outcomes == {"NO_CHANGE"}:
                overall = "NO_CHANGES"
            elif "FAILED" in outcomes:
                overall = "PARTIAL" if "SUCCESS" in outcomes else "FAILED"
        elif self.exit_code != 0 or self.errors:
            overall = "FAILED"
        changes_made = any(r.get("change_status") == "changed" for r in self.branches)
        return {
            "apiVersion": "1.0",
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "command": self.command,
            "tool_version": __version__,
            "repo_url": self.repo_url,
            "run_context": self.run_context,
            "exit_code": self.exit_code,
            "overall_status": overall,
            "changes_made": changes_made,
            "branches": self.branches,
            "errors": self.errors,
        }
