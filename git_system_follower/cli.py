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
import os
import sys
import click

from git_system_follower.logger import logger, set_level
from git_system_follower.errors import CLIParamsError
from git_system_follower.reporting.collector import ReportCollector
from git_system_follower.reporting.render import render_text
from git_system_follower.reporting.writer import DEFAULT_REPORT_PATH, write_report
from git_system_follower.plugins.cli.packages.specs import HookSpec
from git_system_follower.typings.cli import ExtraParam
from git_system_follower.typings.registry import RegistryTypes, RegistryInfo
from git_system_follower.utils.cli import (
    Package, ExtraParamTuple, ExternalExtraParamTuple, ExtraCommand, ExpandedType, resolve_credentials,
    add_options, get_gears)
from git_system_follower.utils.output import banner, display_params
from git_system_follower.git_api.utils import get_config
from git_system_follower.download import download
from git_system_follower.install import install
from git_system_follower.uninstall import uninstall
from git_system_follower.template import show_template
from git_system_follower import __version__

from git_system_follower.plugins.managers import managers


config = get_config('~/.gitconfig')
GIT_USERNAME = config.get_value('user', 'name', default='unknown')
GIT_EMAIL = config.get_value('user', 'email', default='unknown@example.com')


@click.command(name='download')
@click.argument('gears', nargs=-1, type=Package)
@click.option(
    '-d', '--directory', type=click.Path(exists=True, dir_okay=True, file_okay=False, path_type=Path),
    default=Path('.'), help='Directory where gears will be downloaded'
)
@click.option(
    '--registry-type',
    type=click.Choice([registry_type.value for registry_type in RegistryTypes], case_sensitive=False),
    required=False, default='Autodetect',
    help='Specify the registry type or use automatic detection'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-username', type=str, required=False, default=None,
    help='Username for basic authentication in the registry when downloading Gears'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-password', type=str, required=False, default=None,
    help='Password for basic authentication in the registry when downloading Gears'
)
@click.option(
    '--insecure-registry', 'is_insecure', is_flag=True, default=False,
    help='Allow insecure connections to the registry (use HTTP instead of HTTPS)'
)
@click.option(
    '--registry', 'registry_url', type=str, required=False, default=None,
    help='Custom registry URL for authentication (required when --registry-type=Custom)'
)
@click.option('--debug', 'is_debug', is_flag=True, default=False, help='Show debug level messages')
def download_command(
        gears: tuple[HookSpec, ...], directory: Path,
        registry_type: str, registry_username: str | None, registry_password: str | None,
        is_insecure: bool, registry_url: str | None, is_debug: bool,
        *args, **kwargs  # dont delete, these parameters for plugin manager
):
    """ Download gears

    \b
    GEARS                         Download all listed gears as image:
                                  <registry>/<repository>/<name>:<tag>, e.g.
                                  artifactory.company.com/path-to/your-image:1.0.0
    """
    credentials = resolve_credentials(registry_username, registry_password)
    banner(version=__version__, output_func=logger.info)

    common_params = {
        'gears': ', '.join(map(str, gears)),
        'directory': directory.absolute(),
        'debug': is_debug,
    }
    registry_params = {
        'registry-type': registry_type,
        'registry-username': credentials.username if credentials is not None else '',
        'registry-password': credentials.password if credentials is not None else '',
        'insecure-registry': is_insecure,
        'registry-url': registry_url or '',
    }
    display_params({'Common': common_params, 'Registry': registry_params})

    if gears == ():
        raise CLIParamsError('Gears for downloading are not specified')
    # Validate --registry only used with --registry-type=custom
    if registry_url and registry_type != 'Custom':
        raise CLIParamsError('--registry parameter can only be used with --registry-type=Custom')
    set_level(is_debug)

    gears = get_gears(gears)
    registry = RegistryInfo(
        credentials=credentials,
        type=RegistryTypes(registry_type),
        is_insecure=is_insecure,
        registry_url=registry_url,
    )
    download(gears, directory, is_deps_first=True, registry=registry)


