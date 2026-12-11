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

""" Module for working with state file """
from typing import TypedDict, Any, NamedTuple
from enum import Enum
from pathlib import Path
import hashlib
from datetime import datetime
from pprint import pformat
import sys
import base64
import yaml
from gitlab.v4.objects import Project
from git_system_follower.typings.cli import ExtraParam
from git_system_follower.logger import logger
from git_system_follower.errors import HashesMismatch
from git_system_follower.typings.cli import PackageCLI
from git_system_follower.typings.package import PackageLocalData
from git_system_follower.typings.script import ScriptResponse
from git_system_follower.package.cicd_variables import CICDVariable
from git_system_follower.package.webhooks import Webhook
from git_system_follower.utils.utility import normalized_in_string_match, get_current_avatar_hash


__all__ = [
    'ChangeStatus', 'PackageState', 'StateFile',
    'get_installed_packages', 'filter_cicd_variables_by_state', 'update_created_cicd_variables',
    'update_created_webhooks', 'get_all_created_webhooks', 'mask_data', 'unmask_data'
]


class ChangeStatus(Enum):
    no_change = 0
    changed = 1


class CICDVariablesSection(TypedDict):
    names: list[str]
    hash: str
    managed_by_gsf: list[str]
    managed_externally: list[str]

class ProjectMetadata(TypedDict):
    component: bool
    cicd_catalog: bool
    pipeline_type: str
    project_icon: str
    project_description: str

class WebhooksSection(TypedDict):
    urls: list[str]
    hash: str

class _PackageStateBase(TypedDict):
    name: str
    version: str
    used_template: str
    template_variables: dict[str, str]
    last_update: str
    dependencies: list[str]
    structure_type: str
    cicd_variables: CICDVariablesSection
    webhooks: WebhooksSection

class PackageState(_PackageStateBase, total=False):
    source: str
    project_metadata: ProjectMetadata

class StateFileContent(TypedDict):
    hash: str
    packages: list[PackageState]


class InstalledPackage(NamedTuple):
    name: str
    version: str
    source: str

class InstalledPackageSources(NamedTuple):
    name: str
    version: str
    source: str

