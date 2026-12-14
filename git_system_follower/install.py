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

""" Module with api for `install` command """
import sys
from copy import deepcopy
from pathlib import Path
from pprint import pformat
from typing import Optional

from gitlab.v4.objects import Project

from git_system_follower.reporting.collector import ReportCollector
from outlify.list import TitledList

from git_system_follower.logger import logger
from git_system_follower.errors import InstallationError, PackageNotFoundError, PackageNamePolicyError
from git_system_follower.package.package_info import get_gear_info
from git_system_follower.typings.cli import (
    PackageCLI, PackageCLIImage, PackageCLITarGz, PackageCLISource, ExtraParam
)
from git_system_follower.typings.registry import RegistryInfo
from git_system_follower.typings.package import PackageLocalData, PackagesTo
from git_system_follower.download import download
from git_system_follower.git_api.gitlab_api import (
    get_gitlab, get_project, get_states_or_exit, create_mr, merge_mr, merge_mr_and_wait,
    wait_for_validation_pipeline, close_stale_mrs, close_mr_and_delete_branch
)
from git_system_follower.git_api.git_api import checkout_to_new_branch, push_installed_packages
from git_system_follower.git_api.utils import get_packages_str, get_git_repo
from git_system_follower.typings.repository import RepositoryInfo
from git_system_follower.states import (
    ChangeStatus, PackageState, StateFile,
    get_installed_packages, update_created_cicd_variables,
    get_all_created_webhooks
)
from git_system_follower.utils.cli import Package, get_gears
from git_system_follower.utils.retry import retry
from git_system_follower.utils.cicd_utils import capture_existing_cicd, revert_cicd_changes
from git_system_follower.utils.utility import normalized_in_string_match
from git_system_follower.utils.version_comparer import VersionComparer
from git_system_follower.package.initer import init
from git_system_follower.package.updater import update
from git_system_follower.package.rollbacker import rollback
from git_system_follower.package.permissions import (
    check_token_permissions, detect_package_requirements, reset_registered_requirements
)
from git_system_follower.typings.script import ScriptResponse

__all__ = ['install']


def _cicd_variables_from_state(state: StateFile) -> Optional[dict]:
    """Aggregate CI/CD variables info from all packages in state."""
    all_names = []
    all_managed_by_gsf = []
    all_managed_externally = []
    for pkg_state in state.get_packages():
        cv = pkg_state.get('cicd_variables', {})
        if cv:
            all_names.extend(cv.get('names', []))
            all_managed_by_gsf.extend(cv.get('managed_by_gsf', []))
            all_managed_externally.extend(cv.get('managed_externally', []))
    if not all_names:
        return None
    return {
        'names': all_names,
        'managed_by_gsf': all_managed_by_gsf,
        'managed_externally': all_managed_externally,
    }


def _cicd_variables_for_package(state: StateFile, package: PackageLocalData) -> Optional[dict]:
    """Get CI/CD variables info for a specific package from state."""
    for pkg_state in state.get_packages():
        if pkg_state.get('name') == package.get('name') and pkg_state.get('version') == package.get('version'):
            cv = pkg_state.get('cicd_variables', {})
            if cv:
                return {
                    'names': cv.get('names', []),
                    'hash': cv.get('hash', ''),
                    'managed_by_gsf': cv.get('managed_by_gsf', []),
                    'managed_externally': cv.get('managed_externally', []),
                }
    return None


def _template_variables_from_state(state: StateFile) -> Optional[dict]:
    """Aggregate template variables info from all packages in state."""
    all_vars = {}
    for pkg_state in state.get_packages():
        tv = pkg_state.get('template_variables', {})
        if tv:
            all_vars.update(tv)
    if not all_vars:
        return None
    return all_vars


def _template_variables_for_package(state: StateFile, package: PackageLocalData) -> Optional[dict]:
    """Get template variables info for a specific package from state."""
    for pkg_state in state.get_packages():
        if pkg_state.get('name') == package.get('name') and pkg_state.get('version') == package.get('version'):
            tv = pkg_state.get('template_variables', {})
            if tv:
                return tv
    return None


