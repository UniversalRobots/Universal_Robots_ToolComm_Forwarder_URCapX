# -- BEGIN LICENSE BLOCK ----------------------------------------------
# Copyright 2026 Universal Robots A/S
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice, this
#    list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived from
#    this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
# -- END LICENSE BLOCK ------------------------------------------------

"""Fixtures for testing the tool communication forwarder URCapX against a PolyScope X URSim.

Requirements:
  * A PolyScope X URSim docker container is running (``URSIM_CONTAINER``, default ``ursim``) and
    reachable at ``URSIM_HOST`` (default ``192.168.56.101``).
  * The tool-comm-forwarder URCapX is installed in that URSim.

URSim does not provide the tool flange's tty to URCap containers, so a simulated tool
(``simulated_tool.py``) is started inside the URCap's backend container. It creates a pty at
``/dev/ur-ttylink/ttyTool``, the path where the real robot provides the tool tty.
"""

import json
import os
import pathlib
import socket
import subprocess
import time
import urllib.request

import pytest

URSIM_HOST = os.environ.get("URSIM_HOST", "192.168.56.101")
URSIM_CONTAINER = os.environ.get("URSIM_CONTAINER", "ursim")
FORWARDER_PORT = int(os.environ.get("FORWARDER_PORT", "54321"))

BACKEND_CONTAINER = "universal-robots_tool-comm-forwarder_tool-comm-forwarder-backend"
REST_URL = f"http://{URSIM_HOST}/universal-robots/tool-comm-forwarder/tool-comm-forwarder-backend/rest-api"
TOOL_LINK = "/dev/ur-ttylink/ttyTool"
LOCK_FILE = "/tmp/lock_tty"
SIMULATOR_SCRIPT = pathlib.Path(__file__).parent / "simulated_tool.py"
SIMULATOR_PATH = "/tmp/simulated_tool.py"
SIMULATOR_PID = "/tmp/simulated_tool.pid"
SIMULATOR_LOG = "/tmp/simulated_tool.log"


def wait_for(condition, timeout: float, interval: float = 0.5, message: str = ""):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(interval)
    raise TimeoutError(message or "Condition not met within timeout")


def backend_exec(cmd: list, stdin: bytes = None, detach: bool = False, check: bool = True):
    """Execute a command inside the URCap backend container.

    URCap containers run in a docker daemon inside the URSim container, hence the nested exec.
    """
    inner = ["docker", "exec"] + (["-i"] if stdin is not None else []) + (["-d"] if detach else [])
    outer = ["docker", "exec"] + (["-i"] if stdin is not None else [])
    return subprocess.run(outer + [URSIM_CONTAINER] + inner + [BACKEND_CONTAINER] + cmd,
                          input=stdin, capture_output=True, check=check)


def rest(endpoint: str, payload: dict = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(f"{REST_URL}/{endpoint}", data=data,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def port_open() -> bool:
    try:
        with socket.create_connection((URSIM_HOST, FORWARDER_PORT), timeout=1):
            return True
    except OSError:
        return False


def wait_for_forwarding_ready(timeout: float = 10):
    """Wait until the forwarder accepts connections and the tool tty is not in use.

    Every connection to the forwarder (including the port check and the backend's own
    ``is_server_running`` check) opens the tool tty and holds its lock file for a moment after the
    connection is closed. socat immediately closes a connection that is made while the lock is
    held, so wait until it is released.
    """
    wait_for(port_open, timeout=timeout, message="Forwarding port did not open")
    wait_for(lambda: backend_exec(["test", "-e", LOCK_FILE], check=False).returncode != 0,
             timeout=timeout, interval=0.2, message="Tool tty lock was not released")


@pytest.fixture(scope="session")
def backend():
    """Wait until the URCap's backend container and its REST API are available."""
    def container_running():
        result = subprocess.run(["docker", "exec", URSIM_CONTAINER, "docker", "inspect", "-f",
                                 "{{.State.Running}}", BACKEND_CONTAINER],
                                capture_output=True, text=True)
        return result.stdout.strip() == "true"

    wait_for(container_running, timeout=120,
             message=f"Backend container {BACKEND_CONTAINER} is not running in {URSIM_CONTAINER}. "
                     "Is the tool-comm-forwarder URCapX installed?")

    def rest_available():
        try:
            rest("is_server_running")
            return True
        except OSError:
            return False

    wait_for(rest_available, timeout=60, message=f"REST API at {REST_URL} not reachable")


@pytest.fixture(scope="session")
def simulated_tool(backend):
    """Run the simulated tool inside the backend container, providing the tool tty."""
    # Make sure no simulator of an aborted earlier test run is still around
    backend_exec(["pkill", "-f", SIMULATOR_PATH], check=False)
    backend_exec(["sh", "-c", f"cat > {SIMULATOR_PATH}"], stdin=SIMULATOR_SCRIPT.read_bytes())
    backend_exec(["sh", "-c", f"echo $$ > {SIMULATOR_PID}; "
                              f"exec python3 -u {SIMULATOR_PATH} --link {TOOL_LINK} > {SIMULATOR_LOG} 2>&1"],
                 detach=True)
    wait_for(lambda: backend_exec(["test", "-L", TOOL_LINK], check=False).returncode == 0,
             timeout=10, message="Simulated tool did not create the tty link")
    yield
    log = backend_exec(["cat", SIMULATOR_LOG], check=False).stdout.decode()
    print(f"Simulated tool log:\n{log}")
    backend_exec(["sh", "-c", f"kill $(cat {SIMULATOR_PID})"], check=False)


@pytest.fixture(scope="session")
def initial_forwarding_state(backend):
    """Restore the forwarding state found before the tests ran, as it is persisted by the URCap."""
    was_running = rest("is_server_running")["running"]
    yield was_running
    rest("socat_server", {"action": "start" if was_running else "stop"})


@pytest.fixture
def forwarding(initial_forwarding_state, simulated_tool):
    """Make sure tool forwarding is active."""
    if not rest("is_server_running")["running"]:
        assert rest("socat_server", {"action": "start"})["success"]
    wait_for_forwarding_ready()
