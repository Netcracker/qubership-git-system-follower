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

"""Typed models for the GSF execution report.

These models are data-only (no ANSI/color formatting) so they can be rendered
into multiple outputs (JSON artifact, text log, markdown) without leaking
presentation into the domain layer.
"""

from typing import Literal, Optional, TypedDict

REPORT_SCHEMA_VERSION = "1.0"


class RunContext(TypedDict):
    """Process context captured at the start of a GSF CLI run."""

    pid: int
    ppid: int
    cwd: str


class PackageReport(TypedDict, total=False):
    """Status of a single package/component within a repository run."""

    name: str
    version: str
    action: str  # install | uninstall | rollback
    outcome: Literal["SUCCESS", "FAILED", "NO_CHANGE", "SKIPPED"]
    apiVersion: Optional[str]  # Package descriptor apiVersion (e.g. v1, v2)
    error: Optional[str]
    cicd_variables: Optional[dict]  # CI/CD variables info
    template_variables: Optional[dict]  # Template variables {key: value}


class BranchReport(TypedDict, total=False):
    """Status of updates performed against a single repository branch."""

    branch: str
    action: str  # install | uninstall | ..
    outcome: Literal["SUCCESS", "FAILED", "NO_CHANGE", "SKIPPED"]
    change_status: Literal["changed", "no_change"]
    merge_request_url: Optional[str]
    merge_status: Optional[str]
    pipeline_url: Optional[str]
    pipeline_status: Optional[str]
    packages: list[PackageReport]
    cicd_variables: Optional[dict]  # CI/CD variables info
    template_variables: Optional[dict]  # Template variables {key: value}
    error: Optional[str]


class ExecutionReport(TypedDict, total=False):
    """Top-level execution report produced once per GSF CLI invocation."""

    apiVersion: str
    run_id: str
    started_at: str
    finished_at: str
    command: str  # install | uninstall | download | ..
    tool_version: str
    repo_url: str
    run_context: RunContext
    exit_code: int
    overall_status: Literal["SUCCESS", "FAILED", "PARTIAL", "NO_CHANGES"]
    changes_made: bool
    branches: list[BranchReport]
    errors: list[str]