def install(
        packages: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        sources: tuple[str, ...], repo_url: str, branches: tuple[str, ...], token: str, *,
        extras: tuple[ExtraParam, ...], commit_message: str, username: str, user_email: str,
        registry: RegistryInfo, is_skip_force_rollback: bool, is_skip_project_description: bool,
        is_skip_project_icon: bool, is_autoheal: bool, is_force: bool,
        report_collector: Optional[ReportCollector] = None,
) -> None:
    gitlab_instance = get_gitlab(repo_url, token)
    project = get_project(gitlab_instance, repo_url)
    repo = RepositoryInfo().initialize(gitlab=project, git=get_git_repo(project, token),
            repo_url=repo_url, token=token)
    states = get_states_or_exit(project, branches,
        is_skip_project_description=is_skip_project_description,
        is_skip_project_icon=is_skip_project_icon)
    packages = get_packages(packages, states, sources, branches,
        registry=registry, is_skip_force_rollback=is_skip_force_rollback)
    logger.info(TitledList(
        [f"{package['name']}@{package['version']}" for package in packages.install],
        title='Packages'
    ))
    logger.info(TitledList(
        [f"{package['name']}@{package['version']}" for package in packages.rollback],
        title='Additional rollback packages'
    ))
    logger.info('Processing branches')
    for i, branch in enumerate(branches, 1):
        logger.info(f'[{i}/{len(branches)}] Processing {branch} branch')
        logger.debug(f'Current state in {branch} branch:\n{states[branch]}')
        # Captured once per branch, before any changes, so a revert after retries are
        # exhausted restores the pre-run state rather than whatever the last attempt left.
        existing_cicd = capture_existing_cicd(repo.gitlab)
        try:
            states[branch] = managing_branch(
                project, branch, repo, token, packages, states[branch], sources=sources, extras=extras,
                commit_message=commit_message, username=username, user_email=user_email,
                is_skip_force_rollback=is_skip_force_rollback, is_autoheal=is_autoheal, is_force=is_force,
                report_collector=report_collector, repo_url=repo_url,
                packages_install=packages.install,
            )
        except Exception as e:
            logger.debug('Installation failed', exc_info=True)
            if report_collector is not None:
                # managing_branch deep-copies state at the start, so states[branch]
                # still has the original change status. If packages were being
                # installed, managing_branch changed the state via add_package
                # before raising.
                state_was_changed = bool(packages.install)
                report_collector.add_branch(
                    repo_url, branch, "install", "FAILED",
                    change_status="changed" if state_was_changed else states[branch].status().name,
                    error=str(e),
                )
            revert_cicd_changes(repo.gitlab, existing_cicd, states[branch])
            logger.error(f'Installation in {branch} branch failed: {e}')
            sys.exit(1)

    logger.success('Installation complete')


def get_packages(
        packages_cli: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        states: dict[str, StateFile], sources: tuple[str, ...], branches: tuple[str, ...], *,
        registry: RegistryInfo, is_skip_force_rollback: bool
) -> PackagesTo:
    """ Getting information about packages to install and rollback (delete+init)

    :param packages_cli: listing packages to be installed
    :param states: current states in GitLab repository branches
    :param registry: registry information like credentials for auth, insecure mode, etc.

    :return: packages info tuples in PackageTo class
    """
    rollback_sources = [
        gear
        for branch in branches
        for s in states[branch].get_package_sources(
            sources, is_skip_force_rollback=is_skip_force_rollback)
        for gear in get_gears((Package.convert(s, None, None),))
    ]
    for branch in branches:
        states[branch].update_package_sources(sources, is_skip_force_rollback=is_skip_force_rollback)
    packages = PackagesTo(
        install=_get_packages_to_install(packages_cli, states, registry=registry),
        rollback=()
    )
    installed_packages = get_installed_packages(states)
    packages.rollback = _get_packages_to_rollback(
        packages.install, installed_packages, rollback_sources, registry=registry,
        is_skip_force_rollback=is_skip_force_rollback)
    return packages


def _get_packages_to_install(
        packages_cli: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        states: dict[str, StateFile], *,
        registry: RegistryInfo
) -> tuple[PackageLocalData, ...]:
    """ Getting information about packages to install

    :param packages_cli: listing packages to be installed
    :param states: current states in GitLab repository branches
    :param registry: registry information like credentials for auth, insecure mode, etc.
    :return: packages info to install tuple
    """
    packages = tuple(download(packages_cli, is_deps_first=True, registry=registry))

    for i, package in enumerate(packages):
        for j, comparison_package in enumerate(packages):
            if i != j and package['name'] == comparison_package['name']:
                logger.info(package['name'])
                logger.info(comparison_package['name'])
                package_str = f"{package['name']}@{package['version']}"
                comparison_package_str = f"{comparison_package['name']}@{comparison_package['version']}"
                raise PackageNamePolicyError(f'Package names match ({package_str} and {comparison_package_str}). '
                                             f'One package of different versions cannot be installed in one repository')
    return packages


