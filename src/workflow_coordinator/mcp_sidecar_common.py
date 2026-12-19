"""The mechanics WFC's MCP sidecars share: the transport and MCP framing of a
sidecar that serves a fixed tool set over a Unix socket in the invocation's
provider channel, and the shape a provider adapter registers one by.

Slice GM-S1 of FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING (path G-b in its
narrowest form: ``docs/warm_storage/post-beta-planning/
generic-mcp-integration/generic-mcp-integration.adoc``, "The path through the
existing code"). Every definition here was moved unchanged out of
`git_read_server`, which described them as "plain functions free of Git: a
later extraction is a move, not a rewrite"; the Git read sidecar imports them
back under their own names, and the retrieval sidecar keeps importing them
from `git_read_server` as it did.

What stays outside this module: *nothing of any sidecar's semantics*. The
grants, tool sets, backends, limits, call-log contents, context lines and
failure policies of the Git read sidecar (MD-11) and of the retrieval sidecar
(CS-MD-11) stay in `git_read` / `git_read_server` and `retrieval` /
`retrieval_server`. This module is no registry, plugin type, declarative
sidecar definition or generic service layer (MD-15, CS-MD-7): nothing is
discovered or declared here, and a sidecar remains concrete code that calls
these functions.

The module holds no Git and nothing of WFC's wiring: it imports the standard
library only, so a sidecar process that imports it stays as small as it was.

The default channel-socket and relay names are the Git read sidecar's, which
was the first sidecar and carried these functions. They stay the defaults so
that every signature, every generated relay and every bound socket name are
byte for byte what they were; a further sidecar passes its own names, as the
retrieval sidecar does.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import socket
import stat
import threading
from typing import ClassVar, Mapping


# -- fixed names and protocol facts ------------------------------------------

SOCKET_NAME = 'git-read.sock'
"""The sidecar's socket in the provider channel, bound and connected by this
relative name so the 108-byte ``sun_path`` limit never applies."""
RELAY_NAME = 'git-read-relay.py'
RELAY_INTERPRETER = '/usr/bin/python3'
"""The system interpreter of the generated system view that runs the relay."""

PROTOCOL_VERSIONS = ('2025-06-18', '2025-11-25')
"""Exactly the versions the providers offered in probe OP-5 (Codex, Claude)."""
LATEST_PROTOCOL_VERSION = '2025-11-25'

MAX_CONNECTIONS = 8
"""Accepted connections per invocation; a later one is closed and counted."""
CLIENT_TEXT_CHARS = 200
"""Bound of each client-supplied text in an ``initialize`` line."""
FATAL_MESSAGE_CHARS = 1_000
"""Bound of the message in a ``fatal`` line."""
START_LINE_BYTES = 64 * 1024
"""Bound of the start line on standard input."""

# Lifeline end of file to process exit stays below 2 s: the ``exit`` line
# waits at most this long for the call-log lock, the serving loop at most
# EXIT_GRACE_SECONDS to return before the process exits regardless (a Git
# process in its view dies with the sidecar, bwrap --die-with-parent).
LOG_LOCK_WAIT_SECONDS = 0.5
EXIT_GRACE_SECONDS = 1.0

READY_LINE = b'ready\n'
LOG_UNAVAILABLE = 'log_unavailable'
"""Reason code of a call refused because the call log cannot be written."""

# JSON-RPC error codes. NOT_INITIALIZED is in the range JSON-RPC leaves to
# implementations.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
NOT_INITIALIZED = -32002


# == Transport and MCP framing (no Git) ======================================

def bounded_text(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` UTF-16 code units (never fewer than
    code points, so the bound holds however a client counts), marked when
    cut."""
    def size(value: str) -> int:
        return len(value.encode('utf-16-le', 'surrogatepass')) // 2

    if size(text) <= limit:
        return text
    suffix = ' [truncated]'
    keep = max(0, limit - len(suffix))
    while size(text[:keep]) > keep:
        keep -= 1
    return text[:keep] + suffix


def valid_text(text: str) -> str:
    """``text`` with every lone surrogate replaced, so it encodes as UTF-8
    and any client can parse it; the length is unchanged."""
    return text.encode('utf-8', 'replace').decode('utf-8')


