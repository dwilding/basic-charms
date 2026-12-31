# Copyright 2026 Canonical Ltd.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# The integration tests use the Jubilant library and the pytest-jubilant plugin.
# See https://documentation.ubuntu.com/ops/latest/howto/write-integration-tests-for-a-charm/
#
# pytest-jubilant provides a module-scoped `juju` fixture that creates a temporary Juju model.
# The `charm` fixture is defined in conftest.py.

import logging
import pathlib

import jubilant
import pytest
import yaml

logger = logging.getLogger(__name__)

METADATA = yaml.safe_load(pathlib.Path("charmcraft.yaml").read_text())
APP_NAME = METADATA["name"]


@pytest.mark.juju_setup
def test_deploy(charm: pathlib.Path, juju: jubilant.Juju):
    """Deploy the charm under test."""
    resources = {
        "demo-server-image": METADATA["resources"]["demo-server-image"]["upstream-source"]
    }
    juju.deploy(charm, app=APP_NAME, resources=resources)
    juju.wait(jubilant.all_active)


def _count_markers(juju: jubilant.Juju) -> int:
    """Count the upgrade-charm-fired markers currently in the model debug log."""
    log = juju.debug_log(limit=5000)
    return log.count("upgrade-charm-fired")


def test_same_resource_content_triggers_no_event(
    charm: pathlib.Path, juju: jubilant.Juju, tmp_path: pathlib.Path
):
    """Attaching a resource with the same content should not trigger an event.

    The pending "How to manage resources" documentation claims that when a resource is
    attached with content identical to the current content, Juju does not trigger an
    event. This test verifies that claim by attaching a file resource twice: first with
    new content (which should trigger upgrade-charm), then with the same content again
    (which should not).
    """
    # Baseline: no upgrade-charm should have fired during a fresh deploy.
    baseline_markers = _count_markers(juju)

    # Attach a file resource with new content. Different content should trigger
    # upgrade-charm, so the marker count must increase.
    file_v1 = tmp_path / "config-v1.txt"
    file_v1.write_text("version-1")
    juju.cli("attach-resource", APP_NAME, f"config-file={file_v1}")
    juju.wait(jubilant.all_agents_idle)
    markers_after_new = _count_markers(juju)
    assert markers_after_new > baseline_markers, (
        "attaching a resource with new content did not trigger upgrade-charm"
    )

    # Attach a file resource with the same content. The documentation claims Juju
    # does not trigger an event in this case, so the marker count must not change.
    file_same = tmp_path / "config-v1-same.txt"
    file_same.write_text("version-1")
    juju.cli("attach-resource", APP_NAME, f"config-file={file_same}")
    juju.wait(jubilant.all_agents_idle)
    markers_after_same = _count_markers(juju)
    assert markers_after_same == markers_after_new, (
        "attaching a resource with the same content triggered an event"
    )
