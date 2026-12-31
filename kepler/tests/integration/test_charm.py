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
import time

import jubilant
import pytest
import yaml

logger = logging.getLogger(__name__)

METADATA = yaml.safe_load(pathlib.Path("charmcraft.yaml").read_text())
APP_NAME = METADATA["name"]

# The marker the charm logs whenever it handles an upgrade-charm event.
_MARKER = "upgrade-charm-fired"

# On a Kubernetes sidecar charm, the upgrade-charm event is deferred until Juju has
# recreated the charm container, so it can arrive well after the agents report idle.
# Poll the debug log for this long before concluding that no event is coming.
_SETTLE_TIMEOUT = 180
_POLL_INTERVAL = 5


@pytest.mark.juju_setup
def test_deploy(charm: pathlib.Path, juju: jubilant.Juju):
    """Deploy the charm under test."""
    resources = {
        "demo-server-image": METADATA["resources"]["demo-server-image"]["upstream-source"]
    }
    juju.deploy(charm, app=APP_NAME, resources=resources)
    juju.wait(jubilant.all_active)


def _count_markers(juju: jubilant.Juju) -> int:
    """Count the upgrade-charm markers in the model debug log.

    The model is fresh (pytest-jubilant creates one per test file), so the full log is
    small; reading all of it avoids the most recent lines crowding out earlier markers.
    """
    return juju.debug_log().count(_MARKER)


def _wait_for_marker_count(juju: jubilant.Juju, *, at_least: int, timeout: float) -> int:
    """Poll the debug log until the marker count reaches at_least, or timeout passes."""
    deadline = time.monotonic() + timeout
    count = _count_markers(juju)
    while count < at_least and time.monotonic() < deadline:
        time.sleep(_POLL_INTERVAL)
        count = _count_markers(juju)
    return count


def _resource_file() -> pathlib.Path:
    """Return the resource file path, in a location the juju snap can read.

    The juju snap can't read /tmp, so a file in pytest's tmp_path fails with "no such
    file or directory" (see the first probe run). Jubilant stages files for deploy()
    in the snap's common directory for the same reason; keep the probe's file there.
    """
    path = pathlib.Path.home() / "snap" / "juju" / "common" / "config-v1.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("version-1")
    return path


def test_same_resource_content_triggers_no_event(charm: pathlib.Path, juju: jubilant.Juju):
    """Attaching a resource with the same content should not trigger an event.

    The pending "How to manage resources" documentation claims that when a resource is
    attached with content identical to the current content, Juju does not trigger an
    event. This test verifies that claim by attaching a file resource twice: first with
    new content (which should trigger upgrade-charm), then with the same content again
    (which should not).

    On this Kubernetes charm the event is deferred until the charm container is
    recreated, so each measurement polls the debug log for a settle window rather
    than asserting immediately after the agents report idle. Both claims are measured
    before either is asserted, so one failed claim doesn't hide the other's evidence.
    """
    resource_file = _resource_file()

    # Baseline: a fresh deploy runs install and start, not upgrade-charm.
    baseline_markers = _count_markers(juju)

    # Claim A: attach new content. The marker count must increase.
    started = time.monotonic()
    juju.cli("attach-resource", APP_NAME, f"config-file={resource_file}")
    juju.wait(jubilant.all_agents_idle)
    markers_after_new = _wait_for_marker_count(
        juju, at_least=baseline_markers + 1, timeout=_SETTLE_TIMEOUT
    )
    claim_a_seconds = time.monotonic() - started

    # Claim B: attach the same content again. The marker count must not change. Wait
    # at least twice as long as claim A took, so a "no event" verdict isn't just a
    # measurement taken too early.
    juju.cli("attach-resource", APP_NAME, f"config-file={resource_file}")
    juju.wait(jubilant.all_agents_idle)
    markers_after_same = _wait_for_marker_count(
        juju,
        at_least=markers_after_new + 1,
        timeout=max(_SETTLE_TIMEOUT, 2 * claim_a_seconds),
    )

    problems = []
    if markers_after_new <= baseline_markers:
        problems.append(
            f"claim A failed: attaching new content produced no upgrade-charm event "
            f"within {claim_a_seconds:.0f}s"
        )
    if markers_after_same > markers_after_new:
        problems.append(
            "claim B failed: attaching the same content again triggered another "
            "upgrade-charm event"
        )
    assert not problems, "; ".join(problems)
