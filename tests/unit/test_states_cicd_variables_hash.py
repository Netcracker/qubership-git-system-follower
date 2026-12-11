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

"""Tests for CI/CD variable state hash compatibility across GSF versions.

GSF 0.7.4 added the `expanded` field to CICDVariable and started hashing it as
part of the package CI/CD variables state. State written by older GSF versions
does not contain that field, so the hash must still be accepted.
"""

from unittest.mock import Mock

import pytest
import yaml

from git_system_follower.errors import HashesMismatch
from git_system_follower.package.cicd_variables import CICDVariable, get_cicd_variables
from git_system_follower.states import StateFile


LEGACY_VARIABLE = {
    'name': 'TEMPLATE',
    'value': 'onsite',
    'env': '*',
    'masked': False,
}
CURRENT_VARIABLE = {**LEGACY_VARIABLE, 'expanded': True}


def _state_raw(cicd_variables_hash: str) -> bytes:
    helper = StateFile()
    package = {
        'name': 'test-gear',
        'version': '1.0.0',
        'cicd_variables': {
            'names': ['TEMPLATE'],
            'managed_by_gsf': ['TEMPLATE'],
            'hash': cicd_variables_hash,
        },
    }
    return yaml.safe_dump({
        'hash': helper._StateFile__get_hash([package]),
        'packages': [package],
    }).encode()


def _load_state(cicd_variables_hash: str, current_variable: dict) -> StateFile:
    return StateFile(
        raw=_state_raw(cicd_variables_hash),
        current_cicd_variables={'TEMPLATE': CICDVariable(**current_variable)},
    )


@pytest.mark.unit
def test_legacy_cicd_variables_hash_without_expanded_is_accepted():
    """State written before 0.7.4 remains readable and is migrated in memory."""
    helper = StateFile()
    legacy_hash = helper._StateFile__get_hash([LEGACY_VARIABLE])
    current_hash = helper._StateFile__get_hash([CURRENT_VARIABLE])

    state = _load_state(legacy_hash, CURRENT_VARIABLE)

    package = state.get_package({'name': 'test-gear'}, for_delete=False)
    assert package is not None
    assert package['cicd_variables']['hash'] == current_hash


@pytest.mark.unit
def test_current_cicd_variables_hash_with_expanded_is_accepted():
    """State written by 0.7.4+ keeps working."""
    helper = StateFile()
    current_hash = helper._StateFile__get_hash([CURRENT_VARIABLE])

    state = _load_state(current_hash, CURRENT_VARIABLE)

    package = state.get_package({'name': 'test-gear'}, for_delete=False)
    assert package is not None
    assert package['cicd_variables']['hash'] == current_hash


@pytest.mark.unit
def test_changed_cicd_variables_still_fail_hash_check():
    """A real variable change must not be hidden by the legacy hash fallback."""
    helper = StateFile()
    legacy_hash = helper._StateFile__get_hash([LEGACY_VARIABLE])
    changed_variable = {**CURRENT_VARIABLE, 'value': 'changed'}

    with pytest.raises(HashesMismatch, match='CI/CD variables hash specified in state file'):
        _load_state(legacy_hash, changed_variable)


@pytest.mark.unit
@pytest.mark.parametrize("raw, expected_expanded", [(False, True), (True, False)])
def test_get_cicd_variables_reads_expanded_from_raw(raw, expected_expanded):
    """0.7.3 must populate `expanded` so it can verify state written by 0.7.4."""
    remote_variable = Mock()
    remote_variable.key = 'TEMPLATE'
    remote_variable.value = 'onsite'
    remote_variable.environment_scope = '*'
    remote_variable.masked = False
    remote_variable.raw = raw
    project = Mock()
    project.variables.list.return_value = iter([remote_variable])

    variables = get_cicd_variables(project)

    assert variables['TEMPLATE']['expanded'] is expected_expanded
