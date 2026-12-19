"""The deterministic tools of the reference MCP server.

One module for the whole surface: what each tool answers, which credential
may call it, and what its schema says. The tools know nothing of HTTP; they
receive the call and the server's state and return a result or raise a
`ToolError` (SC-24). The transport, the sessions and the selectable modes
are ``reference_server``'s, which imports this module -- the dependency runs
one way only, and the state the handlers touch is reached through the call.

The tools are the ones slice GM-S2 lists
(``implementation-slices.adoc#gm-s2``); the module docstring of
``reference_server`` says what the instrument as a whole is and is not.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from reference_contract import (
    ASTRAL_FILLER,
    COMMON_REASON_CODES,
    CONTRACT,
    EXECUTION_LIMIT_SECONDS,
    FILLER,
    MAX_ANSWER_CHARACTERS,
    MAX_DESCRIPTION_CHARACTERS,
    MAX_REFERENCE_CHARACTERS,
    MAX_REFERENCE_STRINGS,
    MAX_SCHEMA_BYTES,
    MAX_TOOL_NAME_CHARACTERS,
    MAX_TOOLS,
    PROTOCOL_VERSIONS,
    REASON_CODE_PATTERN,
    REFERENCES_MEMBER,
    SERVER_NAME,
    TOOL_NAME_PATTERN,
    utf16_units,
)

if TYPE_CHECKING:  # pragma: no cover - annotations only, no runtime import
    from reference_server import _Call


# --------------------------------------------------------------------------
# What a tool is
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Tool:
    """One tool of the surface: what ``tools/list`` shows and who may call it.

    `scope` is the permission a credential needs for it. A tool with a scope
    the presented credential lacks is not listed for that credential (SC-9)
    and a call of it is answered with the HTTP status for insufficient
    authorization (SC-17).
    """

    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: Callable[['_Call'], Mapping[str, Any]]
    output_schema: Mapping[str, Any] | None = None
    scope: str | None = None

    def listing(self) -> dict:
        entry = {
            'name': self.name,
            'description': self.description,
            'inputSchema': dict(self.input_schema),
        }
        if self.output_schema is not None:
            entry['outputSchema'] = dict(self.output_schema)
        return entry


class ToolError(Exception):
    """A tool result marked as an error, with its reason code (SC-24)."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(f'{reason_code}: {message}')
        self.reason_code = reason_code
        self.message = message


# --------------------------------------------------------------------------
# Schema and result helpers
# --------------------------------------------------------------------------


def _object_schema(properties: Mapping[str, Any], required: Sequence[str] = ()) -> dict:
    schema: dict[str, Any] = {
        'type': 'object',
        'properties': dict(properties),
        'additionalProperties': False,
    }
    if required:
        schema['required'] = list(required)
    return schema


def _string(description: str) -> dict:
    return {'type': 'string', 'description': description}


def _integer(description: str, minimum: int = 0) -> dict:
    return {'type': 'integer', 'minimum': minimum, 'description': description}


def _boolean(description: str) -> dict:
    return {'type': 'boolean', 'description': description}


def _text_result(text: str, *, structured: Mapping[str, Any] | None = None) -> dict:
    result: dict[str, Any] = {'content': [{'type': 'text', 'text': text}], 'isError': False}
    if structured is not None:
        result['structuredContent'] = dict(structured)
    return result


_MISSING = object()


def _require(arguments: Mapping[str, Any], name: str, kind: type, default: Any = _MISSING) -> Any:
    """One argument, of one type, or an ``invalid_arguments`` tool error."""
    if arguments.get(name) is None:
        if default is _MISSING:
            raise ToolError('invalid_arguments', f'{name} is required')
        return default
    value = arguments[name]
    if kind is int and isinstance(value, bool):
        raise ToolError('invalid_arguments', f'{name} must be an integer')
    if not isinstance(value, kind):
        raise ToolError('invalid_arguments', f'{name} must be a {kind.__name__}')
    return value


# --------------------------------------------------------------------------
# The tools themselves. Each receives the call and answers, or raises a
# ToolError; none of them knows anything of HTTP.
# --------------------------------------------------------------------------


