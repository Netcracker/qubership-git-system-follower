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

""" Module with api for `uninstall` command """
import sys
from pathlib import Path
from gitlab.v4.objects import Project
from outlify.list import TitledList
from typing import Optional

from git_system_follower.logger import logger
from git_system_follower.errors import UninstallationError, CLIParamsError
from git_system_follower.reporting.collector import ReportCollector
from git_system_follower.typings.cli import (
    PackageCLI, ExtraParam, PackageCLIImage, PackageCLITarGz, PackageCLISource,
    PackageCLITypes,
)
from git_system_follower.typings.registry import RegistryInfo
from git_system_follower.typings.package import PackageLocalData
from git_system_follower.download import download
from git_system_follower.git_api.gitlab_api import (
    get_gitlab, get_project, get_states_or_exit, create_mr, merge_mr, delete_tag,
    close_stale_mrs, close_mr_and_delete_branch
)
from git_system_follower.git_api.git_api import checkout_to_new_branch, push_installed_packages
from git_system_follower.git_api.utils import get_packages_str, get_git_repo
from git_system_follower.typings.repository import RepositoryInfo
from git_system_follower.utils.retry import retry
from git_system_follower.utils.cicd_utils import capture_existing_cicd, revert_cicd_changes
from git_system_follower.states import (
    ChangeStatus, PackageState, StateFile,
    get_installed_packages, get_all_created_webhooks
)
from git_system_follower.package.deleter import delete
from git_system_follower.package.permissions import (
    check_token_permissions, detect_package_requirements, reset_registered_requirements
)


__all__ = ['uninstall']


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


def uninstall(
        packages_cli: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        repo_url: str, branches: tuple[str, ...], token: str, *,
        extras: tuple[ExtraParam, ...], commit_message: str,
        username: str, user_email: str, registry: RegistryInfo,
        is_skip_project_description: bool, is_skip_project_icon: bool, is_force: bool,
        gear_names: tuple[str, ...] = (),
        report_collector: Optional[ReportCollector] = None,
) -> None:
    if packages_cli and gear_names:
        raise CLIParamsError(
            'Cannot specify both GEARS and --gear-name. '
            'Use either explicit gears or --gear-name filter.')

    gitlab_instance = get_gitlab(repo_url, token)
    project = get_project(gitlab_instance, repo_url)
    repo = RepositoryInfo().initialize(gitlab=project, git=get_git_repo(project, token),
            repo_url=repo_url, token=token)
    states = get_states_or_exit(project, branches,
        is_skip_project_description=is_skip_project_description,
        is_skip_project_icon=is_skip_project_icon)

    if packages_cli:
        # Traditional mode: uninstall specific gears provided via CLI
        packages = get_packages(packages_cli, states, registry=registry)
    else:
        # New mode: uninstall all packages from state file (optionally filtered by gear_names)
        packages = get_packages_from_state(states, gear_names, registry=registry)

    if not packages:
        logger.info('No packages of these versions found in state file')
        return
    logger.info(TitledList(
        [f"{package['name']}@{package['version']}" for package in packages],
        title='Packages'
    ))
    logger.info('Processing branches')
    for i, branch in enumerate(branches, 1):
        logger.info(f'[{i}/{len(branches)}] Processing {branch} branch')
        logger.debug(f'Current state in {branch} branch:\n{states[branch]}')
        validated_packages = validate_packages_dependencies(packages, states[branch])
        logger.info(TitledList(
            [f"{package['name']}@{package['version']}" for package in validated_packages],
            title=f'Uninstallation packages in {branch} branch'
        ))
        if not validated_packages:
            logger.info(f'There are no packages to delete. Skip deletion for {branch} branch')
            continue
        # Captured once per branch, before any changes, so a revert after retries are
        # exhausted restores the pre-run state rather than whatever the last attempt left.
        existing_cicd = capture_existing_cicd(repo.gitlab)
        try:
            states[branch] = managing_branch(
                project, branch, repo, token, validated_packages, states[branch], extras=extras,
                commit_message=commit_message, username=username, user_email=user_email, is_force=is_force,
                report_collector=report_collector, repo_url=repo_url,
                packages_install=validated_packages,
            )
        except Exception as e:
            logger.debug('Uninstallation failed', exc_info=True)
            if report_collector is not None:
                # managing_branch deep-copies state at the start, so states[branch]
                # still has the original change status. If packages were being
                # uninstalled, managing_branch changed the state via delete_package
                # before raising.
                state_was_changed = bool(validated_packages)
                report_collector.add_branch(
                    repo_url, branch, "uninstall", "FAILED",
                    change_status="changed" if state_was_changed else states[branch].status().name,
                    error=str(e),
                )
            revert_cicd_changes(repo.gitlab, existing_cicd, states[branch])
            logger.error(f'Uninstallation in {branch} branch failed: {e}')
            sys.exit(1)
    logger.success('Uninstallation complete')


