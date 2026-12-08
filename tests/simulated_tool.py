#!/usr/bin/env python3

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

"""Simulated tool device for testing the tool communication forwarder.

On a real robot, the controller provides the tool flange's serial interface as a tty device at
``/dev/ur-ttylink/ttyTool`` inside the URCap container. URSim does not provide this device, so this
script creates a pseudo terminal (pty) and links its slave side to that path. Anything written to
the device by the forwarder is handled by a tiny line-based protocol and answered through the same
pty, just like a real tool would do.

Protocol (ASCII, every message is terminated by ``\\n``):

    PING            -> PONG
    ID              -> SIMULATED_TOOL
    ECHO <payload>  -> <payload>
    <anything else> -> ERR unknown command

This script only uses the Python standard library, as it is executed inside the URCap's backend
container.
"""

import argparse
import os
import signal
import sys
import tty

DEFAULT_LINK = "/dev/ur-ttylink/ttyTool"
TOOL_ID = b"SIMULATED_TOOL"


def handle_request(line: bytes) -> bytes:
    """Return the answer of the simulated tool to a single request line (without terminator)."""
    line = line.rstrip(b"\r")
    if line == b"PING":
        return b"PONG"
    if line == b"ID":
        return TOOL_ID
    if line.startswith(b"ECHO "):
        return line[len(b"ECHO "):]
    return b"ERR unknown command"


def create_pty(link_path: str):
    """Create a raw pty and link its slave side to ``link_path``.

    Returns the (master, slave) file descriptors. The slave fd is kept open on purpose: without it,
    reads on the master fail with EIO whenever no other process (i.e. the forwarder) has the device
    open.
    """
    master, slave = os.openpty()
    tty.setraw(slave)
    slave_name = os.ttyname(slave)

    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    if os.path.lexists(link_path):
        os.remove(link_path)
    os.symlink(slave_name, link_path)
    return master, slave


def serve(master: int):
    buffer = b""
    while True:
        data = os.read(master, 4096)
        if not data:
            continue
        buffer += data
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            answer = handle_request(line)
            print(f"request: {line!r} -> answer: {answer!r}", flush=True)
            os.write(master, answer + b"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--link", default=DEFAULT_LINK,
                        help=f"Path at which the simulated tty is provided (default: {DEFAULT_LINK})")
    args = parser.parse_args()

    master, _slave = create_pty(args.link)

    def cleanup(*_):
        if os.path.islink(args.link):
            os.remove(args.link)
        sys.exit(0)

    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    print(f"Simulated tool listening on {args.link} -> {os.readlink(args.link)}", flush=True)
    serve(master)


if __name__ == "__main__":
    main()
