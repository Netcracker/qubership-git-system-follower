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

from pathlib import Path

import pytest
from unittest.mock import Mock, patch

from git_system_follower.package.rollbacker import rollback


@pytest.mark.unit
def test_rollback_deletes_release_tag_for_component():
    package = {"name": "comp", "version": "1.0.0"}
    old_package = {"name": "comp", "version": "2.0.0", "subtype": "component"}
    repo = Mock()

    with patch("git_system_follower.package.rollbacker.delete") as mock_delete, \
            patch("git_system_follower.package.rollbacker.init", return_value={"status": "ok"}) as mock_init, \
            patch("git_system_follower.package.rollbacker.delete_tag") as mock_delete_tag:
        rollback(
            package, old_package, repo, Mock(),
            created_cicd_variables=(), extras=(), is_autoheal=False,
            is_skip_force_rollback=True, is_force=False
        )

    mock_delete.assert_called_once()
    mock_init.assert_called_once()
    mock_delete_tag.assert_called_once_with(repo.gitlab, "2.0.0")


@pytest.mark.unit
def test_rollback_does_not_delete_tag_for_non_component():
    package = {"name": "simple", "version": "0.1.0"}
    old_package = {"name": "simple", "version": "1.0.0"}

    with patch("git_system_follower.package.rollbacker.delete"), \
            patch("git_system_follower.package.rollbacker.init", return_value={"status": "ok"}), \
            patch("git_system_follower.package.rollbacker.delete_tag") as mock_delete_tag:
        rollback(
            package, old_package, Mock(), Mock(),
            created_cicd_variables=(), extras=(), is_autoheal=False,
            is_skip_force_rollback=True, is_force=False
        )

    mock_delete_tag.assert_not_called()


@pytest.mark.unit
def test_rollback_force_reinstall_still_deletes_component_release_tag():
    package = {"name": "comp", "version": "1.0.0"}
    old_package = {"name": "comp", "version": "2.0.0", "subtype": "component"}
    repo = Mock()

    with patch("git_system_follower.package.rollbacker.init", return_value={"status": "ok"}) as mock_init, \
            patch("git_system_follower.package.rollbacker.delete_tag") as mock_delete_tag:
        rollback(
            package, old_package, repo, Mock(),
            created_cicd_variables=(), extras=(), is_autoheal=False,
            is_skip_force_rollback=False, is_force=False
        )

    mock_init.assert_called_once()
    mock_delete_tag.assert_called_once_with(repo.gitlab, "2.0.0")


def _make_update_package(tmp_path: Path, name: str, version: str) -> dict:
    scripts_dir = tmp_path / "git-system-follower-package" / "scripts" / version
    scripts_dir.mkdir(parents=True)
    return {"name": name, "version": version, "path": tmp_path}


@pytest.mark.unit
def test_rollback_with_update_script_uses_target_version_update(tmp_path):
    package = _make_update_package(tmp_path, "gear", "1.0.0")
    old_package = _make_update_package(tmp_path, "gear", "2.0.0")
    repo = Mock()
    repo.git.working_dir = str(tmp_path)

    with patch("git_system_follower.package.rollbacker.get_gear_info",
               return_value={"structure_type": "complex"}), \
            patch("git_system_follower.package.rollbacker.get_cicd_variables_safely", return_value={}), \
            patch("git_system_follower.package.rollbacker.get_webhooks_safely", return_value={}), \
            patch("git_system_follower.package.rollbacker.run_update_script",
                  return_value={"status": "ok"}) as mock_update, \
            patch("git_system_follower.package.rollbacker.init") as mock_init, \
            patch("git_system_follower.package.rollbacker.delete") as mock_delete:
        response = rollback(
            package, old_package, repo, Mock(),
            created_cicd_variables=(), extras=(), is_autoheal=False,
            is_skip_force_rollback=False, is_force=False,
        )

    assert response == {"status": "ok"}
    mock_init.assert_not_called()
    mock_delete.assert_not_called()
    mock_update.assert_called_once()
    _, kwargs = mock_update.call_args
    assert kwargs["is_force"] is True
    assert kwargs["current_version_dir"] == tmp_path / "git-system-follower-package" / "scripts" / "2.0.0"


@pytest.mark.unit
def test_safe_rollback_uses_init_not_update(tmp_path):
    """--skip-force-rollback uses delete + init even for complex gears."""
    package = _make_update_package(tmp_path, "gear", "1.0.0")
    old_package = _make_update_package(tmp_path, "gear", "2.0.0")
    repo = Mock()
    repo.git.working_dir = str(tmp_path)

    with patch("git_system_follower.package.rollbacker.get_gear_info",
               return_value={"structure_type": "complex"}), \
            patch("git_system_follower.package.rollbacker.init", return_value={"status": "ok"}) as mock_init, \
            patch("git_system_follower.package.rollbacker.delete") as mock_delete, \
            patch("git_system_follower.package.rollbacker.run_update_script") as mock_update:
        response = rollback(
            package, old_package, repo, Mock(),
            created_cicd_variables=("VAR",), extras=(), is_autoheal=False,
            is_skip_force_rollback=True, is_force=True,
        )

    assert response == {"status": "ok"}
    mock_delete.assert_called_once()
    mock_init.assert_called_once()
    mock_update.assert_not_called()


@pytest.mark.unit
def test_simple_gear_auto_detect_uses_init(tmp_path):
    package = _make_update_package(tmp_path, "gear", "1.0.0")
    old_package = _make_update_package(tmp_path, "gear", "2.0.0")

    with patch("git_system_follower.package.rollbacker.get_gear_info",
               return_value={"structure_type": "simple"}), \
            patch("git_system_follower.package.rollbacker.init", return_value={"status": "ok"}) as mock_init, \
            patch("git_system_follower.package.rollbacker.run_update_script") as mock_update:
        response = rollback(
            package, old_package, Mock(), Mock(),
            created_cicd_variables=(), extras=(), is_autoheal=False,
            is_skip_force_rollback=False, is_force=False,
        )

    assert response == {"status": "ok"}
    mock_init.assert_called_once()
    mock_update.assert_not_called()
