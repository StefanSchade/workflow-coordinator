"""The retrieval core: deterministic, read-only tools over committed content.

Slice CX3 of FTR-WFC-CONTEXT-SCULPTING. This module holds every behaviour of
the retrieval capability that answers a question: the `RetrievalGrant` value,
the start through the Git read core (G-0), the in-memory snapshot of the
served roots at the Hop base through the one confined Git runner (G-1), the
classification of its entries, the AsciiDoc/Markdown parsing subset, the six
tools with their answer shape and reason codes, and the central limits. It
has no MCP, socket, call-log writer, configuration or WFC wiring: the
retrieval sidecar and the dispatch frame are slice CX4.

Design: ``docs/warm_storage/post-beta-planning/cold-storage-retrieval/
architecture-and-design.adoc``, sections "The retrieval sidecar" (tools,
snapshot) and "Limits, in one place"; decisions CS-MD-6 (committed Git
objects at the Hop base, never the worktree), CS-MD-8 (six tools on direct
paths, no regular expression, no reference graph) and CS-MD-9 (in-memory
snapshot, central typed limits).

Trust model in brief:

* Content comes only from Git objects of the Hop base, read by
  `git_read.run_confined_git` inside its confined view; this module starts
  no process itself and never reads a file of the checkout.
* A path is served exactly when `RetrievalGrant.serves` says so; that
  depends only on the grant. A path outside every root or inside an excluded
  sub-path is refused ``not_served``, never answered and never confirmed to
  exist, and no answer names a hidden sub-path.
* Arguments are closed grammars validated before anything is looked up;
  queries are literal. Every answer carries provenance and is bounded
  (`LIMITS`); a refusal has a stable reason code and a bounded message.

The grant is a value: this module never reads Run state.
"""

from __future__ import annotations

import dataclasses
from dataclasses import asdict, dataclass
import json
import re
import time
import unicodedata
from typing import Callable, Iterator, Mapping, Sequence
from urllib.parse import urlsplit

from . import git_read


# -- limits -------------------------------------------------------------------

@dataclass(frozen=True)
class RetrievalLimits:
    """Every limit of the retrieval capability (CS-MD-9): fixed values,
    defined once here and read by the core, the sidecar and the integration.
    There is deliberately no configuration interface; a change is a code
    change with its tests."""

    answer_chars: int
    """Serialized answer, in UTF-16 code units (the Git read sidecar's
    provider cap)."""
    error_chars: int
    """Refusal message, same measure (the Git read sidecar's)."""
    calls_per_hop: int
    answered_bytes_per_hop: int
    """UTF-8 bytes of answers and refusal messages per Hop."""
    request_line_bytes: int
    """One MCP request line (enforced by the sidecar)."""
    query_chars: int
    """Upper bound of a `find` or `search` query and a `read` section, in
    characters (the lower bound is one)."""
    excerpt_chars: int
    """One line of a `search` hit or context line, in characters."""
    context_lines: int
    """Maximum context lines before and after a `search` hit."""
    list_page: int
    find_page: int
    search_page: int
    read_lines: int
    counted_total: int
    """Totals are exact up to this count and reported as capped above it."""
    snapshot_entries: int
    """Served entries of one snapshot."""
    snapshot_text_bytes: int
    """The summed sizes of the served entries whose blobs one snapshot reads:
    every regular file within the per-document limit and every symlink
    within it, as the tree listing states them before any content is read."""
    document_bytes: int
    """A regular file above this size is `oversize`."""
    snapshot_seconds: float
    """Wall clock of the whole snapshot build."""
    request_seconds: float
    """Compute per request."""
    snapshot_git_seconds: float
    """Wall clock of one confined Git process of the snapshot."""
    snapshot_git_output_bytes: int
    """Standard output of one confined Git process of the snapshot: the text
    content plus the framing of the tree listing and the object headers."""
    max_offset: int
    """Upper bound of every offset and start-line parameter."""


LIMITS = RetrievalLimits(
    answer_chars=git_read.LIMITS.answer_chars,
    error_chars=git_read.LIMITS.error_chars,
    calls_per_hop=1_000,
    answered_bytes_per_hop=16 * 1024 * 1024,
    request_line_bytes=64 * 1024,
    query_chars=200,
    excerpt_chars=300,
    context_lines=2,
    list_page=250,
    find_page=100,
    search_page=100,
    read_lines=500,
    counted_total=20_000,
    snapshot_entries=40_000,
    snapshot_text_bytes=128 * 1024 * 1024,
    document_bytes=2 * 1024 * 1024,
    snapshot_seconds=60.0,
    request_seconds=30.0,
    snapshot_git_seconds=60.0,
    snapshot_git_output_bytes=(128 + 8) * 1024 * 1024,
    max_offset=10_000_000,
)


# -- tools, classes and reason codes ------------------------------------------

TOOLS = ('context', 'list', 'find', 'search', 'outline', 'read')  # CS-MD-8: exactly these six

# Entry classes (fixed in code).
TEXT = 'text'
BINARY = 'binary'
OVERSIZE = 'oversize'
UNDECODABLE = 'undecodable'
SYMLINK = 'symlink'
SUBMODULE = 'submodule'
CLASSES = (TEXT, BINARY, OVERSIZE, UNDECODABLE, SYMLINK, SUBMODULE)

# Stable reason codes of a refused call.
INVALID_ARGUMENTS = 'invalid_arguments'
INVALID_PATH = 'invalid_path'
NOT_SERVED = 'not_served'
NOT_FOUND = 'not_found'
NOT_A_TEXT_DOCUMENT = 'not_a_text_document'
SECTION_NOT_FOUND = 'section_not_found'
AMBIGUOUS_SECTION = 'ambiguous_section'
OUTPUT_TRUNCATED = 'output_truncated'
BUDGET_EXHAUSTED = 'budget_exhausted'
LOG_UNAVAILABLE = 'log_unavailable'
"""Answered by the sidecar when its call log cannot be written (CX4)."""

# Stable reason codes of a refused start, beside those of `git_read.start`
# and of the confined runner, which are passed through by name.
INVALID_GRANT = git_read.INVALID_GRANT
SNAPSHOT_TOO_LARGE = 'snapshot_too_large'
SNAPSHOT_TIMEOUT = 'snapshot_timeout'

# Like Git's own heuristic: a NUL near the start makes a blob binary.
_BINARY_PROBE_BYTES = 8000
_REGULAR_MODES = ('100644', '100755')
_SYMLINK_MODE = '120000'
_SUBMODULE_MODE = '160000'
_DOCUMENT_SUFFIXES = ('.adoc', '.md')
# How many entries or matches a loop handles between two looks at the clock.
_TIME_CHECK_INTERVAL = 256


