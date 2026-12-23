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

"""Human-readable renderers for an :class:`ExecutionReport`.

These produce text (for pipeline logs) and markdown (for CI step summaries /
docs).  Formatting lives here only -- the data models stay presentation-free.
"""

from outlify.style import Colors
from typing import Optional

from .models import ExecutionReport, BranchReport, PackageReport


def _color_outcome(outcome: str) -> str:
    """Return outcome text wrapped in ANSI color."""
    color_map = {
        "SUCCESS": Colors.green,
        "FAILED": Colors.red,
        "NO_CHANGE": Colors.gray,
        "SKIPPED": Colors.gray,
    }
    color = color_map.get(outcome, Colors.reset)
    return f"{color}{_outcome_icon(outcome)}{Colors.reset}"


def _color_status(status: str) -> str:
    """Return overall status text wrapped in ANSI color."""
    color_map = {
        "SUCCESS": Colors.green,
        "FAILED": Colors.red,
        "PARTIAL": Colors.orange if hasattr(Colors, 'orange') else Colors.yellow,
        "NO_CHANGES": Colors.gray,
    }
    color = color_map.get(status, Colors.reset)
    return f"{color}{status}{Colors.reset}"


def _kv(key: str, value: str) -> str:
    """Return a key : value pair with the key in cyan."""
    return f"{Colors.cyan}{key}{Colors.reset} : {value}"


def _outcome_icon(outcome: str) -> str:
    return {
        "SUCCESS": "OK",
        "FAILED": "FAIL",
        "NO_CHANGE": "no-change",
        "SKIPPED": "skipped",
    }.get(outcome, outcome)


def _format_cicd_variables(cicd_variables: Optional[dict], include_count: bool = False) -> str:
    """Render CI/CD variables as 'names (managed_by_gsf: ..., managed_externally: ...)'."""
    if not cicd_variables:
        return "none"
    names = cicd_variables.get("names", [])
    if not names:
        return "none"
    managed_by_gsf = cicd_variables.get("managed_by_gsf", [])
    managed_externally = cicd_variables.get("managed_externally", [])
    parts = [', '.join(names) if names else 'none']
    if include_count:
        parts[0] = f"{len(names)} variable(s): " + parts[0]
    if managed_by_gsf:
        parts.append(f"managed_by_gsf: {', '.join(managed_by_gsf)}")
    if managed_externally:
        parts.append(f"managed_externally: {', '.join(managed_externally)}")
    return ' (' + ', '.join(parts[1:]) + ')' if len(parts) > 1 else parts[0]


def _render_package_lines(pkg: PackageReport, *, branch_action: str = "", branch_outcome: str = "") -> list[str]:
    """Render key : value lines for a single package."""
    lines: list[str] = []
    pkg_name = f"{pkg.get('name')}@{pkg.get('version')}"
    lines.append(f"    {_kv('package', pkg_name)}")
    pkg_action = str(pkg.get("action", ""))
    pkg_outcome = str(pkg.get("outcome", ""))
    if pkg_action and pkg_action != branch_action:
        lines.append(f"    {_kv('action', pkg_action)}")
    if pkg_outcome and pkg_outcome != branch_outcome:
        lines.append(f"    {_kv('outcome', _color_outcome(pkg_outcome))}")
    if pkg.get("apiVersion"):
        lines.append(f"    {_kv('apiVersion', pkg.get('apiVersion'))}")

    lines.append(f"    {_kv('cicd_variables', _format_cicd_variables(pkg.get('cicd_variables')))}")

    pkg_tv = pkg.get("template_variables")
    if pkg_tv:
        lines.append(f"    {_kv('template_variables', ', '.join(f'{k}: {v}' for k, v in pkg_tv.items()))}")
    else:
        lines.append(f"    {_kv('template_variables', 'none')}")
    if pkg.get("error"):
        lines.append(f"    {_kv('error', Colors.red + pkg.get('error') + Colors.reset)}")
    return lines