def _get_packages_to_rollback(
        packages_cli: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        installed_packages: set[PackageCLI],
        rollback_sources: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...], *,
        registry: RegistryInfo, is_skip_force_rollback: bool
) -> tuple[PackageLocalData, ...]:
    """ Getting information about packages to rollback (delete+init)

    :param packages_cli: listing packages to be installed
    :param installed_packages: listing installed packages
    :param registry: registry information like credentials for auth, insecure mode, etc.
    :return: packages info to rollback tuple
    """
    packages_to_rollback = []
    for package_cli in packages_cli:
        for installed_package in installed_packages:
            matched_source = next(
                (
                    item for item in rollback_sources
                    if normalized_in_string_match(str(installed_package.name), str(item))
                    and installed_package.version in str(item)
                ), None)
            if matched_source and _is_necessary_package_to_rollback(
                package_cli, installed_package):
                packages_to_rollback.append(matched_source)
    return tuple(download(packages_to_rollback, is_deps_first=False, registry=registry))


def _is_necessary_package_to_rollback(package_cli: PackageCLI, installed_package: PackageCLI) -> bool:
    """ Is it necessary to get information for a package to rollback or will existing packages suffice

    :param package_cli: package to install
    :param installed_package: installed package
    """
    comparer = VersionComparer()
    return (package_cli['name'] == installed_package.name and
            comparer.compare(str(installed_package.version), str(package_cli['version'])) > 0)

@retry(output_func=logger.info, error_output_func=logger.error)
def managing_branch(
        project: Project, branch: str, repo: RepositoryInfo, token: str, packages: PackagesTo,
        state: StateFile, sources: tuple[str, ...], *, extras: tuple[ExtraParam, ...],
        commit_message: str, username: str, user_email: str, is_skip_force_rollback: bool,
        is_autoheal: bool, is_force: bool,
        report_collector: Optional[ReportCollector] = None, repo_url: str = "",
        packages_install: tuple[PackageLocalData, ...] = (),
) -> StateFile:
    # @retry re-invokes this function with the same `state` object on NeedRetry. state is
    # mutated in place while installing packages, so without a fresh copy each attempt, a
    # retry would see the previous (failed) attempt's already-applied changes and skip
    # re-installing them, producing a branch with only the state file changed.
    state = deepcopy(state)
    checkout_to_new_branch(repo.git, branch)
    logger.info(':: Installing packages')
    state = processing_branch(
        packages, repo, state, sources, extras=extras, is_skip_force_rollback=is_skip_force_rollback,
        is_autoheal=is_autoheal, is_force=is_force, commit_message=commit_message,
        username=username, user_email=user_email
    )
    if state.status() == ChangeStatus.no_change:
        logger.info(f'No changes in {repo.git.active_branch.name} branch. Skip create/merge merge request')
        if report_collector is not None:
            report_collector.add_branch(
                repo_url, branch, "install", "NO_CHANGE",
                change_status="no_change",
                cicd_variables=_cicd_variables_from_state(state),
                template_variables=_template_variables_from_state(state),
            )
            for package in packages_install:
                report_collector.add_package(
                    repo_url, branch, package['name'], package['version'],
                    "install", "NO_CHANGE",
                    apiVersion=package.get('apiVersion'),
                    cicd_variables=_cicd_variables_for_package(state, package),
                    template_variables=_template_variables_for_package(state, package),
                )
        return state
    logger.info(':: Creating merge request')
    source_branch = repo.git.active_branch.name
    # Close open MRs left over from a previously failed/retried run to avoid duplicates.
    close_stale_mrs(repo.gitlab, source_branch, branch)
    mr = None
    pipeline_info: dict = {}
    try:
        mr = create_mr(
            repo.gitlab, source_branch, branch, title=commit_message,
            description=f'Installed package(s): {get_packages_str(packages.install)}'
        )
        logger.info(':: Merging merge request')
        if any(p.get('subtype') == 'component' for p in packages.install):
            component_version = next(p['version'] for p in packages.install if p.get('subtype') == 'component')
            merge_mr_and_wait(project, mr, tag_name=component_version,
                pipeline_info=pipeline_info)
            release_name, release_version = next(
                ((p.get('name') or p['version']), p['version'])
                for p in packages.install
                if p.get('subtype') == 'component'
            )
            try:
                release_url = f"{project.web_url}/-/releases/{release_version}"
                logger.success(f":: Published {release_name}@{release_version} ({release_url})")
            except Exception as e:
                logger.error(f"Failed to get release URL for {release_name}@{release_version}: {e}")
        else:
            # Block on the MR's own validation pipeline (if any) before merging.
            wait_for_validation_pipeline(project, mr, pipeline_info=pipeline_info)
            merge_mr(project, mr)
        if report_collector is not None:
            report_collector.add_branch(
                repo_url, branch, "install", "SUCCESS",
                change_status="changed",
                merge_request_url=mr.web_url if mr is not None else None,
                merge_status="merged" if mr is not None else None,
                pipeline_url=pipeline_info.get('url'),
                pipeline_status=pipeline_info.get('status'),
                cicd_variables=_cicd_variables_from_state(state),
                template_variables=_template_variables_from_state(state),
            )
            for package in packages_install:
                report_collector.add_package(
                    repo_url, branch, package['name'], package['version'],
                    "install", "SUCCESS",
                    apiVersion=package.get('apiVersion'),
                    cicd_variables=_cicd_variables_for_package(state, package),
                    template_variables=_template_variables_for_package(state, package),
                )
        return state
    except Exception:
        if report_collector is not None:
            report_collector.add_branch(
                    repo_url, branch, "install", "FAILED",
                    change_status=state.status().name,
                    pipeline_url=pipeline_info.get('url'),
                    pipeline_status=pipeline_info.get('status'),
                    cicd_variables=_cicd_variables_from_state(state),
                    template_variables=_template_variables_from_state(state),
                )
        # CI/CD variables are reverted by the caller once retries are exhausted, not here.
        close_mr_and_delete_branch(repo.gitlab, mr, source_branch)
        raise