# -- refusals -----------------------------------------------------------------

def _bounded_message(message: str) -> str:
    limit = LIMITS.error_chars
    if git_read.text_size(message) <= limit:
        return message
    suffix = ' [message truncated]'
    keep = limit - len(suffix)
    while git_read.text_size(message[:keep]) > keep:
        keep -= 1
    return message[:keep] + suffix


class RetrievalStartRefused(Exception):
    """The retriever cannot start; `code` is stable, `message` bounded."""

    def __init__(self, code: str, message: str) -> None:
        message = _bounded_message(message)
        super().__init__(f'{code}: {message}')
        self.code = code
        self.message = message


class _Refused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message


# -- the grant ----------------------------------------------------------------

def _key(path: str) -> bytes:
    return path.encode('utf-8', 'surrogateescape')


def _at_or_below(path: str, base: str) -> bool:
    return path == base or path.startswith(base + '/')


def _below(path: str, base: str) -> bool:
    return path.startswith(base + '/')


@dataclass(frozen=True)
class ServedRoot:
    """One root the retriever serves, with the sub-paths inside it that it
    does not serve: ``excluded_in_view`` are in the phase's filesystem view
    (READABLE or EDITABLE) and are named by `context`; ``excluded_hidden``
    are HIDDEN and are never named."""

    path: str
    excluded_in_view: tuple[str, ...] = ()
    excluded_hidden: tuple[str, ...] = ()

    @property
    def exclusions(self) -> tuple[str, ...]:
        return self.excluded_in_view + self.excluded_hidden


@dataclass(frozen=True)
class RetrievalGrant:
    """What one invocation may retrieve, computed by the Coordinator from its
    own state (CX4) and handed over as values. The identity, Git directories,
    Hop base, Run baseline and call log are those a `git_read.GitReadGrant`
    carries (G-0); ``roots`` are the served roots, normalized to path-byte
    order. The tools and the limits are fixed (`TOOLS`, `LIMITS`)."""

    repository: str
    run_id: str
    hop_id: str
    invocation_id: str
    phase: str
    git_dir: str
    common_dir: str
    hop_base: str
    run_baseline: str
    call_log: str
    roots: tuple[ServedRoot, ...]

    def __post_init__(self) -> None:
        try:
            self.git_read_grant()
        except git_read.GitReadStartRefused as refused:
            raise RetrievalStartRefused(refused.code, refused.message) from None
        object.__setattr__(self, 'roots', _validated_roots(self.roots))

    def git_read_grant(self) -> git_read.GitReadGrant:
        """The Git read grant whose start checks the retriever runs (G-0)."""
        return git_read.GitReadGrant(
            repository=self.repository, run_id=self.run_id, hop_id=self.hop_id,
            invocation_id=self.invocation_id, phase=self.phase, git_dir=self.git_dir,
            common_dir=self.common_dir, hop_base=self.hop_base, run_baseline=self.run_baseline,
            call_log=self.call_log)

    def root_serving(self, path: str) -> ServedRoot | None:
        """The root that serves ``path``, or None: the path lies at or below
        the root and at or below none of its exclusions. At most one root
        serves a path (`_validated_roots`)."""
        for root in self.roots:
            if _at_or_below(path, root.path) and not any(_at_or_below(path, item) for item in root.exclusions):
                return root
        return None

    def serves(self, path: str) -> bool:
        return self.root_serving(path) is not None


def _grant_error(message: str) -> RetrievalStartRefused:
    return RetrievalStartRefused(INVALID_GRANT, message)


def _validated_roots(roots: object) -> tuple[ServedRoot, ...]:
    if not isinstance(roots, (tuple, list)) or not roots:
        raise _grant_error('grant field roots is not a nonempty list of served roots')
    normalized = []
    for root in roots:
        if not isinstance(root, ServedRoot):
            raise _grant_error('grant field roots holds a value that is not a ServedRoot')
        if git_read.path_error(root.path):
            raise _grant_error(f'served root {root.path!r}: {git_read.path_error(root.path)}')
        lists = []
        for items in (root.excluded_in_view, root.excluded_hidden):
            if not isinstance(items, (tuple, list)):
                raise _grant_error(f'the exclusions of {root.path} are not a list of paths')
            for item in items:
                if git_read.path_error(item):
                    raise _grant_error(f'an exclusion of {root.path}: {git_read.path_error(item)}')
                if not _below(item, root.path):
                    raise _grant_error(f'the exclusion {item} does not lie inside its root {root.path}')
            lists.append(tuple(sorted(items, key=_key)))
        every = lists[0] + lists[1]
        if len(set(every)) != len(every):
            raise _grant_error(f'the root {root.path} names an exclusion twice')
        normalized.append(ServedRoot(root.path, lists[0], lists[1]))
    normalized.sort(key=lambda item: _key(item.path))
    for index, root in enumerate(normalized):
        for other in normalized[:index] + normalized[index + 1:]:
            if root.path == other.path:
                raise _grant_error(f'the served root {root.path} is named twice')
            # A root inside another root must lie inside one of that root's
            # exclusions, so that exactly one root serves each path.
            if _below(root.path, other.path) and not any(_below(root.path, item) for item in other.exclusions):
                raise _grant_error(f'the served root {root.path} lies inside the served part of {other.path}')
    return tuple(normalized)


# -- the parsing subset -------------------------------------------------------

# A fixed subset of the K1 catalog rules (`scripts/wfc_doc_catalog.py`),
# re-implemented: headings, the title as the first level-1 heading, and
# local links as written. No include is expanded and no attribute resolved.
# The parse runs inside the snapshot build, whose time is bounded, so
# headings and links are scanned in time linear in the text, never with a
# backtracking pattern over a line or the document.
_ATTRIBUTE_ENTRY = re.compile(r'^:([\w-]+):\s*(.*)$')
_CONDITIONAL = re.compile(r'^(?:ifn?def|endif)::')
# An AsciiDoc block anchor, ``[[id]]`` or ``[[id,reference text]]``; it names
# the heading that directly follows it.
_ANCHOR = re.compile(r'^\[\[([^\[\],\s]+)(?:,[^\]]*)?\]\]$')
# Where a link may start: a ``link:`` or ``xref:`` macro, or a Markdown ``[``.
_LINK_START = re.compile(r'(?:link|xref):|\[')
# The single-character classes the link scan looks for.
_SPACE_OR_BRACKET = re.compile(r'[\s\[]')
_CLOSING_BRACKET = re.compile(r'\]')
_BRACKET_OR_NEWLINE = re.compile(r'[\]\n]')
_SPACE_OR_PARENTHESIS = re.compile(r'[\s)]')
_NOT_SPACE = re.compile(r'\S')
_QUOTE_OR_NEWLINE = re.compile(r'["\n]')
_MACRO_PREFIX = len('link:')