def _fixed_text(call: _Call) -> Mapping[str, Any]:
    with call.state.lock:
        planted = call.state.mode.planted_value
    return _text_result(f'reference server fixed text; planted value {planted}')


def _echo(call: _Call) -> Mapping[str, Any]:
    text = _require(call.arguments, 'text', str)
    if utf16_units(text) > MAX_ANSWER_CHARACTERS:
        raise ToolError('limit_exceeded', 'text above the answer bound; narrow the request')
    return _text_result(text)


def _sized_answer(call: _Call) -> Mapping[str, Any]:
    characters = _require(call.arguments, 'characters', int)
    page_characters = _require(call.arguments, 'page_characters', int, default=0)
    page = _require(call.arguments, 'page', int, default=0)
    astral = bool(call.arguments.get('astral', False))
    if characters < 0 or characters > 1_000_000:
        raise ToolError('invalid_arguments', 'characters must be between 0 and 1000000')
    if astral and characters % 2:
        raise ToolError('invalid_arguments', 'an astral answer needs an even number of code units')
    if page_characters < 0 or page_characters > MAX_ANSWER_CHARACTERS:
        raise ToolError(
            'invalid_arguments', f'page_characters must be at most {MAX_ANSWER_CHARACTERS}'
        )
    if page < 0:
        raise ToolError('invalid_arguments', 'page must not be negative')
    if astral:
        whole = ASTRAL_FILLER * (characters // 2)
    else:
        whole = (FILLER * (characters // len(FILLER) + 1))[:characters]
    if not page_characters:
        # The requested size exactly, even above SC-19: an oversized answer
        # is produced only because a request argument asked for it.
        return _text_result(whole, structured={'characters': utf16_units(whole), 'paged': False})
    step = page_characters // 2 if astral else page_characters
    code_points = len(whole)
    pages = max(1, (code_points + step - 1) // step) if code_points else 1
    if page >= pages:
        raise ToolError('not_found', f'page {page} does not exist; the answer has {pages}')
    part = whole[page * step:(page + 1) * step]
    return _text_result(
        part,
        structured={
            'characters': utf16_units(part),
            'paged': True,
            'page': page,
            'pages': pages,
            'next_page': page + 1 if page + 1 < pages else None,
            'total_characters': utf16_units(whole),
        },
    )


def _wait(call: _Call) -> Mapping[str, Any]:
    seconds = call.arguments.get('seconds', 0)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ToolError('invalid_arguments', 'seconds must be a number')
    if seconds < 0:
        raise ToolError('invalid_arguments', 'seconds must not be negative')
    if seconds > EXECUTION_LIMIT_SECONDS:
        raise ToolError(
            'limit_exceeded',
            f'this service executes for at most {EXECUTION_LIMIT_SECONDS} s',
        )
    if seconds:
        time.sleep(seconds)
    return _text_result(f'waited {seconds} s, within the limit of {EXECUTION_LIMIT_SECONDS} s')


def _fail(call: _Call) -> Mapping[str, Any]:
    reason_code = _require(call.arguments, 'reason_code', str)
    if not REASON_CODE_PATTERN.match(reason_code):
        raise ToolError('invalid_arguments', 'reason_code is not a reason code')
    message = call.arguments.get('message') or 'failure requested by the caller'
    if not isinstance(message, str):
        raise ToolError('invalid_arguments', 'message must be a string')
    raise ToolError(reason_code, message)


def _restricted_text(call: _Call) -> Mapping[str, Any]:
    return _text_result('reference server restricted text for a scoped credential')


def _change_surface(call: _Call) -> Mapping[str, Any]:
    variant = _require(call.arguments, 'variant', str)
    if variant not in SURFACES:
        raise ToolError('invalid_arguments', f'variant must be one of {sorted(SURFACES)}')
    call.state.configure(surface_variant=variant)
    return _text_result(
        f'surface variant {variant}; it takes effect in the next session, not in this one'
    )


def _drop_session(call: _Call) -> Mapping[str, Any]:
    after_calls = _require(call.arguments, 'after_calls', int, default=0)
    refuse = bool(call.arguments.get('refuse_connections', False))
    if after_calls < 0:
        raise ToolError('invalid_arguments', 'after_calls must not be negative')
    with call.state.lock:
        call.session.drop_at_call = call.session.calls + after_calls
    call.state.configure(refuse_connections=refuse)
    return _text_result(
        f'the session is dropped after {after_calls} further call(s); '
        f'connections refused afterwards: {str(refuse).lower()}'
    )


def _always_fail(call: _Call) -> Mapping[str, Any]:
    if call.arguments.get('clear'):
        call.state.configure(always_fail_reason=None, always_fail_status=None)
        return _text_result('the server answers calls normally again')
    status = call.arguments.get('http_status')
    if status is not None:
        if isinstance(status, bool) or not isinstance(status, int) or not 500 <= status <= 599:
            raise ToolError('invalid_arguments', 'http_status must be a server-error status')
        call.state.configure(always_fail_status=status, always_fail_reason=None)
        return _text_result(f'every later call is answered with HTTP {status}')
    reason_code = _require(call.arguments, 'reason_code', str)
    if not REASON_CODE_PATTERN.match(reason_code):
        raise ToolError('invalid_arguments', 'reason_code is not a reason code')
    call.state.configure(always_fail_reason=reason_code, always_fail_status=None)
    return _text_result(f'every later call fails with {reason_code} while the server stays up')


def _correlation_probe(call: _Call) -> Mapping[str, Any]:
    """Report the correlation identifier this very call carried (SC-31).

    GM-S0 part B could observe only that a kit-built server *accepts* a
    request carrying ``params._meta``; whether a service *sees* the member
    was left to this slice. This tool answers it: the value it returns is
    the value the server read out of the request.
    """
    return _text_result(
        'correlation identifier received: ' + (call.correlation_identifier or 'none'),
        structured={
            'correlation_id': call.correlation_identifier,
            'correlation_valid': call.correlation_valid,
            'request_id': call.request_identifier,
        },
    )


def _references(call: _Call) -> Mapping[str, Any]:
    count = _require(call.arguments, 'count', int, default=3)
    length = _require(call.arguments, 'length', int, default=24)
    if count < 0 or count > MAX_REFERENCE_STRINGS:
        raise ToolError('invalid_arguments', f'count must be at most {MAX_REFERENCE_STRINGS}')
    if length < 1 or length > MAX_REFERENCE_CHARACTERS:
        raise ToolError('invalid_arguments', f'length must be at most {MAX_REFERENCE_CHARACTERS}')
    strings = [f'ref-{index:04d}-'.ljust(length, 'x')[:length] for index in range(count)]
    return _text_result(
        f'an answer with {count} reference string(s)',
        structured={REFERENCES_MEMBER: strings},
    )


def _non_text_content(call: _Call) -> Mapping[str, Any]:
    """A result of image content only: incompatible on that call (SC-4)."""
    return {
        'content': [
            {
                'type': 'image',
                'mimeType': 'image/png',
                'data': base64.b64encode(b'reference-server-not-an-image').decode('ascii'),
            }
        ],
        'isError': False,
    }


def _versions(call: _Call) -> Mapping[str, Any]:
    snapshot = call.state.snapshot()
    return _text_result(
        'contract {contract}, server {server}, protocol {protocol}'.format(
            contract=snapshot['contract_version'],
            server=snapshot['server_version'],
            protocol=call.session.protocol_version,
        ),
        structured={
            'contract': f'{CONTRACT}/{snapshot["contract_version"]}',
            'server_name': SERVER_NAME,
            'server_version': snapshot['server_version'],
            'protocol_version': call.session.protocol_version,
            'protocol_versions': list(PROTOCOL_VERSIONS),
        },
    )


def _tools() -> tuple[Tool, ...]:
    return (
        Tool(
            name='fixed_text',
            description=(
                'Return a fixed text, including the value planted in this server instance. '
                'Takes no argument and always answers the same way.'
            ),
            input_schema=_object_schema({}),
            handler=_fixed_text,
        ),
        Tool(
            name='echo',
            description='Return the text given as the argument, unchanged.',
            input_schema=_object_schema({'text': _string('the text to return')}, ['text']),
            handler=_echo,
        ),
        Tool(
            name='sized_answer',
            description=(
                'Return an answer of a requested size, counted in UTF-16 code units. Without '
                'page_characters the requested size is produced exactly, above the client bound '
                'too, because the caller asked for it; with page_characters the answer is paged '
                'and the structured result names the page, the page count and the next page. '
                'With astral the filler is a non-BMP character, so that the counting unit of the '
                'bound is visible.'
            ),
            input_schema=_object_schema(
                {
                    'characters': _integer('size of the whole answer in UTF-16 code units'),
                    'page_characters': _integer('page size; 0 or absent answers in one piece'),
                    'page': _integer('zero-based page to return'),
                    'astral': _boolean('fill with a non-BMP character'),
                },
                ['characters'],
            ),
            output_schema=_object_schema(
                {
                    'characters': _integer('size of this answer in UTF-16 code units'),
                    'paged': _boolean('whether the answer is one page of several'),
                    'page': _integer('this page'),
                    'pages': _integer('number of pages'),
                    'next_page': _integer('the next page, or null'),
                    'total_characters': _integer('size of the whole answer'),
                }
            ),
            handler=_sized_answer,
        ),
        Tool(
            name='wait',
            description=(
                f'Wait the requested number of seconds and answer. This service executes for at '
                f'most {EXECUTION_LIMIT_SECONDS} s, below the client per-call time; a longer '
                f'request is refused with limit_exceeded rather than delayed.'
            ),
            input_schema=_object_schema(
                {'seconds': {'type': 'number', 'minimum': 0, 'description': 'seconds to wait'}},
                ['seconds'],
            ),
            handler=_wait,
        ),
        Tool(
            name='fail',
            description=(
                'Fail this one call with the requested reason code, as a tool result marked as '
                'an error whose text begins with the code. The common codes are '
                + ', '.join(COMMON_REASON_CODES)
                + '; a code of this service own is accepted too.'
            ),
            input_schema=_object_schema(
                {
                    'reason_code': _string(
                        'the reason code to answer with, one of the common codes or this '
                        'service own'
                    ),
                    'message': _string('the explanation after the code'),
                },
                ['reason_code'],
            ),
            handler=_fail,
        ),
        Tool(
            name='restricted_text',
            description=(
                'Return a text that only a credential with the scoped permission may read. A '
                'credential without it does not see this tool listed and is refused by the '
                'transport, not by a tool result.'
            ),
            input_schema=_object_schema({}),
            handler=_restricted_text,
            scope='scoped',
        ),
        Tool(
            name='change_surface',
            description=(
                'Change which tool surface this server lists. The change takes effect in the '
                'next session, never inside the running one.'
            ),
            input_schema=_object_schema(
                {'variant': _string('default, narrowed, widened or oversized')}, ['variant']
            ),
            handler=_change_surface,
        ),
        Tool(
            name='drop_session',
            description=(
                'Drop this session after the requested number of further calls, and optionally '
                'refuse later connections as well, so that a loss during a Hop can be produced '
                'deterministically.'
            ),
            input_schema=_object_schema(
                {
                    'after_calls': _integer('calls still answered before the drop'),
                    'refuse_connections': _boolean('refuse connections after the drop'),
                }
            ),
            handler=_drop_session,
        ),
        Tool(
            name='always_fail',
            description=(
                'Answer every later call with the requested failure class while the server stays '
                'connected: a reason code as a tool error, or a server-error HTTP status. Clear '
                'it again with clear.'
            ),
            input_schema=_object_schema(
                {
                    'reason_code': _string('the reason code every later call fails with'),
                    'http_status': _integer('a server-error status instead', minimum=500),
                    'clear': _boolean('answer calls normally again'),
                }
            ),
            handler=_always_fail,
        ),
        Tool(
            name='correlation_probe',
            description=(
                'Report the correlation identifier this call carried in its request metadata, '
                'and the request identifier this server assigned to it.'
            ),
            input_schema=_object_schema({}),
            output_schema=_object_schema(
                {
                    'correlation_id': _string('the identifier received, or null'),
                    'correlation_valid': _boolean('whether it is within the contract bound'),
                    'request_id': _string('this server own request identifier'),
                }
            ),
            handler=_correlation_probe,
        ),
        Tool(
            name='references',
            description=(
                'Return an answer with the requested number of reference strings in the '
                'structured result, bounded as the contract bounds them.'
            ),
            input_schema=_object_schema(
                {
                    'count': _integer('number of reference strings'),
                    'length': _integer('length of each reference string', minimum=1),
                }
            ),
            output_schema=_object_schema(
                {REFERENCES_MEMBER: {'type': 'array', 'items': {'type': 'string'}}}
            ),
            handler=_references,
        ),
        Tool(
            name='non_text_content',
            description=(
                'Answer with image content only and no text, so that a client can be tested '
                'against a result in a form it does not carry.'
            ),
            input_schema=_object_schema({}),
            handler=_non_text_content,
        ),
        Tool(
            name='versions',
            description=(
                'Report the contract version, the server version and the negotiated protocol '
                'version, which are three independent things.'
            ),
            input_schema=_object_schema({}),
            output_schema=_object_schema(
                {
                    'contract': _string('the contract and its version'),
                    'server_name': _string('the server name'),
                    'server_version': _string('the server version'),
                    'protocol_version': _string('the negotiated protocol version'),
                    'protocol_versions': {'type': 'array', 'items': {'type': 'string'}},
                }
            ),
            handler=_versions,
        ),
    )


TOOLS: tuple[Tool, ...] = _tools()
TOOLS_BY_NAME: Mapping[str, Tool] = {tool.name: tool for tool in TOOLS}


def _filler_tools(count: int) -> tuple[Tool, ...]:
    """Extra tools whose only purpose is to make a surface too large."""

    def handler(call: _Call) -> Mapping[str, Any]:
        return _text_result(f'filler tool {call.tool}')

    return tuple(
        Tool(
            name=f'filler_tool_{index:02d}',
            description='A tool that exists only to enlarge the surface.',
            input_schema=_object_schema({}),
            handler=handler,
        )
        for index in range(count)
    )


#: The surfaces the server can show. ``default`` is the one the conformance
#: cases use and the only one within SC-23's bounds by construction;
#: ``oversized`` deliberately breaks them so a client's bound can be tested.
SURFACES: Mapping[str, tuple[Tool, ...]] = {
    'default': TOOLS,
    'narrowed': tuple(tool for tool in TOOLS if tool.name in {'fixed_text', 'echo'}),
    'widened': TOOLS + _filler_tools(2),
    'oversized': TOOLS + _filler_tools(40),
}


def surface(variant: str, scopes: Sequence[str]) -> tuple[Tool, ...]:
    """The tools a credential with `scopes` sees in surface `variant` (SC-9)."""
    return tuple(
        tool for tool in SURFACES[variant] if tool.scope is None or tool.scope in scopes
    )


def validate_surfaces() -> None:
    """The default surface is within its own bounds by construction (SC-23).

    Checked once at import, so the instrument cannot drift from the figures
    it proposes. ``oversized`` is exempt: breaking the bound is its purpose.
    """
    for variant, tools in SURFACES.items():
        for tool in tools:
            assert TOOL_NAME_PATTERN.match(tool.name), tool.name
            assert utf16_units(tool.name) <= MAX_TOOL_NAME_CHARACTERS, tool.name
            if variant == 'oversized':
                continue
            assert utf16_units(tool.description) <= MAX_DESCRIPTION_CHARACTERS, tool.name
            encoded = json.dumps(tool.input_schema, ensure_ascii=False).encode('utf-8')
            assert len(encoded) <= MAX_SCHEMA_BYTES, tool.name
        if variant != 'oversized':
            assert len(tools) <= MAX_TOOLS, variant


validate_surfaces()
