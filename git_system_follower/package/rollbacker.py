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
import sys

from git_system_follower.logger import logger
from git_system_follower.typings.repository import RepositoryInfo
from git_system_follower.typings.package import PackageLocalData
from git_system_follower.states import PackageState
from git_system_follower.typings.cli import ExtraParam
from git_system_follower.typings.script import ScriptResponse
from git_system_follower.package.deleter import delete
from git_system_follower.package.initer import init
from git_system_follower.package.updater import run_update_script
from git_system_follower.package.package_info import get_gear_info
from git_system_follower.package.project_metadata import initialize_metadata
from git_system_follower.package.cicd_variables import get_cicd_variables_safely
from git_system_follower.package.webhooks import get_webhooks_safely
from git_system_follower.git_api.gitlab_api import delete_tag
from git_system_follower.variables import PACKAGE_DIRNAME, SCRIPTS_DIR


__all__ = ['rollback']


def rollback(
        package: PackageLocalData, old_package: PackageLocalData, repo: RepositoryInfo, state: PackageState, *,
        created_cicd_variables: tuple[str, ...], extras: tuple[ExtraParam, ...], is_autoheal: bool,
        is_skip_force_rollback: bool, is_force: bool
) -> ScriptResponse:
    logger.info('==> Package rollback')
    if is_skip_force_rollback:
        # Safe rollback: delete the installed version then init the target.
        # This always uses init (not update), even for complex gears.
        delete(old_package, repo, state, created_cicd_variables=created_cicd_variables, created_webhooks=tuple([]),
               extras=extras, is_force=is_force)
        response = init(package, repo, state, created_cicd_variables=tuple([]), created_webhooks=tuple([]),
                       extras=extras, is_autoheal=is_autoheal, is_force=is_force)
    else:
        # Default rollback: auto-detect update for complex gears, init for simple gears.
        rollback_script = _detect_rollback_script(package, old_package)
        if rollback_script == 'update':
            response = _rollback_with_update(
                package, old_package, repo, state,
                created_cicd_variables=created_cicd_variables, extras=extras,
                is_autoheal=is_autoheal, is_skip_force_rollback=False, is_force=True
            )
        else:
            # Simple gear or complex gear without versioned scripts → forced init reinstall.
            response = init(package, repo, state, created_cicd_variables=tuple([]), created_webhooks=tuple([]),
                           extras=extras, is_autoheal=is_autoheal, is_force=True)
    _delete_release_tag_if_component(repo, old_package)
    return response


def _rollback_with_update(
        package: PackageLocalData, old_package: PackageLocalData, repo: RepositoryInfo, state: PackageState, *,
        created_cicd_variables: tuple[str, ...], extras: tuple[ExtraParam, ...], is_autoheal: bool,
        is_skip_force_rollback: bool, is_force: bool
) -> ScriptResponse:
    structure_type = get_gear_info(package['path'])['structure_type']
    if structure_type == 'simple':
        logger.error('Simple gears do not support the update rollback script. Use the init rollback script instead.')
        sys.exit(1)

    if is_skip_force_rollback:
        delete(old_package, repo, state, created_cicd_variables=created_cicd_variables, created_webhooks=tuple([]),
               extras=extras, is_force=is_force)
        effective_force = is_force
    else:
        effective_force = True
    created_cicd_variables = tuple([])
    created_webhooks = tuple([])

    script_dir = package['path'] / PACKAGE_DIRNAME / SCRIPTS_DIR / package['version']
    if not script_dir.exists():
        raise FileNotFoundError(f'Scripts directory is missing ({script_dir.absolute()})')

    workdir = Path(repo.git.working_dir)
    initialize_metadata(package, repo)
    current_version_dir = _get_version_scripts_dir(old_package)
    current_cicd_variables = get_cicd_variables_safely(repo.gitlab)
    current_webhooks = get_webhooks_safely(repo.gitlab)
    response = run_update_script(
        script_dir, workdir, repo.gitlab, current_cicd_variables, current_webhooks, state,
        current_version_dir=current_version_dir,
        created_cicd_variables=created_cicd_variables, created_webhooks=created_webhooks,
        extras=extras, is_autoheal=is_autoheal, is_force=effective_force
    )
    logger.success(
        f"Rolled back {package['name']}@{old_package['version']} -> {package['version']} using update script"
    )
    return response


def _get_version_scripts_dir(package: PackageLocalData) -> Path | None:
    """Return the versioned scripts directory, or None for simple-gear layouts."""
    version_dir = package['path'] / PACKAGE_DIRNAME / SCRIPTS_DIR / package['version']
    return version_dir if version_dir.exists() else None


def _detect_rollback_script(package: PackageLocalData, old_package: PackageLocalData | None = None) -> str:
    """Auto-detect the rollback script for a package.

    Complex gears that ship a versioned ``scripts/<version>/`` directory use the
    target version's ``update.py`` for rollback; simple gears (and complex gears
    without a versioned script directory) fall back to ``init``.

    During a gear type migration (simple <-> complex), ``init`` is used instead of
    ``update``, because ``update.py`` needs a previous versioned scripts directory as
    a baseline which does not exist across a type change.
    """
    try:
        structure_type = get_gear_info(package['path'])['structure_type']
    except Exception:
        structure_type = 'simple'

    if old_package is not None:
        try:
            old_structure_type = get_gear_info(old_package['path'])['structure_type']
        except Exception:
            old_structure_type = 'simple'
        if structure_type != old_structure_type:
            return 'init'

    if structure_type == 'complex':
        script_dir = package['path'] / PACKAGE_DIRNAME / SCRIPTS_DIR / package['version']
        if script_dir.exists():
            return 'update'


def _delete_release_tag_if_component(repo: RepositoryInfo, old_package: PackageLocalData) -> None:
    """ Remove the release tag of the rolled back (removed) version.

    Component gears publish a release tag on install; when a rollback removes that
    version, the tag must be deleted too — mirroring what `uninstall` does.
    """
    if old_package.get('subtype') != 'component':
        return
    release_version = old_package['version']
    release_name = old_package.get('name') or release_version
    try:
        delete_tag(repo.gitlab, release_version)
        logger.success(f":: Release removed {release_name}@{release_version}")
    except Exception as e:
        logger.warning(e)