class StateFile:
    __name = '.state.yaml'

    def __init__(
            self, *, raw: bytes | None = None,
            current_cicd_variables: dict[str, CICDVariable] | None = None,
            current_webhooks: dict[str, Webhook] | None = None,
            project: Project | None= None,
            is_skip_project_description: bool = False,
            is_skip_project_icon: bool = False
    ):
        """ Read raw state file (e.g. from GitLab REST API) or init state file with empty packages section

        :param raw: state file
        :param current_cicd_variables: current CI/CD variables in Gitlab
        :param current_webhooks: current webhooks in Gitlab
        :param project: GitLab project
        :param is_skip_project_description: whether to warn instead of exit on project description mismatch
        :param is_skip_project_icon: whether to warn instead of exit on project icon mismatch
        """
        self.__change_status = ChangeStatus.no_change
        if raw is None:
            packages = []
            computed_hash = self.__get_hash(packages)
            self.__content = StateFileContent(hash=computed_hash, packages=packages)
            return

        content: StateFileContent = yaml.safe_load(raw)
        computed_hash = self.__get_hash(content['packages'])
        if content['hash'] != computed_hash:
            raise HashesMismatch(f"Hash specified in state file ({content['hash']}) and "
                                 f"generated hash ({computed_hash}) do not match",
                                 state_file_hash=content['hash'], generated_hash=computed_hash)
        for package in content['packages']:
            if current_cicd_variables is not None:
                self.__check_cicd_variables_hash(package, current_cicd_variables)
            self.__check_webhook_hash(package, current_webhooks)
            self.__check_metadata(package, project, is_skip_project_description, is_skip_project_icon)
        self.__content = StateFileContent(hash=computed_hash, packages=content['packages'])

    def __get_hash(self, state: Any) -> str:
        """ Generate hash for any variable.
        For example, for 'packages' section in state file, for 'cicd_variables' section

        :param state: state ('packages' section) from state file

        :return: generated hash
        """
        sorted_state = self.__sort_state(state)  # sort for the same behaviour when working with hash for saving/reading
        string = str(sorted_state)
        return hashlib.sha256(string.encode()).hexdigest()

    def __sort_state(self, state: list[PackageState] | PackageState):
        if isinstance(state, list):
            return [self.__sort_state(item) for item in state]
        elif isinstance(state, dict):
            return {key: self.__sort_state(value) for key, value in sorted(state.items())}
        else:
            return state

    def __get_managed_by_gsf(self, variables: list, package: PackageState)-> list:
        managed_by_gsf = []
        cicd_vars = package.get('cicd_variables')
        if 'managed_by_gsf' in cicd_vars:
            variables_list = cicd_vars['managed_by_gsf']
        else:
            variables_list = cicd_vars.get('names', [])
        variables_list = variables_list or []
        for item in variables:
            if item['name'] in variables_list:
                managed_by_gsf.append(item)
        return managed_by_gsf

    def __check_cicd_variables_hash(
            self, package: PackageState, current_cicd_variables: dict[str, CICDVariable]
    ) -> None:
        """ Check hash for CI/CD variables of <package>

        :param package: package with information about variable names
        :param current_cicd_variables: current CI/CD variables in Gitlab
        """
        variables = filter_cicd_variables_by_state(package, current_cicd_variables)
        managed_by_gsf_variables = self.__get_managed_by_gsf(variables, package)
        computed_hash = self.__get_hash(managed_by_gsf_variables)
        stored_hash = package['cicd_variables']['hash']
        if computed_hash == stored_hash:
            return

        # Backward compatibility for expanded
        legacy_hash = self.__get_hash([
            {key: value for key, value in variable.items() if key != 'expanded'}
            for variable in managed_by_gsf_variables
        ])
        if legacy_hash == stored_hash:
            logger.info(
                f"CI/CD variables state for {package['name']}@{package['version']} was written "
                f"before expanded field was introduced; accepting legacy hash"
            )
            package['cicd_variables']['hash'] = computed_hash
            return

        error = f"CI/CD variables hash specified in state file in {package['name']}@{package['version']} package " \
                f"({stored_hash}) and generated hash ({computed_hash}) do not match"
        raise HashesMismatch(error, state_file_hash=stored_hash, generated_hash=computed_hash)

    def __check_webhook_hash(
            self, package: PackageState, current_webhooks: dict[str, Webhook] | None
    ) -> None:
        """ Check hash for webhooks of <package> - only warns, does not raise exception

        :param package: package with information about webhook URLs
        :param current_webhooks: current webhooks in Gitlab
        """
        if current_webhooks is None:
            return

        # Backward compatibility: skip if package doesn't have webhooks section
        if 'webhooks' not in package:
            return

        from git_system_follower.package.script import filter_webhooks_by_state
        webhooks = filter_webhooks_by_state(package, current_webhooks)
        computed_hash = self.__get_hash(webhooks)

        if computed_hash != package['webhooks']['hash']:
            logger.warning(
                f"Webhook configuration for {package['name']}@{package['version']} "
                f"may have been modified externally. "
                f"State hash: {package['webhooks']['hash']}, "
                f"Current hash: {computed_hash}"
            )

    def __check_metadata(self, package: PackageState, project: Project,
        is_skip_project_description: bool, is_skip_project_icon: bool,
    ) -> None:
        """ Check project metadata for <package>
        A mismatching field raises unless its skip flag is set, in which case it only warns

        :param package: package with information about project metadata
        :param project: GitLab project
        :param is_skip_project_description: whether to warn instead of exit on project description mismatch
        :param is_skip_project_icon: whether to warn instead of exit on project icon mismatch
        """
        if 'project_metadata' not in package:
            return

        metadata = package['project_metadata']
        errors = []
        warnings = []
        if not self.__description_matches(project, metadata.get('description', '')):
            (warnings if is_skip_project_description else errors).append('description')
        if not self.__icon_matches(project, metadata.get('icon', ''), metadata.get('icon_hash', '')):
            (warnings if is_skip_project_icon else errors).append('icon')

        if warnings:
            logger.warning(self.__metadata_mismatch_message(package, warnings))
        if errors:
            logger.error(self.__metadata_mismatch_message(package, errors))
            sys.exit(1)

    @staticmethod
    def __metadata_mismatch_message(package: PackageState, fields: list[str]) -> str:
        """ Format a project metadata mismatch message for <package> and <fields> """
        return (f"Project metadata mismatch for {package['name']}@{package['version']}: "
                f"{', '.join(fields)} have been modified externally.")

    def __description_matches(self, project, description: str) -> bool:
        return project.attributes.get("description") == description

    def __icon_matches(self, project, icon, icon_hash) -> bool:
        current_avatar = project.attributes.get("avatar_url")
        if icon is None:
            return not current_avatar

        current_hash = get_current_avatar_hash(project)
        return current_hash == icon_hash

    def get_installed_packages(self) -> tuple[InstalledPackage, ...]:
        packages = []
        for package in self.__content['packages']:
            packages.append(InstalledPackage(
                name=package['name'],
                version=package['version'],
                source=package.get('source') or ""))
        return tuple(packages)

    def get_all_created_cicd_variables(self) -> tuple[str, ...]:
        """ Get created CI/CD variables from state file from all packages

        :return: list of CI/CD variables names in all installed packages
        """
        variables = []
        for package in self.__content['packages']:
            variables.extend(package['cicd_variables']['names'])
        return tuple(variables)

    def get_all_created_webhooks(self) -> tuple[str, ...]:
        """ Get created webhook URLs from state file from all packages

        :return: list of webhook URLs in all installed packages
        """
        webhooks = []
        for package in self.__content['packages']:
            if 'webhooks' in package:
                webhooks.extend(package['webhooks']['urls'])
        return tuple(webhooks)

    def get_package_sources(self, sources: tuple[str, ...],
        is_skip_force_rollback: bool) -> tuple[str, ...]:
        src = []
        for state in self.__content['packages']:
            source = next((
                s.value for s in sources
                if normalized_in_string_match(state['name'], s.value)
            ),None)
            if is_skip_force_rollback:
                src.append(state.get('source') or "")
            else:
                if source is not None and ":" not in source:
                    logger.error(
                        f"Rollback with source validation skipped is supported for Docker image sources only. "
                        f"'{source}' appears to be a local .tar.gz archive or local source directory."
                    )
                    sys.exit(1)
                fallback = f"{source.rsplit(':', 1)[0]}:{state['version']}" if source else ""
                src.append(state.get("source") or fallback)
        return tuple(src)

    def update_package_sources(self, sources: tuple[str, ...], is_skip_force_rollback: bool):
        for state in self.__content['packages']:
            if 'source' in state:
                continue
            source = next((
                s.value for s in sources
                if normalized_in_string_match(state['name'], s.value)
                and normalized_in_string_match(state['version'], s.value)
            ),None)
            if is_skip_force_rollback and source is None:
                logger.error(
                    f"Auto rollback failed for '{state.get('name', 'unknown')}': "
                    f"'source' missing in .state.yaml (package installed before source tracking)."
                    f" Please rollback manually."
                )
                logger.error(
                    f"To enable source tracking and rollback "
                    f"manually reinstall {state['name']}@{state['version']}"
                )
                sys.exit(1)
            elif not is_skip_force_rollback and source is None:
                logger.error(
                    "Rollback validation skipped : 'source' missing in .state.yaml and "
                    "--skip-force-rollback was NOT passed. "
                )
                logger.error(
                    "Falling back to force reinstall : delete scripts were not executed. "
                    "Final state of files after reinstall is not controlled by the system "
                    "and may be inconsistent. Please verify adequacy of the installed files."
                )
            if source is not None:
                state['source'] = source
            self.__change_status = ChangeStatus.changed
            self.save

    def get_package(self, package: PackageLocalData, *, for_delete: bool) -> PackageState | None:
        """ Get state with package from state

        :param package: package which need to find in states
        :param for_delete: is need to find package to delete (or to install)

        :return: found package
        """
        if for_delete:
            return self.__get_package_state_by_name_and_version(package)
        return self.__get_package_state_by_name(package)

    def __get_package_state_by_name_and_version(self, package: PackageLocalData) -> PackageState | None:
        """ Get state with package from state by name

        :param package: package which need to find in states

        :return: found package by name and version
        """
        for state in self.__content['packages']:
            if package['name'] == state['name'] and package['version'] == state['version']:
                return state

    def __get_package_state_by_name(self, package: PackageLocalData) -> PackageState | None:
        """ Get state with package from state by name

        :param package: package which need to find in states

        :return: found package by name
        """
        for state in self.__content['packages']:
            if package['name'] == state['name']:
                return state

    def add_package(
        self, package: PackageLocalData, extras: tuple[ExtraParam, ...],
        response: ScriptResponse | None, state: PackageState | None,
        structure_type: str | None = None, source: str | None = None
    ) -> None:
        """ Add package to state file

        :param package: package which need to add to state file
        :param response: script response with information about used template, used ci/cd variables
        :param state: current state from state file (if package already installed but another versions)
        :param structure_type: structure type of package
        """
        if response is None:
            return

        self.__change_status = ChangeStatus.changed
        variables_names = [variable['name'] for variable in response['cicd_variables']]
        managed_externally = []
        for item in extras:
            for i, res_item in enumerate(response['cicd_variables']):
                if item.name == res_item['name'] and item.managed_by == 'external':
                    response['cicd_variables'].pop(i)
                    managed_externally.append(res_item['name'])
        managed_by_gsf = [variable['name'] for variable in response['cicd_variables']]

        webhook_urls = [webhook['url'] for webhook in response['webhooks']]

        new_state = dict(
            name=package['name'], version=package['version'],
            used_template=response['template'],
            template_variables={name: mask_data(value) for name, value in response['template_variables'].items()},
            last_update=str(datetime.now()),
            structure_type=structure_type,
            source=source,
            dependencies=[f"{dependency.name}@{dependency.version}" for dependency in package['dependencies']],
            cicd_variables=CICDVariablesSection(
                names=variables_names,
                hash=self.__get_hash(response['cicd_variables']),
                managed_by_gsf=managed_by_gsf,
                managed_externally=managed_externally
            ),
            webhooks=WebhooksSection(
                urls=webhook_urls,
                hash=self.__get_hash(response['webhooks'])
            ),
        )
        if response.get('project_metadata'):
            new_state['project_metadata'] = response['project_metadata']

        if state is None:
            self.__content['packages'].append(new_state)
            return
        index = self.__content['packages'].index(state)
        self.__content['packages'][index] = new_state

    def delete_package(self, state: PackageState) -> PackageState:
        self.__change_status = ChangeStatus.changed
        index = self.__content['packages'].index(state)
        return self.__content['packages'].pop(index)

    def get_packages(self) -> list[PackageState]:
        return self.__content['packages'].copy()

    def status(self) -> ChangeStatus:
        return self.__change_status

    def save(self, directory: Path) -> None:
        """ Save state file

        :param directory: path where state file will be saved
        """
        path = directory / self.__name
        state = self.__content['packages']
        computed_hash = self.__get_hash(state)
        content = StateFileContent(hash=computed_hash, packages=state)
        logger.debug(f'New hash generated: {computed_hash}')
        with open(path, 'w') as file:
            yaml.dump(content, file)

    def __str__(self) -> str:
        return pformat(self.__content['packages'])