def _render_branch_lines(branch: BranchReport, repo_url: str) -> list[str]:
    """Render key : value lines for a single branch."""
    lines: list[str] = []
    lines.append(f"- {Colors.blue}{repo_url}{Colors.reset} [{branch.get('branch')}]")
    lines.append(f"    {_kv('action', branch.get('action'))}")
    lines.append(f"    {_kv('outcome', _color_outcome(branch.get('outcome', '')))}")
    lines.append(f"    {_kv('state_changed', branch.get('change_status'))}")
    if branch.get("merge_request_url"):
        lines.append(f"    {_kv('merge_request', branch.get('merge_request_url'))}")
        if branch.get("merge_status"):
            lines.append(f"    {_kv('merge_status', branch.get('merge_status'))}")
    pipeline_url = branch.get("pipeline_url")
    pipeline_status = branch.get("pipeline_status")
    if pipeline_url:
        lines.append(f"    {_kv('pipeline', pipeline_url)}")
        if pipeline_status:
            lines.append(f"    {_kv('pipeline_status', pipeline_status)}")
    else:
        lines.append(f"    {_kv('pipeline', 'no pipeline triggered')}")
    packages = branch.get("packages", [])
    for pkg in packages:
        lines.extend(_render_package_lines(
            pkg,
            branch_action=str(branch.get("action", "")),
            branch_outcome=str(branch.get("outcome", "")),
        ))

    # Show branch-level variables when there are no package lines (e.g. early failure)
    # to avoid duplicating the same fields shown per package.
    if not packages:
        cicd_text = _format_cicd_variables(
            branch.get("cicd_variables"), include_count=True
        )
        lines.append(f"    {_kv('cicd_variables', cicd_text)}")
        branch_tv = branch.get("template_variables")
        if branch_tv:
            lines.append(f"    {_kv('template_variables', ', '.join(f'{k}: {v}' for k, v in branch_tv.items()))}")
        else:
            lines.append(f"    {_kv('template_variables', 'none')}")
    if branch.get("error"):
        lines.append(f"    {_kv('error', Colors.red + branch.get('error') + Colors.reset)}")
    else:
        lines.append(f"    {_kv('error', Colors.green + 'No errors' + Colors.reset)}")
    return lines


def render_text(report: ExecutionReport) -> str:
    """Render a compact, deterministic summary for pipeline logs."""
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append(f"git-system-follower execution report (run {report.get('run_id')})")
    lines.append(f"  {Colors.cyan}command{Colors.reset} : {report.get('command')}")
    status_line = f"  {Colors.cyan}status{Colors.reset}  : {_color_status(report.get('overall_status'))}"
    status_line += f"  (exit code {report.get('exit_code')})"
    overall = report.get("overall_status")
    branches = report.get("branches", [])
    if report.get("exit_code") == 0 and (overall == "NO_CHANGES" or not branches):
        status_line += ", no changes made"
    lines.append(status_line)
    lines.append(f"  {Colors.cyan}started{Colors.reset} : {report.get('started_at')}")
    lines.append(f"  {Colors.cyan}finished{Colors.reset} : {report.get('finished_at')}")
    lines.append(f"  {Colors.cyan}repo{Colors.reset} : {report.get('repo_url', '')}")
    run_context = report.get("run_context", {}) or {}
    if run_context:
        lines.append("  Run context:")
        lines.append(f"    {_kv('pid', str(run_context.get('pid', '')))}")
        lines.append(f"    {_kv('ppid', str(run_context.get('ppid', '')))}")
        lines.append(f"    {_kv('cwd', str(run_context.get('cwd', '')))}")

    branches = report.get("branches", [])
    if branches:
        for branch in branches:
            lines.extend(_render_branch_lines(branch, str(report.get("repo_url", ""))))

    errors = report.get("errors", [])
    if errors:
        lines.append("-" * 72)
        lines.append("Errors:")
        for err in errors:
            lines.append(f"  - {err}")

    lines.append("=" * 72)
    return "\n".join(lines)