@click.command(name='install', cls=ExtraCommand)
@click.argument('gears', nargs=-1, type=Package)
@click.option(
    '-r', '--repo', 'repo', type=str, required=True,
    help='Gitlab repository url', metavar='URL'
)
@click.option(
    '-b', '--branch', 'branches', type=str, required=False, multiple=True,
    help='Branches in which to install the gears (default: CI_DEFAULT_BRANCH)', metavar='BRANCH...'
)
@click.option(
    '-t', '--token', type=str, envvar='GSF_GIT_TOKEN', required=True,
    help='Gitlab access token'
)
@click.option(
    '--extra', 'extras', type=ExtraParamTuple([
        click.STRING, click.STRING, click.Choice(['masked', 'no-masked'], case_sensitive=False),
        ExpandedType()
    ]),
    multiple=True,
    help=(
        'Extra parameters to be passed to the package API: variable name, '
        'value, masked/no-masked, [expanded/no-expanded] (default: depends on GitLab version)'
    ),
    metavar='<NAME VALUE MASKED [EXPANDED]>...'
)
@click.option(
    '--extra-external', 'extras_external', type=ExternalExtraParamTuple([
        click.STRING, click.STRING, click.Choice(['masked', 'no-masked'], case_sensitive=False),
        ExpandedType()
    ]),
    multiple=True,
    help=(
        'External Extra parameters to be passed to the package API: variable name, '
        'value, masked/no-masked, [expanded/no-expanded] (default: depends on GitLab version)'
    ),
    metavar='<NAME VALUE MASKED [EXPANDED]>...'
)
@click.option(
    '--message', type=str, default='Installed gear(s)',
    help='Commit message'
)
@click.option(
    '--git-username', 'username', type=str, envvar='GSF_GIT_USERNAME', default=GIT_USERNAME,
    help='Username under which the commit will be made to the repository', metavar='USER'
)
@click.option(
    '--git-email', 'email', type=str, envvar='GSF_GIT_EMAIL', default=GIT_EMAIL,
    help='User email under which the commit will be made to the repository', metavar='EMAIL'
)
@click.option(
    '--registry-type',
    type=click.Choice([registry_type.value for registry_type in RegistryTypes], case_sensitive=False),
    required=False, default='Autodetect',
    help='Specify the registry type or use automatic detection'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-username', type=str, required=False, default=None,
    help='Username for basic authentication in the registry when downloading Gears'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-password', type=str, required=False, default=None,
    help='Password for basic authentication in the registry when downloading Gears'
)
@click.option(
    '--insecure-registry', 'is_insecure', is_flag=True, default=False,
    help='Allow insecure connections to the registry (use HTTP instead of HTTPS)'
)
@click.option(
    '--registry', 'registry_url', type=str, required=False, default=None,
    help='Custom registry URL for authentication (required when --registry-type=Custom)'
)
@click.option(
    '--skip-force-rollback', 'is_skip_force_rollback', is_flag=True, default=False,
    help='Skip validation if rollback is supported by installed gear'
)
@click.option(
    '--skip-project-description', 'is_skip_project_description', is_flag=True, default=False,
    help='Warn instead of exit on project description mismatch'
)
@click.option(
    '--skip-project-icon', 'is_skip_project_icon', is_flag=True, default=False,
    help='Warn instead of exit on project icon mismatch'
)
@click.option(
    '--autoheal', 'is_autoheal', is_flag=True, default=False,
    help='Autoheal: overwrites user changes with gear files'
)
@click.option(
    '-f', '--force', 'is_force', is_flag=True, default=False,
    help='Forced installation: change of files, CI/CD variables as specified in gear'
)
@click.option('--debug', 'is_debug', is_flag=True, default=False, help='Show debug level messages')
@click.option(
    '--report-path', 'report_path', type=str, default=str(DEFAULT_REPORT_PATH),
    show_default=True, envvar='GSF_REPORT_PATH',
    help='Path to write the machine-readable execution report JSON',
)
def install_command(
        gears: tuple[HookSpec, ...], repo: str, branches: tuple[str, ...], token: str,
        extras: tuple[ExtraParam], extras_external: tuple[ExtraParam], message: str, username: str, email: str,
        registry_type: str, registry_username: str | None, registry_password: str | None,
        is_insecure: bool, registry_url: str | None,
        is_skip_force_rollback: bool, is_skip_project_description: bool, is_skip_project_icon: bool,
        is_autoheal: bool, is_force: bool, is_debug: bool,
        report_path: str,
        *args, **kwargs  # dont delete, these parameters for plugin manager
    ):
    """ Install gears to branches in repository

    \b
    GEARS                         Install all listed gears as
                                  1. image: <registry>/<repository>/<name>:<tag>, e.g.
                                  artifactory.company.com/path-to/your-image:1.0.0
                                  2. .tar.gz archive: /path/to/archive.tar.gz, e.g.
                                  your-archive@1.0.0.tar.gz
                                  3. source code files: /path/to/gear directory, e.g.
                                  your-gear@1.0.0
    """
    extras = extras + extras_external
    credentials = resolve_credentials(registry_username, registry_password)
    banner(version=__version__, output_func=logger.info)

    collector = ReportCollector(command="install", repo_url=repo)
    exit_code = 0

    # Handle default branch from CI_DEFAULT_BRANCH
    if not branches:
        default_branch = os.environ.get('CI_DEFAULT_BRANCH')
        if default_branch:
            branches = (default_branch,)
        else:
            msg = 'Branch is required. Use -b/--branch or set CI_DEFAULT_BRANCH environment variable'
            collector.add_error(msg)
            logger.error(msg)
            exit_code = 1
            collector.exit_code = exit_code
            report = collector.build()
            write_report(report, Path(report_path))
            print(render_text(report))
            sys.exit(exit_code)

    common_params = {
        'gears': ', '.join(map(str, gears)),
        'extras': ', '.join(map(str, extras)),
        'force': is_force,
        'autoheal': is_autoheal,
        'skip-force-rollback': is_skip_force_rollback,
        'debug': is_debug,
    }
    registry_params = {
        'registry-type': registry_type,
        'registry-username': credentials.username if credentials is not None else '',
        'registry-password': credentials.password if credentials is not None else '',
        'insecure-registry': is_insecure,
        'registry-url': registry_url or '',
    }
    git_params = {
        'repo': repo,
        'branches': ', '.join(branches),
        'token': token,
        'message': message,
        'git-username': username,
        'git-email': email,
    }
    display_params({'Common': common_params, 'Registry': registry_params, 'Git': git_params})

    if gears == ():
        raise CLIParamsError('Gears for installation are not specified')
    if registry_url and registry_type != 'Custom':
        raise CLIParamsError('--registry parameter can only be used with --registry-type=Custom')
    set_level(is_debug)

    sources, gears = gears, get_gears(gears)
    registry = RegistryInfo(
        credentials=credentials,
        type=RegistryTypes(registry_type),
        is_insecure=is_insecure,
        registry_url=registry_url,
    )
    try:
        install(
            gears, sources, repo, branches, token, extras=extras,
            commit_message=message, username=username, user_email=email,
            registry=registry, is_skip_force_rollback=is_skip_force_rollback,
            is_skip_project_description=is_skip_project_description,
            is_skip_project_icon=is_skip_project_icon,
            is_autoheal=is_autoheal, is_force=is_force,
            report_collector=collector,
        )
    except SystemExit as e:
        exit_code = e.code if isinstance(e.code, int) else 1
        if not collector.errors:
            collector.add_error(f"Exited with code {exit_code}")
        sys.exit(exit_code)
    except KeyboardInterrupt:
        exit_code = 1
        if not collector.errors:
            collector.add_error("Run interrupted by user")
        logger.error("Run interrupted by user")
        sys.exit(exit_code)
    except Exception as e:
        collector.add_error(str(e))
        logger.error(str(e))
        exit_code = 1
        sys.exit(exit_code)
    finally:
        collector.exit_code = exit_code
        report = collector.build()
        write_report(report, Path(report_path))
        print(render_text(report))