@dataclass(frozen=True)
class Heading:
    level: int
    text: str
    anchor: str | None
    line: int

    def to_data(self) -> dict:
        return {'level': self.level, 'text': self.text, 'anchor': self.anchor, 'line': self.line}


@dataclass(frozen=True)
class Link:
    target: str
    line: int

    def to_data(self) -> dict:
        return {'target': self.target, 'line': self.line}


@dataclass(frozen=True)
class Outline:
    title: str | None
    headings: tuple[Heading, ...]
    links: tuple[Link, ...]


def _local_link(target: str) -> bool:
    try:
        parsed = urlsplit(target)
    except ValueError:
        return False
    return not (parsed.scheme or parsed.netloc or target.startswith('//')) and bool(parsed.path)


def parse_outline(text: str) -> Outline:
    """The title, headings and local links of one AsciiDoc or Markdown text.

    A line is read stripped. Attribute entries, conditionals, comments
    (``//``), anchors and ``anchor:`` lines are not headings; a heading is
    one to six ``=`` or ``#`` and a space, its level the marker's length;
    the title is the first level-1 heading. An anchor line names the
    heading on the next line. Links are ``link:``/``xref:`` macros and
    Markdown links whose target has no scheme or host and a path, as
    written, with the line they start on. Delimited blocks are not
    recognised, as in the K1 rules."""
    title = None
    headings: list[Heading] = []
    anchor: str | None = None
    for number, line in enumerate(_lines(text), start=1):
        stripped = line.strip()
        match = _ANCHOR.match(stripped)
        if match:
            anchor = match.group(1)
            continue
        if (not stripped or _ATTRIBUTE_ENTRY.match(stripped) or _CONDITIONAL.match(stripped)
                or stripped.startswith(('[[', 'anchor:', '//'))):
            anchor = None
            continue
        heading = _heading(stripped)
        if heading:
            level, value = heading
            if level == 1 and title is None:
                title = value
            headings.append(Heading(level, value, anchor, number))
        anchor = None
    links = []
    line, scanned = 1, 0
    for start, target in _links(text):
        line += text.count('\n', scanned, start)
        scanned = start
        if _local_link(target):
            links.append(Link(target, line))
    return Outline(title, tuple(headings), tuple(links))


def _heading(stripped: str) -> tuple[int, str] | None:
    """The level and text of a heading line, read stripped: a marker of one
    to six ``=`` or ``#``, whitespace, and the text without its trailing
    ``#`` and the whitespace before them (a text of ``#`` only is ``#``).
    Otherwise None."""
    marker = stripped[:1]
    if marker not in ('=', '#'):
        return None
    rest = stripped.lstrip(marker)
    level = len(stripped) - len(rest)
    if level > 6 or not rest[:1].isspace():
        return None
    return level, rest.lstrip().rstrip('#').rstrip() or '#'


class _NextIn:
    """The first position at or after ``position`` whose character matches a
    one-character pattern, or the text's length. The last answer is reused
    while it still holds, so queries at positions that never decrease scan
    each part of the text once."""

    def __init__(self, text: str, pattern: re.Pattern[str]) -> None:
        self.text = text
        self.pattern = pattern
        self.asked = 0
        self.found = -1

    def __call__(self, position: int) -> int:
        if not self.asked <= position <= self.found:
            match = self.pattern.search(self.text, position)
            self.asked = position
            self.found = match.start() if match else len(self.text)
        return self.found


def _links(text: str) -> Iterator[tuple[int, str]]:
    """The start and target of each link, left to right, without overlap: a
    macro ``link:`` or ``xref:``, a target of characters other than
    whitespace and ``[``, then ``[`` and text up to the next ``]``; or a
    Markdown ``[`` not after ``!``, text without ``]`` or a newline, ``](``,
    a target of characters other than whitespace and ``)``, an optional
    whitespace and ``"title"`` without a newline, and ``)``.

    Every position the scan asks about grows with the start, and a Markdown
    label whose remainder failed is not read again, so the scan is linear in
    the text."""
    size = len(text)
    macro_target_end = _NextIn(text, _SPACE_OR_BRACKET)
    macro_end = _NextIn(text, _CLOSING_BRACKET)
    label_end = _NextIn(text, _BRACKET_OR_NEWLINE)
    target_end = _NextIn(text, _SPACE_OR_PARENTHESIS)
    title_start = _NextIn(text, _NOT_SPACE)
    title_end = _NextIn(text, _QUOTE_OR_NEWLINE)
    failed_label = -1
    position = 0
    while (candidate := _LINK_START.search(text, position)) is not None:
        start = candidate.start()
        found: tuple[str, int] | None = None
        if text[start] != '[':
            begin = start + _MACRO_PREFIX
            stop = macro_target_end(begin)
            if begin < stop < size and text[stop] == '[':
                close = macro_end(stop + 1)
                if close < size:
                    found = text[begin:stop], close + 1
        elif not (start and text[start - 1] == '!'):
            close = label_end(start + 1)
            if close != failed_label:
                found = _markdown_rest(text, close, target_end, title_start, title_end)
                if found is None:
                    failed_label = close
        if found is None:
            position = start + 1
        else:
            yield start, found[0]
            position = found[1]


def _markdown_rest(text: str, close: int, target_end: _NextIn, title_start: _NextIn,
                   title_end: _NextIn) -> tuple[str, int] | None:
    """The target and end of a Markdown link whose label ends at ``close``,
    or None."""
    size = len(text)
    if not (close + 1 < size and text[close] == ']' and text[close + 1] == '('):
        return None
    begin = close + 2
    stop = target_end(begin)
    if not begin < stop < size:
        return None
    if text[stop] == ')':
        return text[begin:stop], stop + 1
    quote = title_start(stop)
    if not (quote < size and text[quote] == '"'):
        return None
    end = title_end(quote + 1)
    if end + 1 < size and text[end] == '"' and text[end + 1] == ')':
        return text[begin:stop], end + 2
    return None


def _lines(text: str) -> list[str]:
    """The lines of a text, split at ``\\n`` only; a final newline ends the
    last line and starts none."""
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()
    return lines