def get_packages(
        packages_cli: tuple[PackageCLIImage | PackageCLITarGz | PackageCLISource, ...],
        states: dict[str, StateFile], *,
        registry: RegistryInfo
) -> tuple[PackageLocalData, ...]:
    installed_packages = get_installed_packages(states)
    downloaded_packages = download(packages_cli, is_deps_first=False, registry=registry)
    packages = []
    for download_package in downloaded_packages:
        for installed_package in installed_packages:
            if _is_necessary_package_to_delete(download_package, installed_package):
                packages.append(download_package)
    return tuple(packages)


def _parse_source(source: str, name: str, version: str) -> PackageCLIImage | PackageCLISource | None:
    """Parse source string into PackageCLI object. Returns None if source is empty."""
    if not source:
        return None

    # Docker image format: registry/repo/image:tag or registry/image:tag
    if ':' in source and '/' in source and '\\' not in source:
        image_part, tag = source.rsplit(':', 1)
        parts = image_part.split('/')
        if len(parts) >= 2:
            registry = parts[0]
            repository = '/'.join(parts[1:-1]) if len(parts) > 2 else ''
            image = parts[-1]
            return PackageCLIImage(
                type=PackageCLITypes.image, name=name, version=version,
                registry=registry, repository=repository, image=image, tag=tag, source=source
            )
    # Local path (.tar.gz or directory)
    return PackageCLISource(
        type=PackageCLITypes.source, name=name, version=version,
        path=Path(source), source=source
    )


def get_packages_from_state(
        states: dict[str, StateFile],
        gear_names: tuple[str, ...] = (),
        registry: RegistryInfo | None = None
) -> tuple[PackageLocalData, ...]:
    """Get packages to uninstall from state file. Downloads gears using source from state file."""
    # Collect unique packages from all branches (filtered by gear_names)
    all_packages: dict[str, PackageLocalData] = {}
    for state in states.values():
        for ip in state.get_packages():
            if gear_names and ip['name'] not in gear_names:
                continue
            key = f"{ip['name']}@{ip['version']}"
            if key not in all_packages:
                all_packages[key] = PackageLocalData(
                    name=ip['name'], version=ip['version'],
                    dependencies=[], subtype=None, source=ip.get('source', '')
                )

    logger.info(TitledList(
        [f"{p['name']}@{p['version']}" for p in all_packages.values()],
        title='Packages from state file'
    ))

    if not all_packages or registry is None:
        if registry is None and all_packages:
            logger.warning('No registry provided, cannot download gears for uninstallation')
        return tuple(all_packages.values())

    # Parse sources and download
    packages_cli = []
    for pkg in all_packages.values():
        parsed = _parse_source(pkg['source'], pkg['name'], pkg['version'])
        if parsed:
            packages_cli.append(parsed)
        else:
            logger.warning(f"Package {pkg['name']}@{pkg['version']} has no source in state file, skipping download")

    if not packages_cli:
        logger.warning('No valid sources found in state file for download')
        return tuple(all_packages.values())

    return download(packages_cli, is_deps_first=False, registry=registry)


def _is_necessary_package_to_delete(download_package: PackageLocalData, installed_package: PackageCLI) -> bool:
    """ Does package need to be deleted: initial check for which packages need to be deleted
    at all (without dependencies)

    :param download_package: downloaded package (package from cli)
    :param installed_package: installed packages from state file
    """
    if download_package['version'] is None:
        return download_package['name'] == installed_package.name
    return (download_package['name'] == installed_package.name and
            download_package['version'] == installed_package.version)