def encode_line(value: object) -> bytes:
    """One JSON value as one UTF-8 line. A lone surrogate in a client-supplied
    string (an echoed request ID) falls back to ASCII escapes instead of
    failing."""
    try:
        return (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    except UnicodeEncodeError:
        return (json.dumps(value, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')


class CallLog:
    """The append-only writer of the Coordinator-created call log.

    Each record is one line written with one ``write``; nothing is buffered,
    so a line is in the file before the caller continues. A failed or short
    write makes the log unavailable for good: the caller then refuses every
    call, and nothing more is written (a short write can leave an incomplete
    last line without a newline). After `close` nothing is written either."""

    def __init__(self, fd: int, identity: Mapping[str, str]) -> None:
        self._fd = fd
        self._identity = dict(identity)
        self.lock = threading.Lock()
        self.available = True
        self.closed = False

    @staticmethod
    def open(path: str) -> int:
        """The descriptor of the existing regular file ``path``, opened once
        for appending, never created and never through a symlink."""
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise OSError(f'the call log {path} is not a regular file')
        return fd

    def write(self, kind: str, **values: object) -> bool:
        with self.lock:
            return self.write_locked(kind, **values)

    def write_locked(self, kind: str, **values: object) -> bool:
        """`write` for a caller that holds `lock`."""
        if self.closed or not self.available:
            return False
        line = encode_line({'kind': kind, **self._identity, **values})
        try:
            written = os.write(self._fd, line)
        except OSError:
            written = -1
        if written != len(line):
            self.available = False
            return False
        return True


@dataclass
class ChannelSocket:
    """The listening socket in the provider channel and what removing its
    name safely needs: the channel's directory descriptor, the socket file's
    identity and its name in the channel."""

    listener: socket.socket
    channel_fd: int
    identity: tuple[int, int]
    name: str = SOCKET_NAME

    def remove(self) -> None:
        """Unlink the socket name if it is still this socket's; anything an
        agent put in its place in a writable channel stays."""
        try:
            info = os.stat(self.name, dir_fd=self.channel_fd, follow_symlinks=False)
            if (info.st_dev, info.st_ino) == self.identity:
                os.unlink(self.name, dir_fd=self.channel_fd)
        except OSError:
            pass


def bind_channel_socket(channel: str, name: str = SOCKET_NAME) -> ChannelSocket:
    """Bind and listen on ``name`` (default `SOCKET_NAME`) in ``channel``,
    mode ``0600``, by the relative name from inside the channel, whatever
    the channel path's length. The working directory is restored afterwards.
    An existing name refuses (the channel is per invocation and never
    reused)."""
    channel_fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        previous = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        mask = os.umask(0o177)
        try:
            os.fchdir(channel_fd)
            listener.bind(name)
        finally:
            os.umask(mask)
            os.fchdir(previous)
            os.close(previous)
        info = os.stat(name, dir_fd=channel_fd, follow_symlinks=False)
        if not stat.S_ISSOCK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise OSError(f'the socket {name} in the channel is not a mode 0600 socket')
        listener.listen(MAX_CONNECTIONS)
        listener.setblocking(False)
    except BaseException:
        listener.close()
        os.close(channel_fd)
        raise
    return ChannelSocket(listener, channel_fd, (info.st_dev, info.st_ino), name)


class FrameTooLong(Exception):
    """A request line exceeds the request-line limit."""


def take_line(buffer: bytearray, limit: int) -> bytes | None:
    """Remove and return the first complete line of ``buffer`` without its
    newline, or None while it is incomplete. A line of more than ``limit``
    bytes raises `FrameTooLong` as soon as that is certain."""
    end = buffer.find(b'\n')
    if end < 0:
        if len(buffer) > limit:
            raise FrameTooLong
        return None
    if end > limit:
        raise FrameTooLong
    line = bytes(buffer[:end])
    del buffer[:end + 1]
    return line


@dataclass(frozen=True)
class Incoming:
    """One decoded JSON-RPC line: a ``request`` (with ``id``), a
    ``notification``, an ``ignored`` line (blank, or a client's response --
    the server sends no requests) or an ``invalid`` one with its error."""

    kind: str
    id: object = None
    method: str = ''
    params: object = None
    error: tuple[int, str] | None = None


def decode_message(line: bytes) -> Incoming:
    """Decode one line strictly: UTF-8, one JSON object, ``jsonrpc`` "2.0",
    a string method, an ID that is a string or an integer. No batches."""
    if not line.strip():
        return Incoming('ignored')
    try:
        message = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Incoming('invalid', error=(PARSE_ERROR, 'parse error: a line must be one JSON value in UTF-8'))
    if isinstance(message, list):
        return Incoming('invalid', error=(INVALID_REQUEST, 'batches are not supported'))
    if not isinstance(message, dict):
        return Incoming('invalid', error=(INVALID_REQUEST, 'a message must be a JSON object'))
    has_id = 'id' in message
    identifier = message.get('id')
    valid_id = has_id and isinstance(identifier, (str, int)) and not isinstance(identifier, bool)
    reply_id = identifier if valid_id else None
    if message.get('jsonrpc') != '2.0':
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'jsonrpc must be "2.0"'))
    if 'method' not in message:
        if has_id and ('result' in message or 'error' in message):
            return Incoming('ignored')
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'a request needs a method'))
    method = message['method']
    if not isinstance(method, str):
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'method must be a string'))
    if not has_id:
        return Incoming('notification', method=method, params=message.get('params'))
    if not valid_id:
        return Incoming('invalid', error=(INVALID_REQUEST, 'id must be a string or an integer'))
    return Incoming('request', id=identifier, method=method, params=message.get('params'))


