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

"""Tests for the GSF execution report module: models, collector, and renderers."""

import re
from unittest.mock import patch

import pytest

from git_system_follower.errors import CLIParamsError, ParsePackageNameError
from git_system_follower.reporting.collector import ReportCollector
from git_system_follower.reporting.render import render_markdown, render_text


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from text for assertion purposes."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


# ---------------------------------------------------------------------------
# ReportCollector
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_collector_build_minimal():
    """Empty collector produces a valid minimal report."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    report = c.build()

    assert report["apiVersion"] == "1.0"
    assert report["command"] == "install"
    assert report["repo_url"] == "https://git.example.com/group/repo"
    assert report["exit_code"] == 0
    assert report["overall_status"] == "SUCCESS"
    assert report["branches"] == []
    assert report["errors"] == []
    assert "run_id" in report
    assert "started_at" in report
    assert "finished_at" in report
    assert "tool_version" in report
    assert "run_context" in report
    assert "changes_made" in report
    assert report["changes_made"] is False


@pytest.mark.unit
def test_collector_build_with_changes():
    """changes_made is True when at least one branch has change_status=changed."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="SUCCESS",
        change_status="changed",
    )
    report = c.build()

    assert report["overall_status"] == "SUCCESS"
    assert report["changes_made"] is True


@pytest.mark.unit
def test_collector_build_no_changes():
    """overall_status becomes NO_CHANGES when all branches have no_change."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="NO_CHANGE",
        change_status="no_change",
    )
    report = c.build()

    assert report["overall_status"] == "NO_CHANGES"
    assert report["changes_made"] is False


@pytest.mark.unit
def test_collector_build_failed_branch():
    """overall_status becomes FAILED when any branch has FAILED outcome."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="FAILED",
        change_status="changed",
        error="Max retries reached. Operation failed",
    )
    report = c.build()

    assert report["overall_status"] == "FAILED"
    assert report["changes_made"] is True
    assert report["errors"] == []


@pytest.mark.unit
def test_collector_add_package_to_existing_branch():
    """add_package appends to an existing branch instead of creating a duplicate."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="SUCCESS",
        change_status="changed",
    )
    c.add_package(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        name="gear",
        version="1.0",
        action="install",
        outcome="SUCCESS",
        apiVersion="1.0",
        cicd_variables={"names": ["TEST"], "managed_by_gsf": [], "managed_externally": []},
        template_variables={"NAME": "World"},
    )
    report = c.build()

    assert len(report["branches"]) == 1
    assert len(report["branches"][0]["packages"]) == 1
    pkg = report["branches"][0]["packages"][0]
    assert pkg["name"] == "gear"
    assert pkg["version"] == "1.0"
    assert pkg["apiVersion"] == "1.0"
    assert pkg["template_variables"] == {"NAME": "World"}


@pytest.mark.unit
def test_collector_add_package_creates_branch_if_missing():
    """add_package creates a branch entry with SKIPPED if none exists."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_package(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        name="gear",
        version="1.0",
        action="install",
        outcome="SUCCESS",
    )
    report = c.build()

    assert len(report["branches"]) == 1
    branch = report["branches"][0]
    assert branch["branch"] == "main"
    assert branch["action"] == "install"
    assert branch["outcome"] == "SKIPPED"
    assert branch["change_status"] == "no_change"
    assert len(branch["packages"]) == 1


@pytest.mark.unit
def test_collector_add_error():
    """add_error records the error and marks overall as FAILED."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_error("Branch test-report not found")
    report = c.build()

    assert report["overall_status"] == "FAILED"
    assert report["errors"] == ["Branch test-report not found"]


# ---------------------------------------------------------------------------
# render_text
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_render_text_empty_branches():
    """Text report with no branches shows status line and no branch section."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    report = c.build()
    output = _strip_ansi(render_text(report))

    assert "git-system-follower execution report" in output
    assert "command : install" in output
    assert "status  : SUCCESS" in output
    assert "(exit code 0)" in output
    assert "repo : https://git.example.com/group/repo" in output
    assert "Run context:" in output
    assert "pid :" in output
    assert "ppid :" in output
    assert "cwd :" in output


@pytest.mark.unit
def test_render_text_no_changes_made():
    """Text report appends ', no changes made' when nothing changed."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="NO_CHANGE",
        change_status="no_change",
    )
    report = c.build()
    output = _strip_ansi(render_text(report))

    assert "(exit code 0), no changes made" in output


@pytest.mark.unit
def test_render_text_branch_failed():
    """Text report shows branch details with FAIL outcome and error."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="FAILED",
        change_status="changed",
        error="Max retries reached. Operation failed",
    )
    report = c.build()
    output = _strip_ansi(render_text(report))

    assert "[main]" in output
    assert "outcome : FAIL" in output
    assert "state_changed : changed" in output
    assert "pipeline : no pipeline triggered" in output
    assert "cicd_variables : none" in output
    assert "template_variables : none" in output
    assert "error : Max retries reached. Operation failed" in output