# -- the snapshot -------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    """One served entry of the snapshot: a blob or a gitlink at the Hop base.
    ``text`` is held for `text` entries only, ``link_target`` for symlinks
    read within the per-document limit, ``outline`` for AsciiDoc and Markdown
    `text` entries."""

    path: str
    mode: str
    object_id: str
    size: int | None
    kind: str
    root: str
    text: str | None = None
    link_target: str | None = None
    outline: Outline | None = None

    @property
    def title(self) -> str | None:
        return self.outline.title if self.outline else None

    def to_data(self) -> dict:
        data: dict = {'path': self.path}
        data['commit' if self.kind == SUBMODULE else 'blob'] = self.object_id
        data.update({'size': self.size, 'class': self.kind, 'title': self.title})
        if self.kind == SYMLINK:
            data['link_target'] = self.link_target
        return data


@dataclass(frozen=True)
class RootFacts:
    path: str
    object_id: str
    object_type: str
    excluded_in_view: tuple[str, ...]


@dataclass(frozen=True)
class Snapshot:
    """The served content of the Hop base, in memory for one invocation.
    ``entries`` are sorted by path bytes. ``read_bytes`` is what the
    snapshot read of blob content, ``peak_output_bytes`` the largest output
    of one Git process, ``build_seconds`` the build's wall clock."""

    roots: tuple[RootFacts, ...]
    entries: tuple[Entry, ...]
    read_bytes: int
    peak_output_bytes: int
    build_seconds: float


_ROOT_FORMAT = '%(objectmode) %(objecttype) %(objectname)%x09%(path)'
_TREE_FORMAT = '%(objectmode) %(objecttype) %(objectname) %(objectsize)%x09%(path)'


def _records(output: bytes) -> list[tuple[list[str], bytes]]:
    records = []
    for record in output.split(b'\0')[:-1]:
        head, tab, path = record.partition(b'\t')
        if tab:
            records.append((head.decode('ascii', 'replace').split(' '), path))
    return records


class _SnapshotBuild:
    def __init__(self, view: git_read.GitView, grant: RetrievalGrant, clock: Callable[[], float]) -> None:
        self.view = view
        self.grant = grant
        self.clock = clock
        self.began = clock()
        self.deadline = self.began + LIMITS.snapshot_seconds
        self.peak = 0

    def timeout(self) -> RetrievalStartRefused:
        return RetrievalStartRefused(SNAPSHOT_TIMEOUT,
                                     f'the snapshot was not built within {LIMITS.snapshot_seconds:g} s')

    def check_time(self) -> None:
        if self.clock() > self.deadline:
            raise self.timeout()

    def git(self, *args: str, input_bytes: bytes | None = None) -> bytes:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise self.timeout()
        try:
            result = git_read.run_confined_git(
                self.view, args, input_bytes=input_bytes, raw_output_bytes=LIMITS.snapshot_git_output_bytes,
                wall_clock_seconds=min(LIMITS.snapshot_git_seconds, remaining))
        except git_read._Refused as refused:  # the confined runner's refusal (G-1)
            code = SNAPSHOT_TIMEOUT if refused.code == git_read.TIMEOUT else refused.code
            raise RetrievalStartRefused(code, refused.message) from None
        self.peak = max(self.peak, len(result.stdout))
        if result.stdout_truncated:
            raise RetrievalStartRefused(SNAPSHOT_TOO_LARGE, f'git {args[0]} produced more than '
                                                            f'{LIMITS.snapshot_git_output_bytes} bytes')
        if result.returncode != 0:
            raise RetrievalStartRefused(git_read.GIT_FAILED, f'git {args[0]} failed (exit {result.returncode}): '
                                        + (result.stderr.decode('utf-8', 'replace').strip() or '(no diagnostic)'))
        return result.stdout

    def build(self) -> Snapshot:
        grant = self.grant
        root_paths = [root.path for root in grant.roots]
        roots = self.root_facts(root_paths)
        listed = self.git('ls-tree', '-r', '-z', '--full-tree', f'--format={_TREE_FORMAT}', '--end-of-options',
                          grant.hop_base, '--', *root_paths)
        served: list[tuple[bytes, Entry]] = []
        for fields, raw_path in _records(listed):
            if len(fields) != 4:
                continue
            mode, kind, object_id, size = fields
            path = raw_path.decode('utf-8', 'replace')
            root = grant.root_serving(path)
            if root is None:
                continue
            served.append((raw_path, Entry(path, mode, object_id, int(size) if size.isdigit() else None,
                                           SUBMODULE if kind == 'commit' else BINARY, root.path)))
            if len(served) > LIMITS.snapshot_entries:
                raise RetrievalStartRefused(SNAPSHOT_TOO_LARGE,
                                            f'the served roots hold more than {LIMITS.snapshot_entries} entries')
        served.sort(key=lambda item: item[0])
        entries = [entry for _, entry in served]
        wanted = [entry for entry in entries if _read_candidate(entry)]
        read_bytes = sum(entry.size or 0 for entry in wanted)
        if read_bytes > LIMITS.snapshot_text_bytes:
            raise RetrievalStartRefused(SNAPSHOT_TOO_LARGE, f'the served roots hold {read_bytes} bytes of text '
                                                            f'candidates, more than {LIMITS.snapshot_text_bytes}')
        contents = self.contents(sorted({entry.object_id for entry in wanted}))
        classified = []
        for entry in entries:
            # Before every entry: classifying one may decode and parse a
            # document of up to the per-document limit.
            self.check_time()
            classified.append(_classified(entry, contents.get(entry.object_id)))
        self.check_time()
        return Snapshot(tuple(roots), tuple(classified), read_bytes, self.peak, self.clock() - self.began)

    def root_facts(self, root_paths: list[str]) -> list[RootFacts]:
        # A non-recursive listing descends into a tree that leads to another
        # pathspec instead of naming it, so a root that lies inside another
        # root is listed in a later process: one per nesting level.
        levels: dict[int, list[str]] = {}
        for path in root_paths:
            depth = sum(1 for other in root_paths if _below(path, other))
            levels.setdefault(depth, []).append(path)
        found = {}
        for depth in sorted(levels):
            listed = self.git('ls-tree', '-z', '--full-tree', f'--format={_ROOT_FORMAT}', '--end-of-options',
                              self.grant.hop_base, '--', *levels[depth])
            for fields, raw_path in _records(listed):
                if len(fields) == 3:
                    found[raw_path.decode('utf-8', 'replace')] = fields
        facts = []
        for root in self.grant.roots:
            fields = found.get(root.path)
            if fields is None:
                raise _grant_error(f'the served root {root.path} is absent at the Hop base')
            mode, kind, object_id = fields
            if not (kind == 'tree' or (kind == 'blob' and mode in _REGULAR_MODES)):
                raise _grant_error(f'the served root {root.path} is neither a directory nor a regular file '
                                   'at the Hop base')
            facts.append(RootFacts(root.path, object_id, kind, root.excluded_in_view))
        return facts

    def contents(self, object_ids: list[str]) -> dict[str, bytes]:
        if not object_ids:
            return {}
        output = self.git('cat-file', '--batch', input_bytes=''.join(f'{item}\n' for item in object_ids).encode())
        contents: dict[str, bytes] = {}
        position = 0
        for object_id in object_ids:
            end = output.find(b'\n', position)
            header = output[position:end].decode('ascii', 'replace').split(' ') if end >= 0 else []
            if len(header) == 2 and header[1] == 'missing':
                raise RetrievalStartRefused(git_read.MISSING_OBJECT, f'the blob {header[0]} is not in the object '
                                                                     'store (a partial clone does not fetch it)')
            if len(header) != 3 or header[0] != object_id or header[1] != 'blob' or not header[2].isdigit():
                raise RetrievalStartRefused(git_read.GIT_FAILED, 'git cat-file returned an unexpected record')
            size = int(header[2])
            contents[object_id] = output[end + 1:end + 1 + size]
            position = end + 1 + size + 1
            if len(contents[object_id]) != size:
                raise RetrievalStartRefused(git_read.GIT_FAILED, 'git cat-file returned a short record')
        return contents


