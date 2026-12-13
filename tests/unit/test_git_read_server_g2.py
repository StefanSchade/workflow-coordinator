"""G-2 of FTR-WFC-CONTEXT-SCULPTING (slice CX4a): the name parameters of the
Git read sidecar's channel socket and relay, with today's constants as their
defaults, so the retrieval sidecar imports the Git-free framing instead of
copying it.

The relay text the Git read sidecar writes is written out literally here, as
it was before G-2, so a change to it -- through the new `relay_source` or
otherwise -- fails this file even where the existing Git read tests would
still pass. The existing Git read tests run unchanged beside it.
"""

from __future__ import annotations

import inspect
import os
from pathlib import Path
import stat

import pytest

from workflow_coordinator import git_read_server
from workflow_coordinator.git_read_server import (
    RELAY_INTERPRETER, RELAY_NAME, RELAY_SOURCE, SOCKET_NAME, ChannelSocket, bind_channel_socket, relay_argv,
    relay_source, write_relay,
)


pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

# The Git read relay before G-2, byte for byte.
TODAY_RELAY_SOURCE = '''\
"""WFC Git read relay: copies bytes between standard input and output and
the Git read sidecar's socket in the provider channel given as the only
argument. It parses nothing. Written by workflow_coordinator.git_read_server."""
import os
import socket
import sys
import threading


def copy_in(connection):
    try:
        while True:
            data = os.read(0, 65536)
            if not data:
                break
            connection.sendall(data)
    except OSError:
        pass
    try:
        connection.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def main():
    if len(sys.argv) != 2:
        return 2
    try:
        os.chdir(sys.argv[1])
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.connect('git-read.sock')
    except OSError:
        return 1
    thread = threading.Thread(target=copy_in, args=(connection,))
    thread.daemon = True
    thread.start()
    try:
        while True:
            data = connection.recv(65536)
            if not data:
                return 0
            view = memoryview(data)
            while view:
                view = view[os.write(1, view):]
    except OSError:
        return 1


if __name__ == '__main__':
    sys.exit(main())
'''


def test_the_git_relay_source_is_todays_text_byte_for_byte():
    assert (SOCKET_NAME, RELAY_NAME) == ('git-read.sock', 'git-read-relay.py')
    assert RELAY_SOURCE == TODAY_RELAY_SOURCE
    assert RELAY_SOURCE.encode('utf-8') == TODAY_RELAY_SOURCE.encode('utf-8')
    assert relay_source(SOCKET_NAME) == TODAY_RELAY_SOURCE


def test_relay_source_substitutes_only_the_socket_name():
    other = relay_source('retrieval.sock')
    assert other == TODAY_RELAY_SOURCE.replace("connection.connect('git-read.sock')",
                                               "connection.connect('retrieval.sock')")
    assert other.count("'retrieval.sock'") == 1 and 'git-read.sock' not in other


def test_the_new_name_parameters_default_to_todays_constants():
    def defaults(function) -> dict:
        return {name: parameter.default for name, parameter in inspect.signature(function).parameters.items()
                if parameter.default is not inspect.Parameter.empty}

    assert defaults(bind_channel_socket) == {'name': SOCKET_NAME}
    assert defaults(write_relay) == {'name': RELAY_NAME, 'source': RELAY_SOURCE}
    assert defaults(relay_argv) == {'name': RELAY_NAME}
    assert defaults(relay_source) == {}
    assert ChannelSocket.__dataclass_fields__['name'].default == SOCKET_NAME


def test_the_defaults_write_and_bind_exactly_what_they_did_before(tmp_path):
    channel = tmp_path / 'channel'
    channel.mkdir()
    path = write_relay(str(channel))
    assert path == str(channel / 'git-read-relay.py')
    assert (channel / 'git-read-relay.py').read_bytes() == TODAY_RELAY_SOURCE.encode('utf-8')
    assert relay_argv(str(channel)) == [RELAY_INTERPRETER, '-I', '-S', '-B', path, str(channel)]
    bound = bind_channel_socket(str(channel))
    try:
        assert bound.name == 'git-read.sock'
        assert stat.S_ISSOCK((channel / 'git-read.sock').lstat().st_mode)
    finally:
        bound.listener.close()
        bound.remove()
        os.close(bound.channel_fd)
    assert sorted(os.listdir(channel)) == ['git-read-relay.py']


def test_named_sockets_and_relays_live_beside_the_git_ones_in_one_channel(tmp_path):
    channel = tmp_path / ('c' * 100) / 'channel'
    channel.mkdir(parents=True)
    assert len(str(channel / 'retrieval.sock').encode()) > 108
    git_socket = bind_channel_socket(str(channel))
    other_socket = bind_channel_socket(str(channel), 'retrieval.sock')
    try:
        info = (channel / 'retrieval.sock').lstat()
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        assert other_socket.name == 'retrieval.sock'
        with pytest.raises(OSError):
            bind_channel_socket(str(channel), 'retrieval.sock')  # an existing name is never reused
        other_socket.remove()  # removes its own name only
        assert sorted(os.listdir(channel)) == ['git-read.sock']
    finally:
        for bound in (git_socket, other_socket):
            bound.listener.close()
            bound.remove()
            os.close(bound.channel_fd)
    write_relay(str(channel))
    other_source = relay_source('retrieval.sock')
    path = write_relay(str(channel), 'retrieval-relay.py', other_source)
    assert Path(path).read_text() == other_source
    assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
    assert (channel / 'git-read-relay.py').read_text() == TODAY_RELAY_SOURCE
    with pytest.raises(FileExistsError):
        write_relay(str(channel), 'retrieval-relay.py', other_source)
    assert relay_argv(str(channel), 'retrieval-relay.py') == [RELAY_INTERPRETER, '-I', '-S', '-B', path,
                                                              str(channel)]


def test_a_removed_named_socket_leaves_a_name_that_is_no_longer_its_own(tmp_path):
    channel = tmp_path / 'channel'
    channel.mkdir()
    bound = bind_channel_socket(str(channel), 'retrieval.sock')
    try:
        os.unlink(channel / 'retrieval.sock')
        (channel / 'retrieval.sock').write_text('an agent put this here')
        bound.remove()
        assert (channel / 'retrieval.sock').read_text() == 'an agent put this here'
    finally:
        bound.listener.close()
        os.close(bound.channel_fd)


def test_the_module_still_names_only_its_own_constants_in_the_transport():
    # G-2 adds parameters only: the module's Git-specific names are unchanged.
    assert (git_read_server.SERVER_NAME, git_read_server.PROTOCOL_VERSIONS) == ('wfc_git',
                                                                                ('2025-06-18', '2025-11-25'))