def validate_packages_dependencies(
        packages: tuple[PackageLocalData, ...], state: StateFile
) -> tuple[PackageLocalData, ...]:
    """ Validate packages on which packages should be deleted and which packages should not be deleted.
    To avoid errors when you delete dependencies of one package and the second package uses the same dependency(ies)

    :param packages: packages to be deleted
    :param state: packages specified in branch in state file

    :return: validated packages without dependencies that are used in multiple packages
    """
    result = []
    for i, package in enumerate(packages):
        if _whether_to_delete(package, packages[:i] + packages[i + 1:], state):
            result.append(package)
    return tuple(result)


def _whether_to_delete(
        package: PackageLocalData, packages: tuple[PackageLocalData, ...], state: StateFile
) -> bool:
    """ Does this package need to be removed from the package deletion list

    :param package: package we are looking at
    :param packages: remaining package deletion list (without <package>)
    :param state: current installed package list

    :return: True - if <package> is dependency of another package and this other package should not be deleted;
             False - if <package> is dependency of another package and this other package should be deleted or
                     <package> is not dependency of another package
    """
    is_dependency, for_packages = _is_package_a_dependency(package, state.get_packages())
    if not is_dependency:
        return True
    msg_packages = ', '.join([f"{for_package['name']}@{for_package['version']}" for for_package in for_packages])
    logger.debug(f"{package['name']}@{package['version']} is a dependency for installed packages: {msg_packages}")
    is_delete_main_packages = _whether_to_delete_main_packages(packages, for_packages)

    if is_delete_main_packages:
        logger.debug(f"All packages ({msg_packages}) with {package['name']}@{package['version']} as a dependency "
                     f"will be uninstalled. So uninstall {package['name']}@{package['version']} package")
        return True
    return False


def _is_package_a_dependency(
        package: PackageLocalData, installed_packages: list[PackageState]
) -> tuple[bool, list[PackageState]]:
    """ Whether a package is a dependency of another package

    :param package: package we are looking at
    :param installed_packages: current installed package list

    :return: is dependency of another package; list of another packages which have <package> as dependency
    """
    is_dependency, for_packages = False, []
    for installed_package in installed_packages:
        for dependency in installed_package['dependencies']:
            if dependency == f"{package['name']}@{package['version']}":
                is_dependency = True
                for_packages.append(installed_package)
    return is_dependency, for_packages


def _whether_to_delete_main_packages(
        packages_to_delete: tuple[PackageLocalData, ...], another_packages_with_deps: list[PackageState]
) -> bool:
    """ Whether all packages with dependencies are included in list to be deleted

    :param packages_to_delete: remaining package deletion list (without <package>)
    :param another_packages_with_deps: list of another packages which have <package> as dependency

    :return: whether main packages that contain <package> as a dependency will be deleted
    """
    packages_to_delete_with_deps = [package for package in packages_to_delete if package['dependencies']]

    checked = []
    for another_package_with_deps in another_packages_with_deps:
        for package_to_delete_with_deps in packages_to_delete_with_deps:
            if (another_package_with_deps['name'] == package_to_delete_with_deps['name'] and
                    another_package_with_deps['version'] == package_to_delete_with_deps['version']):
                checked.append(another_package_with_deps)

    for package in another_packages_with_deps:
        if package not in checked:
            logger.debug(f"{package['name']}@{package['version']} with this dependency will not be uninstalled, "
                         f"exclude dependency from uninstallation list")
            break
    return another_packages_with_deps == checked