def _read_candidate(entry: Entry) -> bool:
    return (entry.mode in _REGULAR_MODES or entry.mode == _SYMLINK_MODE) \
        and entry.size is not None and entry.size <= LIMITS.document_bytes


def _classified(entry: Entry, content: bytes | None) -> Entry:
    """The entry with its class: `submodule` for a gitlink, `symlink` (with
    its link text when read) for mode 120000, and for a regular blob
    `oversize` above the per-document limit, `binary` with a NUL in its
    first 8,000 bytes, `undecodable` if not UTF-8, else `text`. Any other
    mode is `binary`. Only `text` entries are searched and read."""
    def replace(**changes) -> Entry:
        return dataclasses.replace(entry, **changes)

    if entry.kind == SUBMODULE or entry.mode == _SUBMODULE_MODE:
        return replace(kind=SUBMODULE, size=None)
    if entry.mode == _SYMLINK_MODE:
        return replace(kind=SYMLINK, link_target=None if content is None else content.decode('utf-8', 'replace'))
    if entry.mode not in _REGULAR_MODES:
        return replace(kind=BINARY)
    if content is None:
        return replace(kind=OVERSIZE)
    if b'\0' in content[:_BINARY_PROBE_BYTES]:
        return replace(kind=BINARY)
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        return replace(kind=UNDECODABLE)
    outline = parse_outline(text) if entry.path.endswith(_DOCUMENT_SUFFIXES) else None
    return replace(kind=TEXT, text=text, outline=outline)


# -- answers ------------------------------------------------------------------

@dataclass(frozen=True)
class RetrievalAnswer:
    """A tool's answer: `text` is the serialized JSON object (provenance,
    `truncated`, data) within `LIMITS.answer_chars`. `arguments` are the
    normalized arguments, `sources` the (path, blob ID) pairs of the records
    the answer holds and `records` their number, for the call log."""

    tool: str
    text: str
    truncated: bool
    arguments: Mapping[str, object]
    sources: tuple[tuple[str, str], ...]
    records: int


@dataclass(frozen=True)
class RetrievalRefusal:
    """A refused call: a stable reason `code` and a `message` within
    `LIMITS.error_chars`."""

    tool: str
    code: str
    message: str
    arguments: Mapping[str, object]


RetrievalResult = RetrievalAnswer | RetrievalRefusal