def processing_branch(
        packages: PackagesTo, repo: RepositoryInfo, state: StateFile, sources: tuple[str, ...], *,
        extras: tuple[ExtraParam, ...], commit_message: str, username: str, user_email: str,
        is_skip_force_rollback: bool, is_autoheal: bool, is_force: bool
) -> StateFile:
    state = install_packages(packages, repo, state, sources, extras=extras,
        is_skip_force_rollback=is_skip_force_rollback, is_autoheal=is_autoheal, is_force=is_force)

    if state.status() == ChangeStatus.changed:
        logger.debug(f'Updated state in {repo.git.active_branch.name} branch:\n{state}')
        directory = Path(repo.git.working_dir)
        state.save(directory)

        push_installed_packages(repo, commit_message, name=username, email=user_email)
        branch_url = repo.gitlab.branches.get(str(repo.git.active_branch)).web_url
        logger.success(f'Changes have been pushed to {repo.git.active_branch.name} branch (url: {branch_url})')
    else:
        logger.info(f'No changes in {repo.git.active_branch.name} branch. Skip push')
    return state


def install_packages(
        packages: PackagesTo, repo: RepositoryInfo, state: StateFile,
        sources: tuple[str, ...], *, extras: tuple[ExtraParam, ...],
        is_skip_force_rollback: bool, is_autoheal: bool, is_force: bool
) -> StateFile:
    created_cicd_variables = state.get_all_created_cicd_variables()
    created_webhooks = get_all_created_webhooks(state)
    for i, package in enumerate(packages.install, 1):
        logger.info(f"({i}/{len(packages.install)}) Installing {package['name']}@{package['version']} package")
        reset_registered_requirements()
        # Fast-fail on statically known needs (e.g. description/icon => Owner)
        # before running any script.
        check_token_permissions(repo.gitlab, detect_package_requirements(package))
        package_state = state.get_package(package, for_delete=False)
        try:
            response = install_package(
                package, packages.rollback, repo, package_state,
                created_cicd_variables=created_cicd_variables, created_webhooks=created_webhooks,
                extras=extras, is_skip_force_rollback=is_skip_force_rollback, is_autoheal=is_autoheal,
                is_force=is_force
            )
            source = next((
                s.value for s in sources
                if normalized_in_string_match(package['name'], s.value
                )),None)
            if package_state is not None and 'structure_type' in package_state:
                state.add_package(
                    package, extras, response, package_state,
                    structure_type=package_state['structure_type'], source=source)
            else:
                state.add_package(
                    package, extras, response, package_state,
                    structure_type=get_gear_info(package['path'])['structure_type'], source=source)
            created_cicd_variables = update_created_cicd_variables(created_cicd_variables, response)
            from git_system_follower.states import update_created_webhooks
            created_webhooks = update_created_webhooks(created_webhooks, response)
        except Exception:
            logger.critical(f"An error came out at one stage of installation. "
                            f"Installation {package['name']}@{package['version']} aborted.")
            raise InstallationError('Installation failed in one of the steps. Please check log above')
        # Runtime needs (CI/CD variables/webhooks => Maintainer) only become known
        # when a package's scripts ran. Fail before the changes are pushed/merged.
        check_token_permissions(repo.gitlab)
    return state