def response(identifier: object, result: object) -> bytes:
    return encode_line({'jsonrpc': '2.0', 'id': identifier, 'result': result})


def error_response(identifier: object, code: int, message: str) -> bytes:
    return encode_line({'jsonrpc': '2.0', 'id': identifier, 'error': {'code': code, 'message': message}})


class StartLineError(Exception):
    """The start line is missing, too long or malformed."""


def read_start_line(fd: int) -> bytes:
    """The first line of ``fd`` (at most `START_LINE_BYTES`), read without a
    buffer; anything after it is left to the lifeline reader."""
    data = bytearray()
    while True:
        end = data.find(b'\n')
        if end >= 0:
            return bytes(data[:end])
        if len(data) > START_LINE_BYTES:
            raise StartLineError('the start line is too long')
        chunk = os.read(fd, 4096)
        if not chunk:
            raise StartLineError('standard input ended before the start line')
        data += chunk


# The relay runs inside the agent's view under the system interpreter
# (`relay_argv`): Python 3.6 or later, standard library only, isolated mode
# (no script directory, environment or site packages on its path). It copies
# bytes and holds no authority; an agent that kills it only loses its own
# access. `relay_source` substitutes the socket name it connects to.
_RELAY_TEMPLATE = '''\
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
        connection.connect(@SOCKET_NAME@)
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


def relay_source(socket_name: str) -> str:
    """The relay's source, connecting to ``socket_name`` in the channel."""
    return _RELAY_TEMPLATE.replace('@SOCKET_NAME@', repr(socket_name))


RELAY_SOURCE = relay_source(SOCKET_NAME)


def write_relay(channel: str, name: str = RELAY_NAME, source: str = RELAY_SOURCE) -> str:
    """Write ``source`` (default `RELAY_SOURCE`) into ``channel`` as ``name``
    (default `RELAY_NAME`; mode ``0600``, a new file, never through a
    symlink) and return its path."""
    channel_fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                     dir_fd=channel_fd)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(source.encode('utf-8'))
    finally:
        os.close(channel_fd)
    return os.path.join(channel, name)


def relay_argv(channel: str, name: str = RELAY_NAME) -> list[str]:
    """The command a provider runs inside the view as its stdio MCP server:
    the relay ``name`` (default `RELAY_NAME`) in ``channel``."""
    return [RELAY_INTERPRETER, '-I', '-S', '-B', os.path.join(channel, name), channel]


# -- the provider registration ------------------------------------------------

@dataclass(frozen=True)
class SidecarEndpoint:
    """What a provider adapter needs to register one sidecar of this
    invocation: the server name, the relay command and the tools the provider
    allows, with the provider's own per-call and startup timeouts.

    The concrete endpoints -- `git_read_server.GitReadEndpoint` (S3, GR-13,
    GR-19) and `retrieval_server.RetrievalEndpoint` (CX4b) -- are this shape
    with their own names, tools, relay and timeouts; each is still set by the
    dispatch frame for a phase where its capability is active only, and an
    adapter without any endpoint launches exactly as before. The adapters
    iterate the endpoints they hold, so the registration is written once for
    all of them; nothing is discovered, registered or declared here."""

    channel: str
    server: str
    tools: tuple[str, ...]
    timeout_seconds: int
    startup_timeout_seconds: int

    relay_name: ClassVar[str] = RELAY_NAME
    """The sidecar's relay in the channel; a class fact, not a field."""

    @property
    def command(self) -> str:
        return RELAY_INTERPRETER

    @property
    def args(self) -> tuple[str, ...]:
        return tuple(relay_argv(self.channel, self.relay_name)[1:])

    def tool_names(self) -> tuple[str, ...]:
        """The provider-side tool names (``mcp__<server>__<tool>``), the
        allow-list of Claude; a second gate, never the enforcement (T14)."""
        return tuple(f'mcp__{self.server}__{tool}' for tool in self.tools)
