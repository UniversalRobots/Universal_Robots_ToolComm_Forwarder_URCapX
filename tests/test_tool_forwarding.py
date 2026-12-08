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

"""Integration tests: communicate with a (simulated) tool through the forwarder's TCP socket."""

import socket

import pytest

from conftest import FORWARDER_PORT, URSIM_HOST, port_open, rest, wait_for, wait_for_forwarding_ready
from tool_client import ToolClient


def connect() -> ToolClient:
    return ToolClient(URSIM_HOST, FORWARDER_PORT)


def test_forwarding_reports_running(forwarding):
    assert rest("is_server_running")["running"] is True


def test_ping(forwarding):
    with connect() as client:
        assert client.request("PING") == "PONG"


def test_tool_id(forwarding):
    with connect() as client:
        assert client.request("ID") == "SIMULATED_TOOL"


@pytest.mark.parametrize("payload", [
    "hello",
    "with spaces and symbols !\"#$%&'()*+,-./:;<=>?@[]^_{|}~",
    "x" * 2000,
])
def test_echo(forwarding, payload):
    with connect() as client:
        assert client.request(f"ECHO {payload}") == payload


def test_unknown_command(forwarding):
    with connect() as client:
        assert client.request("FOO") == "ERR unknown command"


def test_many_requests_on_one_connection(forwarding):
    with connect() as client:
        for i in range(100):
            assert client.request(f"ECHO {i}") == str(i)


def test_reconnect(forwarding):
    for i in range(5):
        with connect() as client:
            assert client.request(f"ECHO connection {i}") == f"connection {i}"


def test_stop_and_restart_forwarding(forwarding):
    assert rest("socat_server", {"action": "stop"})["success"]
    assert rest("is_server_running")["running"] is False
    wait_for(lambda: not port_open(), timeout=10, message="Port still open after stopping")
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection((URSIM_HOST, FORWARDER_PORT), timeout=2)

    assert rest("socat_server", {"action": "start"})["success"]
    assert rest("is_server_running")["running"] is True
    wait_for_forwarding_ready()
    with connect() as client:
        assert client.request("PING") == "PONG"


def test_restart_while_client_connected(forwarding):
    """Stopping the forwarder while a client is connected must not break later connections.

    Stopping kills the socat instance serving the connection, which holds the tty's lock file.
    """
    client = connect()
    assert client.request("PING") == "PONG"

    assert rest("socat_server", {"action": "stop"})["success"]
    with pytest.raises((ConnectionError, OSError)):
        client.request("PING")
    client.close()

    assert rest("socat_server", {"action": "start"})["success"]
    wait_for_forwarding_ready()
    with connect() as client:
        assert client.request("PING") == "PONG"