def install_package(
        package: PackageLocalData, additional_packages: tuple[PackageLocalData, ...],
        repo: RepositoryInfo, state: PackageState | None, *,
        created_cicd_variables: tuple[str, ...], created_webhooks: tuple[str, ...],
        extras: tuple[ExtraParam, ...],
        is_skip_force_rollback: bool, is_autoheal: bool, is_force: bool
) -> ScriptResponse | None:
    """ Install package in repository

    :param package: package to be installed
    :param additional_packages: additional packages for when needing to make a rollback
    :param repo: repository information
    :param state: current state for this package
    :param created_cicd_variables: list of created CI/CD variables in previous package installations
    :param created_webhooks: list of created webhook URLs in previous package installations
    :param extras: extra parameters to be passed to package api
    :param is_force: forced installation
    :return: script response
    """
    if state is None:
        response = init(package, repo, state, created_cicd_variables=created_cicd_variables,
            created_webhooks=created_webhooks, extras=extras, is_autoheal=is_autoheal, is_force=is_force)
        return response

    # Use VersionComparer with raw versions to properly handle quarterly vs semver
    comparer = VersionComparer()
    comparison = comparer.compare(state['version'], package['version'])

    if comparison == 0:
        logger.info(f"{package['name']}@{package['version']} package is already installed")
        return None

    if comparison < 0:  # state_version < package_version: upgrade
        logger.debug(f"Installation version is higher the version installed in the repository "
                     f"({package['version']} > {state['version']}). Update version")
        gear_info = get_gear_info(package['path'], state=state, is_force=is_force)
        if gear_info['structure_type'] == 'simple' or gear_info['migrate']:
            response = init(
                package, repo, state, created_cicd_variables=created_cicd_variables,
                created_webhooks=created_webhooks, extras=extras,
                is_autoheal=is_autoheal, is_force=is_force
            )
        else:
            response = update(
                package, repo, state, created_cicd_variables=created_cicd_variables,
                created_webhooks=created_webhooks, extras=extras,
                is_autoheal=is_autoheal, is_force=is_force
            )
        return response

    # comparison > 0: state_version > package_version: rollback
    logger.debug(f"Installation version is lower the version installed in the repository "
                 f"({package['version']} < {state['version']}). Rollback version")
    old_package = None
    for additional_package in additional_packages:
        if additional_package['name'] == state['name'] and additional_package['version'] == state['version']:
            old_package = additional_package
            break
    if old_package is None:
        raise PackageNotFoundError(f"Package {package['name']}@{package['version']} not found in "
                                   f"Additional rollback package list:\n{pformat(additional_packages)}")

    # Validate gear type migration and prompt for --force on mismatch, mirroring the
    # upgrade path. With --force this also updates state['structure_type'] so the
    # rolled-back (new) gear's type is persisted instead of the stale old type.
    get_gear_info(package['path'], state=state, is_force=is_force)

    response = rollback(
        package, old_package, repo, state,
        created_cicd_variables=created_cicd_variables, extras=extras,
        is_skip_force_rollback=is_skip_force_rollback, is_autoheal=is_autoheal,
        is_force=is_force
    )
    return response