@pytest.mark.unit
def test_render_text_with_pipeline():
    """Text report shows pipeline URL and status when present."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="SUCCESS",
        change_status="changed",
        merge_request_url="https://git.example.com/group/repo/-/merge_requests/1490",
        merge_status="merged",
        pipeline_url="https://git.example.com/group/repo/-/pipelines/18362005",
        pipeline_status="failed",
    )
    report = c.build()
    output = _strip_ansi(render_text(report))

    assert "merge_request : https://git.example.com/group/repo/-/merge_requests/1490" in output
    assert "merge_status : merged" in output
    assert "pipeline : https://git.example.com/group/repo/-/pipelines/18362005" in output
    assert "pipeline_status : failed" in output


@pytest.mark.unit
def test_render_text_variables():
    """Text report shows cicd_variables and template_variables."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="SUCCESS",
        change_status="changed",
        cicd_variables={
            "names": ["TEST"],
            "managed_by_gsf": [],
            "managed_externally": ["EXTERNAL_VAR"],
        },
        template_variables={"NAME": "World", "TAGS": "NETCRACKER"},
    )
    report = c.build()
    output = _strip_ansi(render_text(report))

    assert "cicd_variables :  (managed_externally: EXTERNAL_VAR)" in output
    assert "template_variables : NAME: World, TAGS: NETCRACKER" in output


# ---------------------------------------------------------------------------
# render_markdown
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_render_markdown_empty_branches():
    """Markdown report with no branches shows no ## Branches section."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    report = c.build()
    output = render_markdown(report)

    assert "# git-system-follower Execution Report" in output
    assert "- **Command:** install" in output
    assert "- **Repository:** https://git.example.com/group/repo" in output
    assert "- **Overall status:** SUCCESS" in output
    assert "- **Exit code:** 0" in output
    assert "## Run context" in output
    assert "| PID | PPID | CWD |" in output
    assert "## Branches" not in output


@pytest.mark.unit
def test_render_markdown_with_branches():
    """Markdown report shows branch table, packages table, and variables tables."""
    c = ReportCollector(command="install", repo_url="https://git.example.com/group/repo")
    c.add_branch(
        repo_url="https://git.example.com/group/repo",
        branch="main",
        action="install",
        outcome="SUCCESS",
        change_status="changed",
        merge_request_url="https://git.example.com/group/repo/-/merge_requests/1490",
        merge_status="merged",
        pipeline_url="https://git.example.com/group/repo/-/pipelines/18362005",
        pipeline_status="success",
    )
    report = c.build()
    output = render_markdown(report)

    assert "## Branches" in output
    assert "| Branch | Action | Outcome | State Changed | MR | Pipeline |" in output
    expected_row = ("| main | install | SUCCESS | changed | "
                    "[merged](https://git.example.com/group/repo/-/merge_requests/1490) | "
                    "[success](https://git.example.com/group/repo/-/pipelines/18362005) |")
    assert expected_row in output
    assert "### Packages" in output
    assert "### CI/CD Variables" in output
    assert "### Template Variables" in output


# ---------------------------------------------------------------------------
# Errors render cleanly (no stack trace)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_cli_params_error_is_click_exception():
    """CLIParamsError is a ClickException so Click renders it cleanly."""
    from click import ClickException

    err = CLIParamsError("Branch is required")
    assert isinstance(err, ClickException)
    assert err.exit_code == 1


@pytest.mark.unit
def test_parse_package_name_error_is_click_exception():
    """ParsePackageNameError inherits from CLIParamsError."""
    from click import ClickException

    err = ParsePackageNameError("Failed to parse not-a-gear")
    assert isinstance(err, ClickException)
    assert isinstance(err, CLIParamsError)
    assert err.exit_code == 1


@pytest.mark.unit
def test_cli_params_error_show_logs_and_exits():
    """CLIParamsError.show() logs via logger.error and calls sys.exit(1)."""
    err = CLIParamsError("Branch is required. Use -b/--branch or set CI_DEFAULT_BRANCH environment variable")
    expected_msg = "Branch is required. Use -b/--branch or set CI_DEFAULT_BRANCH environment variable"

    with patch("git_system_follower.logger.logger.error") as mock_error, \
         patch("sys.exit") as mock_exit:
        err.show()

    mock_error.assert_called_once_with(expected_msg)
    mock_exit.assert_called_once_with(1)


@pytest.mark.unit
def test_parse_package_name_error_show_logs_and_exits():
    """ParsePackageNameError.show() inherits from CLIParamsError."""
    err = ParsePackageNameError("Failed to determine package type of \"not-a-gear\"")
    expected_msg = 'Failed to determine package type of "not-a-gear"'

    with patch("git_system_follower.logger.logger.error") as mock_error, \
         patch("sys.exit") as mock_exit:
        err.show()

    mock_error.assert_called_once_with(expected_msg)
    mock_exit.assert_called_once_with(1)