def filter_cicd_variables_by_state(
        state: PackageState | None, current_cicd_variables: dict[str, CICDVariable] | None
) -> list[CICDVariable]:
    """ Get current CI/CD variables of package state for CI/CD variables specified in state file
    Note: only variable names are stored in state file

    :param state: state from state file with variable names for which necessary to find it's current state
    :param current_cicd_variables: current CI/CD variables in Gitlab (None when they could not be read)
    :return: list of CI/CD variables filtered by necessary variable names
    """
    if state is None or current_cicd_variables is None:
        return []

    names = state['cicd_variables']['names']
    variables = []
    for variable in names:
        if variable in current_cicd_variables.keys():
            variables.append(current_cicd_variables[variable])
    return variables


def get_installed_packages(states: dict[str, StateFile]) -> set[PackageCLI]:
    """ Getting information about installed packages

    :param states: current states in GitLab repository branches
    :return: installed packages set
    """
    installed_packages = set()
    for package_states in states.values():
        for package in package_states.get_installed_packages():
            installed_packages.add(PackageCLI(
                name=package.name,
                version=package.version,
                source=package.source))
    return installed_packages

def update_created_cicd_variables(
        created_cicd_variables: tuple[str, ...], response: ScriptResponse | None
) -> tuple[str, ...]:
    if response is None:
        return created_cicd_variables
    return created_cicd_variables + tuple(variable['name'] for variable in response['cicd_variables'])


def get_all_created_webhooks(state_file: StateFile) -> tuple[str, ...]:
    """ Get all created webhook URLs from state file

    :param state_file: state file instance
    :return: tuple of all webhook URLs across all packages
    """
    return state_file.get_all_created_webhooks()


def update_created_webhooks(
        created_webhooks: tuple[str, ...], response: ScriptResponse | None
) -> tuple[str, ...]:
    if response is None:
        return created_webhooks
    return created_webhooks + tuple(webhook['url'] for webhook in response['webhooks'])


def mask_data(data: str) -> str:
    encoded_bytes = base64.b64encode(data.encode("utf-8"))
    return encoded_bytes.decode("utf-8")


def unmask_data(encoded_data: str) -> str:
    decoded_bytes = base64.b64decode(encoded_data)
    return decoded_bytes.decode("utf-8")