@click.command(name='uninstall', cls=ExtraCommand)
@click.argument('gears', nargs=-1, type=Package, required=False)
@click.option(
    '-r', '--repo', 'repo', type=str, required=True,
    help='Gitlab repository url', metavar='URL'
)
@click.option(
    '-b', '--branch', 'branches', type=str, required=False, multiple=True,
    help='Branches in which to uninstall the gears (default: CI_DEFAULT_BRANCH)', metavar='BRANCH...'
)
@click.option(
    '--gear-name', 'gear_names', type=str, required=False, multiple=True,
    help='Uninstall only specific gear names from state file (can be used multiple times)', metavar='NAME...'
)
@click.option(
    '-t', '--token', type=str, envvar='GSF_GIT_TOKEN', required=True,
    help='Gitlab access token'
)
@click.option(
    '--extra', 'extras', type=ExtraParamTuple([
        click.STRING, click.STRING, click.Choice(['masked', 'no-masked'], case_sensitive=False),
        ExpandedType()
    ]),
    multiple=True,
    help=(
        'Extra parameters to be passed to the package API: variable name, '
        'value, masked/no-masked, [expanded/no-expanded] (default: depends on GitLab version)'
    ),
    metavar='<NAME VALUE MASKED [EXPANDED]>...'
)
@click.option(
    '--extra-external', 'extras_external', type=ExternalExtraParamTuple([
        click.STRING, click.STRING, click.Choice(['masked', 'no-masked'], case_sensitive=False),
        ExpandedType()
    ]),
    multiple=True,
    help=(
        'External Extra parameters to be passed to the package API: variable name, '
        'value, masked/no-masked, [expanded/no-expanded] (default: depends on GitLab version)'
    ),
    metavar='<NAME VALUE MASKED [EXPANDED]>...'
)
@click.option(
    '--message', type=str, default='Uninstalled gear(s)',
    help='Commit message'
)
@click.option(
    '--git-username', 'username', type=str, envvar='GSF_GIT_USERNAME', default=GIT_USERNAME,
    help='Username under which the commit will be made to the repository', metavar='USER'
)
@click.option(
    '--git-email', 'email', type=str, envvar='GSF_GIT_EMAIL', default=GIT_EMAIL,
    help='User email under which the commit will be made to the repository', metavar='EMAIL'
)
@click.option(
    '--registry-type',
    type=click.Choice([registry_type.value for registry_type in RegistryTypes], case_sensitive=False),
    required=False, default='Autodetect',
    help='Specify the registry type or use automatic detection'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-username', type=str, required=False, default=None,
    help='Username for basic authentication in the registry when downloading Gears'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-password', type=str, required=False, default=None,
    help='Password for basic authentication in the registry when downloading Gears'
)
@click.option(
    '--insecure-registry', 'is_insecure', is_flag=True, default=False,
    help='Allow insecure connections to the registry (use HTTP instead of HTTPS)'
)
@click.option(
    '--registry', 'registry_url', type=str, required=False, default=None,
    help='Custom registry URL for authentication (required when --registry-type=Custom)'
)
@click.option(
    '--skip-project-description', 'is_skip_project_description', is_flag=True, default=False,
    help='Warn instead of exit on project description mismatch'
)
@click.option(
    '--skip-project-icon', 'is_skip_project_icon', is_flag=True, default=False,
    help='Warn instead of exit on project icon mismatch'
)
@click.option(
    '-f', '--force', 'is_force', is_flag=True, default=False,
    help='Forced uninstallation: change of files, CI/CD variables as specified in gear'
)
@click.option('--debug', 'is_debug', is_flag=True, default=False, help='Show debug level messages')
@click.option(
    '--report-path', 'report_path', type=str, default=str(DEFAULT_REPORT_PATH),
    show_default=True, envvar='GSF_REPORT_PATH',
    help='Path to write the machine-readable execution report JSON',
)
def uninstall_command(
        gears: tuple[HookSpec, ...], repo: str,
        branches: tuple[str, ...], token: str, extras: tuple[ExtraParam, ...], extras_external: tuple[ExtraParam],
        message: str, username: str, email: str,
        registry_type: str, registry_username: str | None, registry_password: str | None,
        is_insecure: bool, registry_url: str | None,
        is_skip_project_description: bool, is_skip_project_icon: bool,
        is_force: bool, is_debug: bool,
        gear_names: tuple[str, ...],
        report_path: str,
        *args, **kwargs  # dont delete, these parameters for plugin manager
    ):
    """ Uninstall gears from branches in repository

    It is necessary to have gears, since the manager interacts with the delete package api

    \b
    GEARS                         Uninstall all listed gears as
                                  1. image: <registry>/<repository>/<name>:<tag>, e.g.
                                  artifactory.company.com/path-to/your-image:1.0.0
                                  2. .tar.gz archive: /path/to/archive.tar.gz, e.g.
                                  your-archive@1.0.0.tar.gz
                                  3. source code files: /path/to/gear directory, e.g.
                                  your-gear@1.0.0

    When no GEARS are provided, uninstalls all GSF packages from the state file.
    Use --gear-name to filter specific gears.
    """
    extras = extras + extras_external
    credentials = resolve_credentials(registry_username, registry_password)
    banner(version=__version__, output_func=logger.info)

    collector = ReportCollector(command="uninstall", repo_url=repo)
    exit_code = 0

    # Handle default branch from CI_DEFAULT_BRANCH
    if not branches:
        default_branch = os.environ.get('CI_DEFAULT_BRANCH')
        if default_branch:
            branches = (default_branch,)
        else:
            msg = 'Branch is required. Use -b/--branch or set CI_DEFAULT_BRANCH environment variable'
            collector.add_error(msg)
            logger.error(msg)
            exit_code = 1
            collector.exit_code = exit_code
            report = collector.build()
            write_report(report, Path(report_path))
            print(render_text(report))
            sys.exit(exit_code)

    common_params = {
        'gears': ', '.join(map(str, gears)) if gears else
            f"(From state file) {', '.join(gear_names) if gear_names else '(All)'}",
        'extras': ', '.join(map(str, extras)),
        'force': is_force,
        'debug': is_debug,
    }
    registry_params = {
        'registry-type': registry_type,
        'registry-username': credentials.username if credentials is not None else '',
        'registry-password': credentials.password if credentials is not None else '',
        'insecure-registry': is_insecure,
        'registry-url': registry_url or '',
    }
    git_params = {
        'repo': repo,
        'branches': ', '.join(branches),
        'token': token,
        'message': message,
        'git-username': username,
        'git-email': email,
    }
    display_params({'Common': common_params, 'Registry': registry_params, 'Git': git_params})

    if registry_url and registry_type != 'Custom':
        raise CLIParamsError('--registry parameter can only be used with --registry-type=Custom')
    set_level(is_debug)

    gears = get_gears(gears)
    registry = RegistryInfo(
        credentials=credentials,
        type=RegistryTypes(registry_type),
        is_insecure=is_insecure,
        registry_url=registry_url,
    )
    try:
        uninstall(
            gears, repo, branches, token, extras=extras,
            commit_message=message, username=username, user_email=email,
            registry=registry, is_skip_project_description=is_skip_project_description,
            is_skip_project_icon=is_skip_project_icon, is_force=is_force,
            gear_names=gear_names,
            report_collector=collector,
        )
    except SystemExit as e:
        exit_code = e.code if isinstance(e.code, int) else 1
        if not collector.errors:
            collector.add_error(f"Exited with code {exit_code}")
        sys.exit(exit_code)
    except KeyboardInterrupt:
        exit_code = 1
        if not collector.errors:
            collector.add_error("Run interrupted by user")
        logger.error("Run interrupted by user")
        sys.exit(exit_code)
    except Exception as e:
        collector.add_error(str(e))
        logger.error(str(e))
        exit_code = 1
        sys.exit(exit_code)
    finally:
        collector.exit_code = exit_code
        report = collector.build()
        write_report(report, Path(report_path))
        print(render_text(report))


