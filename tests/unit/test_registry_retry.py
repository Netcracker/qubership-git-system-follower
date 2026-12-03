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

import pytest

from git_system_follower import download
from git_system_follower.download import (
    get_client, Artifactory, REGISTRY_MAX_WAIT, REGISTRY_POLL_WAIT,
)
from git_system_follower.errors import UnknownRegistryError
from git_system_follower.typings.registry import RegistryTypes, RegistryInfo


def _auto_registry() -> RegistryInfo:
    return RegistryInfo(
        credentials=None,
        type=RegistryTypes.auto,
        is_insecure=False,
        registry_url=None,
    )


def _disable_all_but_artifactory(monkeypatch) -> None:
    def not_this_type(*args, **kwargs) -> bool:
        return False

    for detector in ('is_dockerhub', 'is_gcpgar', 'is_nexus', 'is_awsecr'):
        monkeypatch.setattr(download, detector, not_this_type)

    # Keep the time-budget polling loop from actually sleeping in tests.
    monkeypatch.setattr(download, 'sleep', lambda *args: None)


@pytest.mark.unit
def test_retries_and_succeeds_when_detection_recovers(monkeypatch):
    """Detection fails twice, succeeds on attempt 3 - client is returned."""
    _disable_all_but_artifactory(monkeypatch)

    calls = []
    results = iter([False, False, True])

    def sometimes_artifactory(*args, **kwargs) -> bool:
        calls.append(1)
        return next(results)

    monkeypatch.setattr(download, 'is_artifactory', sometimes_artifactory)

    client = get_client('registry.example.com', registry=_auto_registry())

    assert isinstance(client, Artifactory)
    assert len(calls) == 3


@pytest.mark.unit
def test_raises_after_time_budget_is_exhausted(monkeypatch):
    """Detection never succeeds - same polling budget as branch waits."""
    _disable_all_but_artifactory(monkeypatch)

    calls = []

    def never_artifactory(*args, **kwargs) -> bool:
        calls.append(1)
        return False

    monkeypatch.setattr(download, 'is_artifactory', never_artifactory)

    max_attempts = REGISTRY_MAX_WAIT // REGISTRY_POLL_WAIT + 1

    with pytest.raises(UnknownRegistryError) as exc_info:
        get_client('registry.example.com', registry=_auto_registry())

    assert f'after {max_attempts} attempts' in str(exc_info.value)
    assert len(calls) == max_attempts