def _serialize(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


_REQUIRED = object()


@dataclass(frozen=True)
class _Param:
    kind: str  # path | query | int | bool
    default: object = _REQUIRED
    minimum: int = 0
    maximum: int = 0


def _parameters(tool: str) -> Mapping[str, _Param]:
    limits = LIMITS
    path = _Param('path', None)

    def offset() -> _Param:
        return _Param('int', 0, 0, limits.max_offset)

    table: dict[str, dict[str, _Param]] = {
        'context': {},
        'list': {'path': path, 'offset': offset(), 'limit': _Param('int', limits.list_page, 1, limits.list_page)},
        'find': {'query': _Param('query'), 'path': path, 'offset': offset(),
                 'limit': _Param('int', limits.find_page, 1, limits.find_page)},
        'search': {'query': _Param('query'), 'path': path, 'case_sensitive': _Param('bool', False),
                   'context_lines': _Param('int', 0, 0, limits.context_lines), 'offset': offset(),
                   'limit': _Param('int', limits.search_page, 1, limits.search_page)},
        'outline': {'path': _Param('path'), 'offset': offset()},
        'read': {'path': _Param('path'), 'section': _Param('query', None),
                 'start_line': _Param('int', None, 1, limits.max_offset),
                 'line_count': _Param('int', limits.read_lines, 1, limits.read_lines)},
    }
    return table[tool]


def query_error(value: object) -> str | None:
    """Why ``value`` is not an admitted query or section text, or None: 1 to
    `LIMITS.query_chars` characters of valid UTF-8 without a newline (a
    match never spans lines). It is matched literally."""
    if not isinstance(value, str):
        return 'must be a string'
    if not 1 <= len(value) <= LIMITS.query_chars:
        return f'must have 1 to {LIMITS.query_chars} characters'
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        return 'must be valid UTF-8'
    if '\n' in value:
        return 'must not contain a newline'
    return None


def _validated(tool: str, arguments: object) -> dict[str, object]:
    if not isinstance(arguments, Mapping):
        raise _Refused(INVALID_ARGUMENTS, 'arguments must be an object')
    spec = _parameters(tool)
    unknown = sorted(str(name) for name in arguments if name not in spec)
    if unknown:
        raise _Refused(INVALID_ARGUMENTS, f"unknown argument(s) for {tool}: {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name, param in spec.items():
        if name not in arguments or (arguments[name] is None and param.default is None):
            if param.default is _REQUIRED:
                raise _Refused(INVALID_ARGUMENTS, f'{tool} requires the argument {name}')
            values[name] = param.default
            continue
        value = arguments[name]
        if param.kind == 'path':
            error = git_read.path_error(value)
            if error:
                raise _Refused(INVALID_PATH, f'{name}: {error}')
        elif param.kind == 'query':
            error = query_error(value)
            if error:
                raise _Refused(INVALID_ARGUMENTS, f'{name} {error}')
        elif param.kind == 'int':
            if (not isinstance(value, int) or isinstance(value, bool)
                    or not param.minimum <= value <= param.maximum):
                raise _Refused(INVALID_ARGUMENTS, f'{name} must be an integer from {param.minimum} to {param.maximum}')
        elif param.kind == 'bool':
            if not isinstance(value, bool):
                raise _Refused(INVALID_ARGUMENTS, f'{name} must be true or false')
        values[name] = value
    return values


@dataclass
class _Scan:
    """The outcome of a counted scan: the records of the requested page, the
    number of matches counted, and whether the scan ended early -- because
    it had counted enough (``more``) or at the compute bound (``cut``)."""

    page: list
    counted: int
    more: bool
    cut: bool


def _total(scan: _Scan) -> tuple[int | None, bool]:
    if scan.cut:
        return None, False
    cap = LIMITS.counted_total
    return min(scan.counted, cap), scan.counted > cap or scan.more


class Retriever:
    """One started retriever: the grant, the snapshot and the per-Hop budget.
    Create it with `start`; call tools with `call`."""

    def __init__(self, grant: RetrievalGrant, snapshot: Snapshot, *, git_version: str, object_format: str,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.grant = grant
        self.snapshot = snapshot
        self.git_version = git_version
        self.object_format = object_format
        self.clock = clock
        self.calls = 0
        self.answered_bytes = 0
        self._entries = {entry.path: entry for entry in snapshot.entries}
        self._deadline = 0.0

    # ---- dispatch ----

    def call(self, tool: str, arguments: Mapping[str, object] | None = None) -> RetrievalResult:
        """Validate and answer one call, within the per-Hop budget. Never
        raises for any request content."""
        arguments = {} if arguments is None else arguments
        name = tool if tool in TOOLS else ''
        if self.calls >= LIMITS.calls_per_hop or self.answered_bytes >= LIMITS.answered_bytes_per_hop:
            return RetrievalRefusal(name, BUDGET_EXHAUSTED,
                                    'the per-Hop budget of retrieval calls or answered bytes is spent', {})
        self.calls += 1
        self._deadline = self.clock() + LIMITS.request_seconds
        normalized: dict[str, object] = {}
        try:
            if tool not in TOOLS:
                raise _Refused(INVALID_ARGUMENTS, 'unknown tool; the tools are ' + ', '.join(TOOLS))
            values = _validated(tool, arguments)
            normalized.update(values)
            result: RetrievalResult = getattr(self, '_tool_' + tool)(values, normalized)
        except _Refused as refused:
            result = RetrievalRefusal(name, refused.code, _bounded_message(refused.message), dict(normalized))
        self.answered_bytes += len((result.text if isinstance(result, RetrievalAnswer) else result.message)
                                   .encode('utf-8'))
        return result

    def snapshot_record(self) -> dict:
        """The snapshot's measurements, per root and in total: the facts of
        the call log's ``snapshot`` line (CX4)."""
        return {
            'roots': [{'path': root.path, 'object': root.object_id, **self._counts(root.path)}
                      for root in self.snapshot.roots],
            'entries': len(self.snapshot.entries),
            'text_bytes': sum(entry.size or 0 for entry in self.snapshot.entries if entry.kind == TEXT),
            'read_bytes': self.snapshot.read_bytes,
            'peak_output_bytes': self.snapshot.peak_output_bytes,
            'build_seconds': round(self.snapshot.build_seconds, 3),
            'unicode_version': unicodedata.unidata_version,
        }

    def _counts(self, root: str) -> dict:
        classes = {kind: {'entries': 0, 'bytes': 0} for kind in CLASSES}
        for entry in self.snapshot.entries:
            if entry.root == root:
                classes[entry.kind]['entries'] += 1
                classes[entry.kind]['bytes'] += entry.size or 0
        return {'classes': classes}

    # ---- lookups ----

    def _check_time(self) -> bool:
        return self.clock() > self._deadline

    def _scope(self, path: str | None) -> list[Entry]:
        """The entries at or below ``path`` (every entry when None): refused
        `not_served` for a path the grant does not serve -- whatever the
        repository holds -- and `not_found` for a served path without
        entries."""
        if path is None:
            return list(self.snapshot.entries)
        if not self.grant.serves(path):
            raise _Refused(NOT_SERVED, f'{path} is not served by this retrieval server')
        entries = [entry for entry in self.snapshot.entries if _at_or_below(entry.path, path)]
        if not entries:
            raise _Refused(NOT_FOUND, f'{path} is not an entry of the Hop base')
        return entries

    def _document(self, path: str) -> Entry:
        self._scope(path)
        entry = self._entries.get(path)
        if entry is None:
            raise _Refused(NOT_A_TEXT_DOCUMENT, f'{path} is a directory; use list')
        if entry.kind != TEXT:
            raise _Refused(NOT_A_TEXT_DOCUMENT, f'{path} is a {entry.kind} entry; only text entries are read')
        return entry

    # ---- answers ----

    def _provenance(self, sources: Sequence[tuple[str, str]], quoted: bool) -> dict:
        grant = self.grant
        data = {
            'repository': grant.repository,
            'invocation': f'{grant.run_id}/{grant.hop_id}/{grant.invocation_id}',
            'object_format': self.object_format,
            'commit': grant.hop_base,
            'roots': [{'path': root.path, 'object': root.object_id} for root in self.snapshot.roots],
        }
        if quoted:
            data['sources'] = [{'path': path, 'blob': blob} for path, blob in sources]
        return data

    def _answer(self, tool: str, normalized: Mapping[str, object], build: Callable[[int], dict], total: int,
                sources: Callable[[int], list[tuple[str, str]]], *, quoted: bool = False,
                cut: bool = False) -> RetrievalAnswer:
        """Serialize the answer with as many of its ``total`` records as fit
        the answer limit; ``build(n)`` returns the data with the first ``n``
        and ``sources(n)`` their (path, blob ID) pairs, which the provenance
        names when the answer ``quoted`` document text. An answer that cannot
        hold even its first record is refused: an empty page would repeat the
        request in its paging hint. ``cut`` marks a scan the compute bound
        ended; with no record it is refused the same way."""
        if cut and total == 0:
            raise _Refused(OUTPUT_TRUNCATED, f'the {LIMITS.request_seconds:g} s compute bound ended the scan '
                                             'before the first requested record; narrow the request')

        def text(count: int) -> str:
            return _serialize({'provenance': self._provenance(_unique(sources(count)), quoted),
                               'truncated': cut or count < total, 'data': build(count)})

        def answer(count: int, body: str) -> RetrievalAnswer:
            return RetrievalAnswer(tool, body, cut or count < total, dict(normalized),
                                   tuple(_unique(sources(count))), count)

        candidate = text(total)
        if git_read.text_size(candidate) <= LIMITS.answer_chars:
            return answer(total, candidate)
        if git_read.text_size(text(min(total, 1))) > LIMITS.answer_chars:
            raise _Refused(OUTPUT_TRUNCATED, 'a single record of this answer exceeds the answer limit; '
                                             'narrow the request')
        low, high = 1, total - 1  # total >= 2 here; the largest count that fits is in [low, high]
        while low < high:
            middle = (low + high + 1) // 2
            if git_read.text_size(text(middle)) <= LIMITS.answer_chars:
                low = middle
            else:
                high = middle - 1
        return answer(low, text(low))

    # ---- the six tools ----

    def _tool_context(self, values: dict, normalized: dict) -> RetrievalAnswer:
        grant = self.grant
        roots = []
        for facts in self.snapshot.roots:
            roots.append({'path': facts.path, 'object': facts.object_id, 'type': facts.object_type,
                          'not_served_in_view': list(facts.excluded_in_view), **self._counts(facts.path)})
        data = {
            'repository': grant.repository,
            'run': grant.run_id, 'hop': grant.hop_id, 'invocation': grant.invocation_id,
            'phase': grant.phase,
            'hop_base': grant.hop_base,
            'object_format': self.object_format,
            'git_version': self.git_version,
            'source': 'committed content of the Hop base below the served roots; no worktree or index state',
            'roots': roots,
            'unicode_version': unicodedata.unidata_version,
            'tools': list(TOOLS),
            'limits': asdict(LIMITS),
        }
        return self._answer('context', normalized, lambda _count: data, 0, lambda _count: [])

    def _tool_list(self, values: dict, normalized: dict) -> RetrievalAnswer:
        entries = self._scope(values['path'])
        offset, limit = values['offset'], values['limit']
        page = entries[offset:offset + limit]
        scan = _Scan(page, len(entries), False, False)
        return self._paged('list', normalized, scan, offset, [entry.to_data() for entry in page],
                           [(entry.path, entry.object_id) for entry in page], key='entries')

    def _paged(self, tool: str, normalized: dict, scan: _Scan, offset: int, records: list, sources: list,
               *, key: str, quoted: bool = False, extra: dict | None = None) -> RetrievalAnswer:
        total, capped = _total(scan)
        more_beyond = scan.cut or scan.more or scan.counted > offset + len(records)

        def build(count: int) -> dict:
            more = count < len(records) or more_beyond
            return {**(extra or {}), 'offset': offset, key: records[:count], 'total': total,
                    'total_capped': capped, 'next_offset': offset + count if more else None}

        return self._answer(tool, normalized, build, len(records), lambda count: sources[:count],
                            quoted=quoted, cut=scan.cut)

    def _tool_find(self, values: dict, normalized: dict) -> RetrievalAnswer:
        entries = self._scope(values['path'])
        query = values['query'].casefold()
        offset, limit = values['offset'], values['limit']
        need = max(LIMITS.counted_total, offset + limit) + 1
        scan = _Scan([], 0, False, False)
        for index, entry in enumerate(entries):
            if index % _TIME_CHECK_INTERVAL == 0 and self._check_time():
                scan.cut = True
                break
            matched = []
            if query in entry.path.casefold():
                matched.append('path')
            title = entry.title
            if title is not None and query in title.casefold():
                matched.append('title')
            headings = []
            if entry.outline is not None:
                title_line = _title_line(entry.outline)
                headings = [heading for heading in entry.outline.headings
                            if heading.line != title_line and query in heading.text.casefold()]
                if headings:
                    matched.append('heading')
            if not matched:
                continue
            if offset <= scan.counted < offset + limit:
                record = entry.to_data()
                record['matched'] = matched
                record['headings'] = [heading.to_data() for heading in headings]
                scan.page.append((record, (entry.path, entry.object_id)))
            scan.counted += 1
            if scan.counted >= need:
                scan.more = True
                break
        records = [record for record, _ in scan.page]
        return self._paged('find', normalized, scan, offset, records, [source for _, source in scan.page],
                           key='matches')

    def _tool_search(self, values: dict, normalized: dict) -> RetrievalAnswer:
        entries = [entry for entry in self._scope(values['path']) if entry.kind == TEXT]
        folded = not values['case_sensitive']
        query = values['query']
        needle = query.casefold() if folded else query
        offset, limit, around = values['offset'], values['limit'], values['context_lines']
        need = max(LIMITS.counted_total, offset + limit) + 1
        scan = _Scan([], 0, False, False)
        for entry in entries:
            if self._check_time():
                scan.cut = True
                break
            text = entry.text or ''
            haystack = text.casefold() if folded else text
            lines: list[str] | None = None
            for number in _matching_lines(haystack, needle):
                if offset <= scan.counted < offset + limit:
                    if lines is None:
                        lines = _lines(text)
                    scan.page.append((_hit(entry, lines, number, query, folded, around),
                                      (entry.path, entry.object_id)))
                scan.counted += 1
                if scan.counted >= need:
                    scan.more = True
                    break
                if scan.counted % _TIME_CHECK_INTERVAL == 0 and self._check_time():
                    scan.cut = True
                    break
            if scan.more or scan.cut:
                break
        records = [record for record, _ in scan.page]
        return self._paged('search', normalized, scan, offset, records, [source for _, source in scan.page],
                           key='hits', quoted=True,
                           extra={'query': query, 'case_sensitive': not folded})

    def _tool_outline(self, values: dict, normalized: dict) -> RetrievalAnswer:
        entry = self._document(values['path'])
        outline = entry.outline or Outline(None, (), ())
        headings = [heading.to_data() for heading in outline.headings]
        links = [link.to_data() for link in outline.links]
        offset = values['offset']
        records = (headings + links)[offset:]
        total = len(headings) + len(links)

        def build(count: int) -> dict:
            shown_headings = records[:count][:max(0, len(headings) - offset)]
            shown_links = records[len(shown_headings):count]
            end = offset + count
            return {'path': entry.path, 'blob': entry.object_id, 'title': outline.title,
                    'offset': offset, 'headings': shown_headings, 'links': shown_links,
                    'total_records': total, 'next_offset': end if end < total else None}

        source = [(entry.path, entry.object_id)]
        return self._answer('outline', normalized, build, len(records), lambda _count: source, quoted=True)

    def _tool_read(self, values: dict, normalized: dict) -> RetrievalAnswer:
        entry = self._document(values['path'])
        lines = (entry.text or '').split('\n')
        complete_last = lines[-1] == ''
        if complete_last:
            lines.pop()
        total = len(lines)
        first, last = 1, total
        section = None
        if values['section'] is not None:
            heading, first, last = _section(entry, values['section'], total)
            section = {**heading.to_data(), 'start_line': first, 'end_line': last}
        start = values['start_line'] if values['start_line'] is not None else first
        normalized['start_line'] = start
        if section is not None and not first <= start <= last:
            raise _Refused(INVALID_ARGUMENTS, f'start_line {start} lies outside the section, lines {first} to {last}')
        if start > max(1, last):
            raise _Refused(INVALID_ARGUMENTS, f'{entry.path} has {total} lines')
        end = min(last, start - 1 + values['line_count'])
        selected = lines[start - 1:end]

        def build(count: int) -> dict:
            stop = start - 1 + count
            content = '\n'.join(selected[:count])
            if count and (stop < total or complete_last):
                content += '\n'
            return {'path': entry.path, 'blob': entry.object_id, 'size': entry.size, 'section': section,
                    'start_line': start, 'line_count': count, 'total_lines': total,
                    'next_start_line': stop + 1 if stop < last else None, 'content': content}

        source = [(entry.path, entry.object_id)]
        return self._answer('read', normalized, build, len(selected), lambda _count: source, quoted=True)


def _unique(sources: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    return list(dict.fromkeys(sources))


def _title_line(outline: Outline) -> int | None:
    for heading in outline.headings:
        if heading.level == 1 and heading.text == outline.title:
            return heading.line
    return None


def _section(entry: Entry, name: str, total: int) -> tuple[Heading, int, int]:
    """The heading named ``name`` -- by its anchor or its exact text -- and
    its section's first and last line: to the line before the next heading
    of the same or a higher level (a level number not above its own)."""
    headings = entry.outline.headings if entry.outline else ()
    candidates = [heading for heading in headings if heading.anchor == name or heading.text == name]
    if not candidates:
        raise _Refused(SECTION_NOT_FOUND, f'{entry.path} has no heading with the anchor or text {name!r}')
    if len(candidates) > 1:
        lines = ', '.join(str(heading.line) for heading in candidates)
        raise _Refused(AMBIGUOUS_SECTION, f'{entry.path} has several headings named {name!r} (lines {lines}); '
                                          'read by line range instead')
    heading = candidates[0]
    last = total
    for other in headings:
        if other.line > heading.line and other.level <= heading.level:
            last = other.line - 1
            break
    return heading, heading.line, last


def _matching_lines(haystack: str, needle: str) -> Iterator[int]:
    """The 1-based numbers of the lines of ``haystack`` that contain
    ``needle``, each once, in order."""
    line, scanned = 1, 0
    position = haystack.find(needle)
    while position != -1:
        line += haystack.count('\n', scanned, position)
        yield line
        end = haystack.find('\n', position)
        if end == -1:
            return
        line += 1
        scanned = end + 1
        position = haystack.find(needle, scanned)


def _column(line: str, needle: str, folded: bool) -> int:
    """The character offset in ``line`` where the first match begins."""
    if not folded:
        return max(0, line.find(needle))
    target = line.casefold().find(needle)
    size = 0
    for index, character in enumerate(line):
        size += len(character.casefold())
        if size > target:
            return index
    return 0


def _excerpt(line: str) -> str:
    return line.removesuffix('\r')[:LIMITS.excerpt_chars]


def _hit(entry: Entry, lines: list[str], number: int, query: str, folded: bool, around: int) -> dict:
    """One `search` hit: the line, bounded to `LIMITS.excerpt_chars`
    characters around its first match (``text_start`` is where the excerpt
    begins in the line), and up to ``around`` bounded lines on either side."""
    line = lines[number - 1].removesuffix('\r')
    width = LIMITS.excerpt_chars
    start = 0
    if len(line) > width:
        column = _column(line, query.casefold() if folded else query, folded)
        start = max(0, min(column - (width - len(query)) // 2, len(line) - width))
    record = {'path': entry.path, 'blob': entry.object_id, 'line': number, 'text': line[start:start + width],
              'text_start': start, 'line_length': len(line)}
    if around:
        record['before'] = [{'line': index + 1, 'text': _excerpt(lines[index])}
                            for index in range(max(0, number - 1 - around), number - 1)]
        record['after'] = [{'line': index + 1, 'text': _excerpt(lines[index])}
                           for index in range(number, min(len(lines), number + around))]
    return record


# -- start --------------------------------------------------------------------

def build_snapshot(view: git_read.GitView, grant: RetrievalGrant, *,
                   clock: Callable[[], float] = time.monotonic) -> Snapshot:
    """Read the served roots at the Hop base into memory: one non-recursive
    `ls-tree` for the roots' own entries, one `ls-tree -r` for their
    content and one `cat-file --batch` for the blobs to classify, each
    through `git_read.run_confined_git`; then classification and parsing.
    Refused by name: `snapshot_too_large` (an entry count, the bytes to read
    or one Git output above its limit), `snapshot_timeout`, `invalid_grant`
    for a root that is absent or neither a directory nor a regular file at
    the Hop base, and the runner's own refusals."""
    return _SnapshotBuild(view, grant, clock).build()


def start(grant: RetrievalGrant, *, clock: Callable[[], float] = time.monotonic) -> Retriever:
    """Run the Git read core's start checks for the grant (G-0), build the
    snapshot and return a retriever, or refuse by name
    (`RetrievalStartRefused`). Every Git process runs confined."""
    if not isinstance(grant, RetrievalGrant):
        raise RetrievalStartRefused(INVALID_GRANT, 'a RetrievalGrant is required')
    try:
        reader = git_read.start(grant.git_read_grant())
    except git_read.GitReadStartRefused as refused:
        raise RetrievalStartRefused(refused.code, refused.message) from None
    snapshot = build_snapshot(reader.view, grant, clock=clock)
    return Retriever(grant, snapshot, git_version=reader.git_version, object_format=reader.object_format,
                     clock=clock)