def render_markdown(report: ExecutionReport) -> str:
    """Render a markdown summary suitable for CI step summaries / docs."""
    lines: list[str] = []
    lines.append("# git-system-follower Execution Report")
    lines.append("")
    lines.append(f"- **Run ID:** {report.get('run_id')}")
    lines.append(f"- **Command:** {report.get('command')}")
    repo_url = report.get("repo_url")
    if repo_url:
        lines.append(f"- **Repository:** {repo_url}")
    lines.append(f"- **Overall status:** {report.get('overall_status')}")
    lines.append(f"- **Exit code:** {report.get('exit_code')}")
    lines.append(f"- **Started:** {report.get('started_at')}")
    lines.append(f"- **Finished:** {report.get('finished_at')}")
    lines.append("")
    run_context = report.get("run_context", {}) or {}
    lines.append("## Run context")
    lines.append("")
    lines.append("| PID | PPID | CWD |")
    lines.append("|---|---|---|")
    lines.append(
        f"| {run_context.get('pid', '—')} | {run_context.get('ppid', '—')} | "
        f"{run_context.get('cwd', '—')} |"
    )
    lines.append("")
    branches = report.get("branches", [])
    if branches:
        lines.append("## Branches")
        lines.append("")
        lines.append("| Branch | Action | Outcome | State Changed | MR | Pipeline |")
        lines.append("|---|---|---|---|---|---|")
        for branch in branches:
            mr_url = branch.get("merge_request_url")
            mr_status = branch.get("merge_status") or "n/a"
            mr = f"[{mr_status}]({mr_url})" if mr_url else "—"
            pipeline_url = branch.get("pipeline_url")
            pipeline_status = branch.get("pipeline_status")
            if pipeline_url:
                pipe = f"[{pipeline_status or 'n/a'}]({pipeline_url})"
            else:
                pipe = "no pipeline triggered"
            lines.append(
                f"| {branch.get('branch')} | {branch.get('action')} | "
                f"{branch.get('outcome')} | {branch.get('change_status')} | {mr} | {pipe} |"
            )
        lines.append("")
        lines.append("### Packages")
        lines.append("")
        lines.append("| Branch | Package | Action | Outcome | apiVersion | Template Variables | Error |")
        lines.append("|---|---|---|---|---|---|---|")
        for branch in branches:
            for pkg in branch.get("packages", []):
                pkg_name = f"{pkg.get('name')}@{pkg.get('version')}"
                api_ver = pkg.get("apiVersion") or "—"
                tv = pkg.get("template_variables")
                tv_str = ', '.join(f'{k}: {v}' for k, v in tv.items()) if tv else "—"
                err = pkg.get("error") or "No errors"
                lines.append(
                    f"| {branch.get('branch')} | {pkg_name} | "
                    f"{pkg.get('action')} | {pkg.get('outcome')} | {api_ver} | {tv_str} | {err} |"
                )
        lines.append("")
        lines.append("### CI/CD Variables")
        lines.append("")
        lines.append("| Branch | Variable Names | Managed by GSF | Managed Externally |")
        lines.append("|---|---|---|---|")
        has_cicd = False
        for branch in branches:
            cv = branch.get("cicd_variables")
            if cv:
                has_cicd = True
                names = cv.get("names", [])
                managed_by_gsf = cv.get("managed_by_gsf", [])
                managed_externally = cv.get("managed_externally", [])
                lines.append(
                    f"| {branch.get('branch')} | "
                    f"{', '.join(names) if names else '—'} | "
                    f"{', '.join(managed_by_gsf) if managed_by_gsf else '—'} | "
                    f"{', '.join(managed_externally) if managed_externally else '—'} |"
                )
        if not has_cicd:
            lines.append("| — | No CI/CD variables | — | — |")
        lines.append("")
        lines.append("### Template Variables")
        lines.append("")
        lines.append("| Branch | Template Variables |")
        lines.append("|---|---|")
        has_tv = False
        for branch in branches:
            tv = branch.get("template_variables")
            if tv:
                has_tv = True
                tv_str = ', '.join(f'{k}: {v}' for k, v in tv.items())
                lines.append(f"| {branch.get('branch')} | {tv_str} |")
        if not has_tv:
            lines.append("| — | No template variables |")
    errors = report.get("errors", [])
    if errors:
        lines.append("")
        lines.append("## Errors")
        lines.append("")
        for err in errors:
            lines.append(f"- {err}")
    return "\n".join(lines)
