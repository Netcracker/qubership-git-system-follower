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

"""Machine- and human-readable execution reports for GSF runs.

The report is written once per CLI invocation (default path ``gsf-execution-report.json``)
and a short human-readable summary is printed at the end of the run so both
external orchestration (via the JSON artifact) and operators (via pipeline logs)
can see the status of updated branches and packages.
"""

from .collector import ReportCollector
from .models import (
    ExecutionReport,
    PackageReport,
    BranchReport,
)
from .writer import write_report
from .render import render_text, render_markdown

__all__ = [
    'ReportCollector',
    'ExecutionReport',
    'PackageReport',
    'BranchReport',
    'write_report',
    'render_text',
    'render_markdown',
]
