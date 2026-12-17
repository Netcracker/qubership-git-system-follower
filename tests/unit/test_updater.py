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
from git_system_follower.package.updater import get_version_dirs
from git_system_follower.typings.package import PackageLocalData


@pytest.mark.unit
def test_get_version_dirs_quarterly_to_semver_with_intermediate_versions(tmp_path):
    """Test that intermediate semver versions are included when upgrading from quarterly to semver"""
    # Create mock package structure
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    # Create version directories
    quarterly_versions = ["v26.3_main_r1.0.2", "v26.3_main_r1.0.3", "v26.3_main_r1.0.4"]
    semver_versions = ["2.0.0", "2.0.1", "2.1.0", "2.2.0"]

    for v in quarterly_versions + semver_versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    # Create package data
    package = PackageLocalData({
        "name": "test-gear",
        "version": "2.2.0",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    # State version is quarterly
    start_version = "v26.3_main_r1.0.2"

    # Get version directories
    versions, current_version = get_version_dirs(package, start_version)

    # Extract version names
    version_names = [v.name for v in versions]

    # Should include all quarterly > start (in order)
    assert version_names.index("v26.3_main_r1.0.3") < version_names.index("v26.3_main_r1.0.4")

    # Should include all semver <= target (in order, after quarterly)
    assert version_names.index("v26.3_main_r1.0.4") < version_names.index("2.0.0")
    assert version_names.index("2.0.0") < version_names.index("2.0.1")
    assert version_names.index("2.0.1") < version_names.index("2.1.0")
    assert version_names.index("2.1.0") < version_names.index("2.2.0")

    # Should NOT include the start version
    assert "v26.3_main_r1.0.2" not in version_names

    # Current version should be the start version
    assert current_version.name == "v26.3_main_r1.0.2"


@pytest.mark.unit
def test_get_version_dirs_quarterly_to_semver_no_intermediate(tmp_path):
    """Test quarterly to semver with no intermediate versions"""
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    # Create version directories
    quarterly_versions = ["24.1_start", "24.2_mid"]
    semver_versions = ["1.0.0"]

    for v in quarterly_versions + semver_versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    package = PackageLocalData({
        "name": "test-gear",
        "version": "1.0.0",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    start_version = "24.1_start"

    versions, current_version = get_version_dirs(package, start_version)
    version_names = [v.name for v in versions]

    assert "24.2_mid" in version_names
    assert "1.0.0" in version_names
    assert "24.1_start" not in version_names
    assert current_version.name == "24.1_start"


@pytest.mark.unit
def test_get_version_dirs_semver_to_semver(tmp_path):
    """Test normal semver to semver update"""
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    semver_versions = ["1.0.0", "1.1.0", "1.2.0", "2.0.0"]

    for v in semver_versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    package = PackageLocalData({
        "name": "test-gear",
        "version": "2.0.0",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    start_version = "1.0.0"

    versions, current_version = get_version_dirs(package, start_version)
    version_names = [v.name for v in versions]

    # Should include all versions > start and <= target
    assert "1.1.0" in version_names
    assert "1.2.0" in version_names
    assert "2.0.0" in version_names
    assert "1.0.0" not in version_names
    assert current_version.name == "1.0.0"


@pytest.mark.unit
def test_get_version_dirs_quarterly_to_quarterly(tmp_path):
    """Test quarterly to quarterly update"""
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    quarterly_versions = ["24.1_start", "24.2_mid", "24.3_end"]

    for v in quarterly_versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    package = PackageLocalData({
        "name": "test-gear",
        "version": "24.3_end",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    start_version = "24.1_start"

    versions, current_version = get_version_dirs(package, start_version)
    version_names = [v.name for v in versions]

    assert "24.2_mid" in version_names
    assert "24.3_end" in version_names
    assert "24.1_start" not in version_names
    assert current_version.name == "24.1_start"


@pytest.mark.unit
def test_get_version_dirs_semver_to_semver_downgrade_ordering_regression(tmp_path):
    """Regression test: versions must sort by semver, not alphabetically.

    Alphabetically, 'v0.10.0' < 'v0.10.1' < 'v0.9.2' (because '1' < '9' at string pos 4).
    Semantically, 'v0.9.2' < 'v0.10.0' < 'v0.10.1'. GSF must apply updates in semver order.
    """
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    # Versions where alphabetical order differs from semver order.
    # v0.9.0 is the start (installed) version; v0.9.2, v0.10.0, v0.10.1 are update targets.
    versions = ["v0.9.0", "v0.10.0", "v0.10.1", "v0.9.2"]

    for v in versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    package = PackageLocalData({
        "name": "test-gear",
        "version": "v0.10.1",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    start_version = "v0.9.0"

    versions_found, current_version = get_version_dirs(package, start_version)
    version_names = [v.name for v in versions_found]

    # All update versions should be included (all > start and <= target)
    assert set(version_names) == {"v0.9.2", "v0.10.0", "v0.10.1"}

    # Must be in semver order, NOT alphabetical order.
    # Alphabetical would wrongly give: v0.10.0, v0.10.1, v0.9.2
    assert version_names.index("v0.9.2") < version_names.index("v0.10.0")
    assert version_names.index("v0.10.0") < version_names.index("v0.10.1")

    assert current_version.name == start_version


@pytest.mark.unit
def test_get_version_dirs_missing_start_version(tmp_path, caplog):
    """
    Test update when installed version directory doesn't exist
    (e.g., installed via init with non-standard version)
    """
    package_dir = tmp_path / "package"
    scripts_dir = package_dir / "git-system-follower-package" / "scripts"

    # Create version directories for real releases only (with v prefix to match start_version)
    semver_versions = ["v2.0.0", "v2.1.0", "v2.1.1", "v2.5.1"]

    for v in semver_versions:
        (scripts_dir / v).mkdir(parents=True, exist_ok=True)

    package = PackageLocalData({
        "name": "test-gear",
        "version": "v2.5.1",
        "path": package_dir,
        "dependencies": [],
        "type": "gitlab-ci-pipeline"
    })

    # State version is a non-standard version that was installed via init (not a real release)
    # v2.1.0-1 is a post-release version of v2.1.0, so it's > v2.1.0 but < v2.1.1
    start_version = "v2.1.0-1"

    with pytest.raises(SystemExit) as exc_info:
        get_version_dirs(package, start_version)

    assert exc_info.value.code == 1
    # Check suggestion logged via logger.error
    assert "Update failed for 'test-gear':" in caplog.text
    assert f"version directory for installed version '{start_version}' not found in package scripts" in caplog.text
    assert "Available versions in package: v2.0.0, v2.1.0, v2.1.1, v2.5.1" in caplog.text
    assert "To fix uninstall the currently installed gear using the same gear" in caplog.text
    assert "then install/update as per your plan" in caplog.text