@click.command(name='list')
def list_command():
    """ List installed gears: in develop """
    raise NotImplementedError("In development")


@click.command(name='version')
def version_command():
    """ Show version """
    print(__version__)


@click.command(name='template')
@click.argument('gears', nargs=-1, type=Package)
@click.option(
    '--extravar', 'extravars', type=(str, str), multiple=True,
    help='Extra context variable for template rendering: variable name and value',
    metavar='<NAME VALUE>...'
)
@click.option(
    '--registry-type',
    type=click.Choice([registry_type.value for registry_type in RegistryTypes], case_sensitive=False),
    required=False, default='Autodetect',
    help='Specify the registry type or use automatic detection'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-username', type=str, required=False, default=None,
    help='Username for basic authentication in the registry when downloading Gears'
)
@click.option(
    # env variable is specified in resolve_credentials because of priority
    '--registry-password', type=str, required=False, default=None,
    help='Password for basic authentication in the registry when downloading Gears'
)
@click.option(
    '--insecure-registry', 'is_insecure', is_flag=True, default=False,
    help='Allow insecure connections to the registry (use HTTP instead of HTTPS)'
)
@click.option(
    '--registry', 'registry_url', type=str, required=False, default=None,
    help='Custom registry URL for authentication (required when --registry-type=Custom)'
)
@click.option(
    '-d', '--directory', type=click.Path(dir_okay=True, file_okay=False, path_type=Path),
    default=None,
    help='Directory where generated files will be written. If not specified, a preview is shown in stdout'
)
@click.option(
    '-o', '--output', 'output_file', type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help='File where the rendered template output will be captured (instead of stdout)'
)
@click.option('--debug', 'is_debug', is_flag=True, default=False, help='Show debug level messages')
def template_command(
        gears: tuple[HookSpec, ...], extravars: tuple[tuple[str, str], ...],
        registry_type: str, registry_username: str | None, registry_password: str | None,
        is_insecure: bool, registry_url: str | None, directory: Path | None, output_file: Path | None, is_debug: bool,
        *args, **kwargs  # dont delete, these parameters for plugin manager
    ):
    """ Template out gear templates and show the generated files in stdout

    \b
    GEARS                         Render templates from gears specified as:
                                  1. image: <registry>/<repository>/<name>:<tag>, e.g.
                                  artifactory.company.com/path-to/your-image:1.0.0
                                  2. .tar.gz archive: /path/to/archive.tar.gz, e.g.
                                  your-archive@1.0.0.tar.gz
                                  3. source code files: /path/to/gear directory, e.g.
                                  your-gear@1.0.0
    """
    credentials = resolve_credentials(registry_username, registry_password)
    banner(version=__version__, output_func=logger.info)

    common_params = {
        'gears': ', '.join(map(str, gears)) if gears else '',
        'extravars': ', '.join(f'{name}={value}' for name, value in extravars),
        'directory': directory.absolute() if directory is not None else '<stdout preview>',
        'debug': is_debug,
    }
    registry_params = {
        'registry-type': registry_type,
        'registry-username': credentials.username if credentials is not None else '',
        'registry-password': credentials.password if credentials is not None else '',
        'insecure-registry': is_insecure,
        'registry-url': registry_url or '',
    }
    display_params({'Gears': common_params, 'Registry': registry_params})

    if gears == ():
        raise CLIParamsError('Gears for templating are not specified')
    if registry_url and registry_type != 'Custom':
        raise CLIParamsError('--registry parameter can only be used with --registry-type=Custom')
    set_level(is_debug)

    gears = get_gears(gears)
    registry = RegistryInfo(
        credentials=credentials,
        type=RegistryTypes(registry_type),
        is_insecure=is_insecure,
        registry_url=registry_url,
    )
    try:
        show_template(gears, extravars, registry=registry, directory=directory, output_file=output_file)
    except Exception as e:
        logger.error(str(e))
        sys.exit(1)


@click.group()
@click.version_option(__version__, message='%(version)s')
def cli():
    """ The package manager for Git providers. """


# Dynamic addition so that plugins can add their own parameters
download_command = add_options(download_command, managers)
install_command = add_options(install_command, managers)
uninstall_command = add_options(uninstall_command, managers)

cli.add_command(download_command, name='download')
cli.add_command(install_command, name='install')
cli.add_command(uninstall_command, name='uninstall')
cli.add_command(list_command, name='list')
cli.add_command(version_command, name='version')
cli.add_command(template_command, name='template')


if __name__ == '__main__':
    cli(prog_name='gsf', show_default=True)