@retry(output_func=logger.info, error_output_func=logger.error)
def managing_branch(
        project: Project, branch: str, repo: RepositoryInfo, token: str, packages: tuple[PackageLocalData, ...],
        state: StateFile, *, extras: tuple[ExtraParam, ...], commit_message: str, username: str, user_email: str,
        is_force: bool,
        report_collector: Optional[ReportCollector] = None, repo_url: str = "",
        packages_install: tuple[PackageLocalData, ...] = (),
) -> StateFile:
    checkout_to_new_branch(repo.git, branch)
    logger.info(':: Uninstalling packages')
    state = processing_branch(
        packages, repo, state, extras=extras, is_force=is_force,
        commit_message=commit_message, username=username, user_email=user_email
    )
    if state.status() == ChangeStatus.no_change:
        logger.info(f'No changes in {repo.git.active_branch.name} branch. Skip create/merge merge request')
        if report_collector is not None:
            report_collector.add_branch(
                repo_url, branch, "uninstall", "NO_CHANGE",
                change_status="no_change",
                cicd_variables=_cicd_variables_from_state(state),
                template_variables=_template_variables_from_state(state),
            )
            for package in packages_install:
                report_collector.add_package(
                    repo_url, branch, package['name'], package['version'],
                    "uninstall", "NO_CHANGE",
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
    try:
        mr = create_mr(
            repo.gitlab, source_branch, branch, title=commit_message,
            description=f'Installed package(s): {get_packages_str(packages)}'
        )
        logger.info(':: Merging merge request')
        if any(p.get('subtype') == 'component' for p in packages):
            merge_mr(repo.gitlab, mr)
            release_name, release_version = next(
                ((p.get('name') or p['version']), p['version'])
                for p in packages
                if p.get('subtype') == 'component'
            )
            try:
                delete_tag(project, release_version)
                logger.success(f":: Release removed {release_name}@{release_version}")
            except Exception as e:
                logger.warning(e)
                sys.exit(1)
        else:
            merge_mr(repo.gitlab, mr)
        if report_collector is not None:
            report_collector.add_branch(
                repo_url, branch, "uninstall", "SUCCESS",
                change_status="changed",
                merge_request_url=mr.web_url if mr is not None else None,
                merge_status="merged" if mr is not None else None,
                cicd_variables=_cicd_variables_from_state(state),
                template_variables=_template_variables_from_state(state),
            )
            for package in packages_install:
                report_collector.add_package(
                    repo_url, branch, package['name'], package['version'],
                    "uninstall", "SUCCESS",
                    apiVersion=package.get('apiVersion'),
                    cicd_variables=_cicd_variables_for_package(state, package),
                    template_variables=_template_variables_for_package(state, package),
                )
        return state
    except Exception:
        if report_collector is not None:
            report_collector.add_branch(
                repo_url, branch, "uninstall", "FAILED",
                change_status=state.status().name,
                cicd_variables=_cicd_variables_from_state(state),
                template_variables=_template_variables_from_state(state),
            )
        # CI/CD variables are reverted by the caller once retries are exhausted, not here.
        close_mr_and_delete_branch(repo.gitlab, mr, source_branch)
        raise


def processing_branch(
        packages: tuple[PackageLocalData, ...], repo: RepositoryInfo, state: StateFile, *,
        extras: tuple[ExtraParam, ...], commit_message: str, username: str, user_email: str,
        is_force: bool
) -> StateFile:
    state = uninstall_packages(packages, repo, state, extras=extras, is_force=is_force)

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


def uninstall_packages(
        packages: tuple[PackageLocalData, ...], repo: RepositoryInfo, state: StateFile, *,
        extras: tuple[ExtraParam, ...], is_force: bool
) -> StateFile:
    if not state.get_packages():
        logger.info('No packages installed')
        return state
    created_cicd_variables = state.get_all_created_cicd_variables()
    created_webhooks = get_all_created_webhooks(state)
    for i, package in enumerate(packages, 1):
        logger.info(f"({i}/{len(packages)}) Uninstalling {package['name']}@{package['version']} package")
        package_state = state.get_package(package, for_delete=True)
        if package_state is None:
            logger.info(f"{package['name']}@{package['version']} package is not installed")
            continue
        reset_registered_requirements()
        # Fast-fail on statically known needs (e.g. description/icon => Owner)
        # before running any script.
        check_token_permissions(repo.gitlab, detect_package_requirements(package))
        try:
            delete(
                package, repo, package_state,
                created_cicd_variables=created_cicd_variables, created_webhooks=created_webhooks,
                extras=extras, is_force=is_force
            )
            state.delete_package(package_state)
        except Exception:
            logger.critical(f"An error came out at one stage of uninstallation. "
                            f"Uninstallation {package['name']}@{package['version']} aborted")
            raise UninstallationError('Uninstallation failed in one of the steps. Please check log above')
        # Runtime needs (CI/CD variables/webhooks => Maintainer) only become known
        # when a package's scripts ran. Fail before the changes are pushed/merged.
        check_token_permissions(repo.gitlab)
    return state
