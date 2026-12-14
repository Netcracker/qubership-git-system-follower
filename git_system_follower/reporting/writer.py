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

"""Write the execution report to a JSON file."""

import json
import logging
from pathlib import Path

from git_system_follower.logger import logger
from .models import ExecutionReport


DEFAULT_REPORT_PATH = Path(".git-system-follower") / "gsf-execution-report.json"


def _fill_defaults(obj):
    """Recursively replace None values with meaningful defaults, keeping all keys."""
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            if v is None:
                if k == "error":
                    result[k] = "No errors"
                elif k == "pipeline_url":
                    result[k] = "no pipeline triggered"
                elif k == "pipeline_status":
                    result[k] = "no pipeline triggered"
                elif k == "merge_request_url":
                    result[k] = "no merge request"
                elif k == "merge_status":
                    result[k] = "no merge request"
                else:
                    result[k] = ""
            else:
                result[k] = _fill_defaults(v)
        return result
    if isinstance(obj, list):
        return [_fill_defaults(v) for v in obj]
    return obj


def write_report(report: ExecutionReport, path: Path = DEFAULT_REPORT_PATH) -> Path:
    """Write <report> as indented JSON to <path> and return <path>."""
    path.parent.mkdir(parents=True, exist_ok=True)
    filled_report = _fill_defaults(report)
    model_json = json.dumps(filled_report, indent=2)
    logging.debug(model_json)
    path.write_text(model_json, encoding="utf-8")
    logger.info(f"Execution report written to '{path}'.")
    return path
