#!/usr/bin/env python3
"""Build, check, serve and watch the standalone presentations under docs/presentations.

Documentation tooling only: Python standard library, no network access, never imported by
or packaged into the WFC product. Presentations are AsciiDoc sources rendered with
`asciidoctor -r asciidoctor-revealjs -b revealjs`; the Reveal.js runtime is the vendored copy
under docs/presentations/vendor/reveal.js and every generated file is relocatable and offline.

Commands (all paths are resolved against the repository root, not the working directory):

  build   render presentations and the overview page into the output directory
  check   build, then verify the output (presence, no external reference, local files exist)
  serve   serve the output directory over HTTP (127.0.0.1 by default)
  watch   rebuild whatever is affected whenever a source file changes
  dev     build, serve and watch with live reload in one process
  clean   remove the output directory (only an output directory created by this tool)
"""

from __future__ import annotations

import argparse
import html
import http.server
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = Path("build") / "presentations"
OUTPUT_MARKER = ".wfc-presentations-output"
STAGING_NAME = ".staging"
RESERVED_NAMES = frozenset({"shared", "vendor"})
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

GEM_NAME = "asciidoctor-revealjs"
GEM_VERSION = "5.2.0"
GEMFILE_HINT = "docs/presentations/Gemfile"

VENDOR_REQUIRED = (
    "dist/reveal.js",
    "dist/reveal.css",
    "dist/reset.css",
    "plugin/notes/notes.js",
    "plugin/notes/speaker-view.html",
    "plugin/zoom/zoom.js",
    "plugin/search/search.js",
)
VENDOR_COPIED = ("dist", "plugin", "LICENSE")
SHARED_REQUIRED = (
    "theme/tokens.css",
    "theme/wfc.css",
    "theme/wfc-layouts.css",
    "theme/overview.css",
    "js/wfc.js",
)
HELPER_SCRIPT = "shared/js/wfc.js"

# Defaults a presentation may override in its own header (soft attributes, `name=value@`).
SOFT_ATTRIBUTES = (
    ("revealjs_hash", "true"),
    ("revealjs_width", "1280"),
    ("revealjs_height", "720"),
    ("revealjs_margin", "0.04"),
    ("revealjs_center", "false"),
    # slides are flex columns (title on top, content centred below): see theme/wfc.css
    ("revealjs_display", "flex"),
    ("revealjs_transition", "fade"),
    ("revealjs_transitionspeed", "fast"),
    ("revealjs_plugin_search", "enabled"),
)

LIVERELOAD_PATH = "/__livereload"
LIVERELOAD_SNIPPET = """<script>
(function () {
  if (!window.EventSource) { return; }
  var seen = null;
  var source = new EventSource("/__livereload");
  source.addEventListener("hello", function (event) {
    if (seen !== null && seen !== event.data) { window.location.reload(); }
    seen = event.data;
  });
  source.addEventListener("reload", function () { window.location.reload(); });
})();
</script>
"""

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".adoc": "text/plain; charset=utf-8",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".pdf": "application/pdf",
}
DEFAULT_MIME = "application/octet-stream"


class ToolError(Exception):
    """A precise, user-facing failure; the message is printed without a traceback."""


def say(message: str) -> None:
    print(f"presentations: {message}", flush=True)


# --------------------------------------------------------------------------------------
# Project layout
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Project:
    """The repository locations the tool works with (injectable for tests)."""

    root: Path = ROOT

    @property
    def presentations(self) -> Path:
        return self.root / "docs" / "presentations"

    @property
    def vendor(self) -> Path:
        return self.presentations / "vendor" / "reveal.js"

    @property
    def shared(self) -> Path:
        return self.presentations / "shared"

    @property
    def tool(self) -> Path:
        return self.root / "scripts" / "wfc_presentations.py"

    def resolve_out(self, out: str | Path | None) -> Path:
        """Resolve an output directory; a relative path is relative to the repository root."""
        chosen = Path(DEFAULT_OUT if out is None else out)
        if not chosen.is_absolute():
            chosen = self.root / chosen
        return Path(os.path.normpath(chosen))

    def display(self, path: Path) -> str:
        """Show a path relative to the repository root when it lies inside it."""
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)


def is_within(parent: Path, child: Path) -> bool:
    """True if `child` equals `parent` or lies below it (both are compared as given)."""
    return child == parent or parent in child.parents


# --------------------------------------------------------------------------------------
# Discovery and metadata
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Presentation:
    slug: str
    source: Path
    title: str
    subtitle: str
    date: str


ATTRIBUTE_ENTRY = re.compile(r"^:([A-Za-z0-9_][A-Za-z0-9_-]*):[ \t]*(.*?)[ \t]*$")
DOCUMENT_TITLE = re.compile(r"^=[ \t]+(.+?)[ \t]*$")
SECTION_TITLE = re.compile(r"^={2,6}[ \t]")


def read_header(text: str) -> tuple[str, dict[str, str]]:
    """Return the document title and the header attribute entries of AsciiDoc source.

    The header ends at the first section title; attribute names are lower-cased.
    """
    title = ""
    attributes: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.rstrip()
        if stripped.startswith("//"):
            continue
        if SECTION_TITLE.match(stripped):
            break
        if not title:
            found = DOCUMENT_TITLE.match(stripped)
            if found:
                title = found.group(1)
                continue
        entry = ATTRIBUTE_ENTRY.match(stripped)
        if entry:
            attributes[entry.group(1).lower()] = entry.group(2)
    return title, attributes


def describe(slug: str, source: Path) -> Presentation:
    title, attributes = read_header(source.read_text(encoding="utf-8"))
    return Presentation(
        slug=slug,
        source=source,
        title=title or slug,
        subtitle=attributes.get("subtitle") or attributes.get("description") or "",
        date=attributes.get("revdate") or attributes.get("date") or "",
    )


def is_presentation_name(name: str) -> bool:
    """Directories starting with `_` or `.`, `shared` and `vendor` are not presentations."""
    return not name.startswith(("_", ".")) and name not in RESERVED_NAMES


def discover(presentations_dir: Path) -> list[Presentation]:
    """Find `<slug>/<slug>.adoc` below the presentations directory, ordered by slug."""
    if not presentations_dir.is_dir():
        raise ToolError(f"presentations directory not found: {presentations_dir}")
    found = []
    for entry in sorted(presentations_dir.iterdir(), key=lambda item: item.name):
        if not entry.is_dir() or not is_presentation_name(entry.name):
            continue
        if not SLUG_PATTERN.match(entry.name):
            raise ToolError(
                f"invalid presentation directory name '{entry.name}': use lower-case letters, "
                "digits, '-' and '_' and start with a letter or digit "
                "(prefix a directory with '_' to keep it out of the build)"
            )
        source = entry / f"{entry.name}.adoc"
        if not source.is_file():
            raise ToolError(
                f"presentation directory '{entry.name}' has no source file '{entry.name}.adoc' "
                f"(expected {source}); rename the source or prefix the directory with '_'"
            )
        found.append(describe(entry.name, source))
    return found


def select(presentations: Sequence[Presentation], slugs: Sequence[str]) -> list[Presentation]:
    by_slug = {presentation.slug: presentation for presentation in presentations}
    unknown = [slug for slug in slugs if slug not in by_slug]
    if unknown:
        available = ", ".join(sorted(by_slug)) or "none"
        raise ToolError(
            f"unknown presentation(s): {', '.join(unknown)}; available presentations: {available}"
        )
    return [by_slug[slug] for slug in sorted(set(slugs))]


# --------------------------------------------------------------------------------------
# Toolchain and input verification
# --------------------------------------------------------------------------------------

Runner = Callable[[Sequence[str]], "tuple[int, str]"]


def run_capture(args: Sequence[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(list(args), capture_output=True, text=True, check=False)
    except OSError as exc:
        return 127, str(exc)
    return done.returncode, (done.stdout + done.stderr).strip()


def parse_gem_versions(output: str, name: str = GEM_NAME) -> list[str]:
    """Extract the installed versions from `gem list --exact NAME` output."""
    for line in output.splitlines():
        found = re.match(rf"^{re.escape(name)} \((.*)\)\s*$", line.strip())
        if not found:
            continue
        versions = []
        for part in found.group(1).split(","):
            part = part.strip()
            if part.startswith("default:"):
                part = part[len("default:") :].strip()
            if part:
                versions.append(part)
        return versions
    return []


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) if part.isdigit() else 0 for part in re.split(r"[.\-]", version))


def verify_toolchain(
    which: Callable[[str], str | None] = shutil.which, run: Runner = run_capture
) -> None:
    """Check `asciidoctor` and the pinned converter gem; raise one actionable ToolError."""
    problems = []
    install = f"gem install {GEM_NAME} -v {GEM_VERSION}"
    if which("asciidoctor") is None:
        problems.append(
            "the command `asciidoctor` was not found on PATH. Install Ruby and run: "
            f"gem install asciidoctor -v 2.0.23 (or: bundle install --gemfile {GEMFILE_HINT})"
        )
    if which("gem") is None:
        problems.append(
            f"the command `gem` (RubyGems) was not found on PATH, so the version of {GEM_NAME} "
            f"cannot be verified; it must be exactly {GEM_VERSION}"
        )
    else:
        code, output = run(["gem", "list", "--local", "--exact", GEM_NAME])
        versions = parse_gem_versions(output) if code == 0 else []
        if code != 0:
            problems.append(f"`gem list --local --exact {GEM_NAME}` failed (exit {code}): {output}")
        elif not versions:
            problems.append(
                f"the gem {GEM_NAME} is not installed (found: none, expected: {GEM_VERSION}). "
                f"Install it with: {install} (or: bundle install --gemfile {GEMFILE_HINT})"
            )
        elif GEM_VERSION not in versions:
            problems.append(
                f"the gem {GEM_NAME} has the wrong version (found: {', '.join(versions)}, "
                f"expected exactly: {GEM_VERSION}). Install the pinned version with: {install}"
            )
        else:
            newer = [v for v in versions if version_key(v) > version_key(GEM_VERSION)]
            if newer:
                problems.append(
                    f"the gem {GEM_NAME} is installed in {GEM_VERSION} but also in a newer version "
                    f"({', '.join(newer)}), which `asciidoctor -r {GEM_NAME}` would load instead "
                    f"(expected exactly: {GEM_VERSION}). Remove it with: "
                    f"gem uninstall {GEM_NAME} -v {newer[0]}"
                )
    if problems:
        raise ToolError(
            "the Ruby toolchain for presentations is not usable:\n"
            + "\n".join(f"  - {problem}" for problem in problems)
        )


def verify_inputs(project: Project) -> None:
    """Check that the vendored runtime and the shared theme files exist."""
    missing = [name for name in VENDOR_REQUIRED if not (project.vendor / name).is_file()]
    problems = []
    if missing:
        listed = ", ".join(f"vendor/reveal.js/{name}" for name in missing)
        hint = ""
        if any(name.startswith("dist/") for name in missing):
            hint = (
                " Note: the repository's .gitignore rule `dist/` ignores every directory named "
                "dist, so dist/ files are not tracked unless they were added with `git add -f`; "
                "restore the files listed in vendor/reveal.js/VENDOR.adoc."
            )
        problems.append(
            f"missing vendored reveal.js file(s) under docs/presentations: {listed}.{hint}"
        )
    absent = [name for name in SHARED_REQUIRED if not (project.shared / name).is_file()]
    if absent:
        problems.append(
            "missing shared theme file(s) under docs/presentations/shared: " + ", ".join(absent)
        )
    if problems:
        raise ToolError("\n".join(problems))


def verify_environment(project: Project) -> None:
    verify_toolchain()
    verify_inputs(project)


# --------------------------------------------------------------------------------------
# Rendering and build
# --------------------------------------------------------------------------------------

Renderer = Callable[[Project, Presentation, Path], None]


def asciidoctor_command(presentation: Presentation, destination: Path) -> list[str]:
    command = [
        "asciidoctor",
        "-r",
        GEM_NAME,
        "-b",
        "revealjs",
        "--failure-level",
        "WARN",
        "-a",
        "revealjsdir=../reveal.js",
        "-a",
        "revealjs_customtheme=../shared/theme/wfc.css",
        "-a",
        "customcss=../shared/theme/wfc-layouts.css",
        "-a",
        "figure-caption!",
        "-a",
        "example-caption!",
    ]
    for name, value in SOFT_ATTRIBUTES:
        command += ["-a", f"{name}={value}@"]
    command += ["-D", str(destination), "-o", "index.html", str(presentation.source)]
    return command


def render_with_asciidoctor(
    project: Project, presentation: Presentation, destination: Path
) -> None:
    command = asciidoctor_command(presentation, destination)
    shown = " ".join(command).replace(str(project.root) + os.sep, "")
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ToolError(f"cannot run asciidoctor for '{presentation.slug}': {exc}") from exc
    diagnostics = (done.stdout + done.stderr).strip()
    if done.returncode != 0:
        raise ToolError(
            f"asciidoctor failed for '{presentation.slug}' (exit {done.returncode}; warnings "
            f"and errors both fail the build):\n{indent(diagnostics) or '  (no diagnostics)'}\n"
            f"  command: {shown}"
        )
    if diagnostics:
        say(f"asciidoctor output for '{presentation.slug}':\n{indent(diagnostics)}")


def indent(text: str) -> str:
    return "\n".join(f"  {line}" for line in text.splitlines())


def remove_tree(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def copy_tree(source: Path, destination: Path) -> None:
    remove_tree(destination)
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def prepare_output(project: Project, out: Path) -> None:
    """Create the output directory or refuse when it is not ours to write."""
    if is_within(project.presentations, out) or is_within(out, project.root):
        raise ToolError(
            f"refusing to use {project.display(out)} as the output directory: it contains the "
            "repository or lies inside the presentation sources; use a directory such as "
            "build/presentations"
        )
    if out.is_symlink() or (out.exists() and not out.is_dir()):
        raise ToolError(f"output path {project.display(out)} is a symlink or not a directory")
    if out.exists() and not (out / OUTPUT_MARKER).is_file() and any(out.iterdir()):
        raise ToolError(
            f"refusing to build into {project.display(out)}: the directory is not empty and was "
            f"not created by this tool (no {OUTPUT_MARKER} file); choose another --out"
        )
    out.mkdir(parents=True, exist_ok=True)
    (out / OUTPUT_MARKER).write_text(
        "Generated by scripts/wfc_presentations.py; `clean` may remove this directory.\n",
        encoding="utf-8",
    )


def copy_runtime(project: Project, out: Path) -> None:
    """Copy the vendored reveal.js subset and the shared theme into the output."""
    runtime = out / "reveal.js"
    remove_tree(runtime)
    runtime.mkdir(parents=True)
    for name in VENDOR_COPIED:
        source = project.vendor / name
        if source.is_dir():
            copy_tree(source, runtime / name)
        elif source.is_file():
            shutil.copy2(source, runtime / name)
    copy_tree(project.shared, out / "shared")


def inject_helper_script(page: str, source: str = HELPER_SCRIPT) -> str:
    """Add the shared browser helper just before `</body>` of a rendered presentation."""
    # search the original text: `str.lower()` may change the length of non-ASCII text
    matches = list(re.finditer(r"</body\s*>", page, re.IGNORECASE))
    if not matches:
        raise ToolError("the rendered presentation has no </body>; cannot add the helper script")
    marker = matches[-1].start()
    return page[:marker] + f'<script src="../{source}"></script>\n' + page[marker:]


def build_presentation(
    project: Project, out: Path, presentation: Presentation, render: Renderer
) -> None:
    """Render into a staging directory and swap it in only after the render succeeded."""
    staging = out / STAGING_NAME / presentation.slug
    remove_tree(staging)
    staging.mkdir(parents=True)
    try:
        render(project, presentation, staging)
        index = staging / "index.html"
        if not index.is_file():
            raise ToolError(f"rendering '{presentation.slug}' produced no index.html")
        page = index.read_text(encoding="utf-8")
        index.write_text(inject_helper_script(page), encoding="utf-8")
        assets = presentation.source.parent / "assets"
        if assets.is_dir():
            copy_tree(assets, staging / "assets")
        target = out / presentation.slug
        remove_tree(target)
        shutil.move(str(staging), str(target))
    finally:
        remove_tree(staging)
        try:
            (out / STAGING_NAME).rmdir()
        except OSError:
            pass


def render_overview(presentations: Iterable[Presentation]) -> str:
    """The overview page: one card per presentation, relative links, shared dark theme."""
    cards = []
    for presentation in sorted(presentations, key=lambda item: item.slug):
        meta = " · ".join(part for part in (presentation.date, presentation.slug) if part)
        subtitle = (
            f'<span class="subtitle">{html.escape(presentation.subtitle)}</span>'
            if presentation.subtitle
            else ""
        )
        cards.append(
            f'    <li><a href="{quote(presentation.slug)}/index.html">'
            f'<span class="title">{html.escape(presentation.title)}</span>'
            f"{subtitle}"
            f'<span class="meta">{html.escape(meta)}</span></a></li>'
        )
    items = "\n".join(cards) if cards else '    <li class="empty">No presentations found.</li>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Presentations</title>
  <link rel="stylesheet" href="shared/theme/tokens.css">
  <link rel="stylesheet" href="shared/theme/overview.css">
</head>
<body>
  <main>
    <header>
      <p class="kicker">docs/presentations</p>
      <h1>Presentations</h1>
    </header>
    <ol class="cards">
{items}
    </ol>
  </main>
</body>
</html>
"""


def write_overview(project: Project, out: Path) -> list[Presentation]:
    """List every discovered presentation whose rendered output exists."""
    listed = [
        presentation
        for presentation in discover(project.presentations)
        if (out / presentation.slug / "index.html").is_file()
    ]
    (out / "index.html").write_text(render_overview(listed), encoding="utf-8")
    return listed


def prune_stale(out: Path, current: Iterable[str]) -> None:
    """Remove output directories of presentations that no longer exist as sources."""
    keep = set(current) | RESERVED_NAMES | {"reveal.js", STAGING_NAME}
    for entry in sorted(out.iterdir()):
        if entry.is_dir() and entry.name not in keep and (entry / "index.html").is_file():
            remove_tree(entry)


def build(
    project: Project,
    out: Path,
    slugs: Sequence[str] | None = None,
    *,
    render: Renderer = render_with_asciidoctor,
    verify: Callable[[Project], None] | None = verify_environment,
    refresh_runtime: bool = True,
) -> list[Presentation]:
    """Build the selected presentations (all when `slugs` is None) and the overview page."""
    discovered = discover(project.presentations)
    chosen = discovered if slugs is None else select(discovered, slugs)
    if verify is not None:
        verify(project)
    prepare_output(project, out)
    if refresh_runtime or not (out / "reveal.js").is_dir() or not (out / "shared").is_dir():
        copy_runtime(project, out)
    failures = []
    for presentation in chosen:
        try:
            build_presentation(project, out, presentation, render)
        except ToolError as exc:
            failures.append(str(exc))
        else:
            say(f"built '{presentation.slug}' -> {project.display(out / presentation.slug)}/")
    if slugs is None:
        prune_stale(out, (presentation.slug for presentation in discovered))
    write_overview(project, out)
    say(f"overview -> {project.display(out / 'index.html')}")
    if failures:
        raise ToolError("\n".join(failures))
    return chosen


# --------------------------------------------------------------------------------------
# Output verification (`check`)
# --------------------------------------------------------------------------------------

URL_ATTRIBUTES = frozenset(
    {
        "src",
        "href",
        "poster",
        "data",
        "action",
        "formaction",
        "xlink:href",
        "background",
        "manifest",
        "data-src",
        "data-background-image",
        "data-background-video",
        "data-background-iframe",
    }
)
SCANNED_SUFFIXES = frozenset({".html", ".htm", ".css", ".svg"})
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)"'\s][^)]*?))\s*\)""", re.IGNORECASE)
CSS_IMPORT = re.compile(r"""@import\s+(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
PRIVATE_PATH = re.compile(r"(?<![\w.])/(?:home|Users)/[\w.-]+/")


@dataclass(frozen=True)
class Reference:
    tag: str
    attribute: str
    value: str


class ReferenceCollector(HTMLParser):
    """Collect URL-bearing attributes and CSS text from HTML or SVG markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[Reference] = []
        self.css: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value for name, value in attrs if value is not None}
        for name, value in values.items():
            if name in URL_ATTRIBUTES:
                self.references.append(Reference(tag, name, value.strip()))
            elif name == "srcset":
                for candidate in value.split(","):
                    parts = candidate.strip().split()
                    if parts:
                        self.references.append(Reference(tag, name, parts[0]))
            elif name == "style":
                self.css.append(value)
        if tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            found = re.search(r"url\s*=\s*(\S+)", values.get("content", ""), re.IGNORECASE)
            if found:
                self.references.append(Reference(tag, "content", found.group(1).strip("'\"")))
        if tag == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.css.append(data)


def css_references(text: str) -> list[str]:
    """The `url()` and `@import` targets of CSS text; comments are ignored."""
    stripped = CSS_COMMENT.sub("", text)
    found = []
    for pattern in (CSS_URL, CSS_IMPORT):
        for match in pattern.finditer(stripped):
            value = next(group for group in match.groups() if group is not None)
            found.append(value.strip())
    return found


def is_external(reference: str) -> bool:
    """True for a reference that leaves the output: any URL scheme except `data:`."""
    value = reference.strip()
    if value.startswith("//"):
        return True
    try:
        scheme = urlsplit(value).scheme.lower()
    except ValueError:
        return True
    return bool(scheme) and scheme not in ("data", "about")


def read_allow_list(path: Path | None) -> frozenset[str]:
    """Allowed external `<a href>` targets, one per line; `#` starts a comment line."""
    if path is None:
        return frozenset()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ToolError(f"cannot read the allow-list {path}: {exc}") from exc
    return frozenset(
        line.strip() for line in lines if line.strip() and not line.strip().startswith("#")
    )


def local_target_problem(out: Path, base: Path, reference: str) -> str | None:
    """Return a problem description if a local reference does not resolve inside the output."""
    path = unquote(urlsplit(reference).path)
    if not path:
        return None
    if path.startswith("/"):
        return f"root-absolute reference '{reference}' (output must be relocatable)"
    target = Path(os.path.normpath(base / path))
    if not is_within(out, target):
        return f"reference '{reference}' leaves the output directory"
    if target.is_dir():
        return None if (target / "index.html").is_file() else f"missing file for '{reference}'"
    if not target.is_file():
        return f"missing file for '{reference}'"
    return None


def check_file(out: Path, path: Path, allow: frozenset[str]) -> list[str]:
    """Problems found in one generated HTML, CSS or SVG file."""
    problems = []
    text = path.read_text(encoding="utf-8", errors="replace")
    relative = path.relative_to(out).as_posix()
    references: list[Reference] = []
    css_texts: list[str] = []
    if path.suffix == ".css":
        css_texts.append(text)
    else:
        collector = ReferenceCollector()
        collector.feed(text)
        collector.close()
        references = collector.references
        css_texts = collector.css
    for css in css_texts:
        references += [Reference("css", "url", value) for value in css_references(css)]
    for reference in references:
        value = reference.value
        if not value or value.startswith("#") or value.lower().startswith(("data:", "about:")):
            continue
        shown = f"{relative}: <{reference.tag}> {reference.attribute}"
        if is_external(value):
            if reference.tag == "a" and reference.attribute == "href" and value in allow:
                continue
            problems.append(f"{shown} references an external resource: {value}")
            continue
        problem = local_target_problem(out, path.parent, value)
        if problem:
            problems.append(f"{shown}: {problem}")
    return problems


def check_output(
    project: Project,
    out: Path,
    presentations: Sequence[Presentation],
    allow: frozenset[str] = frozenset(),
) -> list[str]:
    """Deterministic verification of a built output directory; returns the problems."""
    problems = []
    overview = out / "index.html"
    if not overview.is_file():
        problems.append("index.html: the overview page is missing")
    else:
        collector = ReferenceCollector()
        collector.feed(overview.read_text(encoding="utf-8"))
        linked = {reference.value for reference in collector.references if reference.tag == "a"}
        for presentation in presentations:
            if f"{presentation.slug}/index.html" not in linked:
                problems.append(f"index.html: the overview does not list '{presentation.slug}'")
    for presentation in presentations:
        if not (out / presentation.slug / "index.html").is_file():
            problems.append(f"{presentation.slug}/index.html: the presentation is missing")
    root_text = str(project.root)
    for path in sorted(out.rglob("*")):
        if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
            continue
        relative = path.relative_to(out).as_posix()
        if STAGING_NAME in path.relative_to(out).parts:
            continue
        problems += check_file(out, path, allow)
        text = path.read_text(encoding="utf-8", errors="replace")
        if root_text in text or PRIVATE_PATH.search(text):
            problems.append(f"{relative}: contains an absolute private path")
    return problems


# --------------------------------------------------------------------------------------
# HTTP server with optional live reload
# --------------------------------------------------------------------------------------


def split_request_path(raw: str) -> list[str] | None:
    """Split a request path into safe segments; None for anything suspicious."""
    path = raw.split("?", 1)[0].split("#", 1)[0]
    try:
        decoded = unquote(path, errors="strict")
    except UnicodeDecodeError:
        return None
    if "\x00" in decoded or "\\" in decoded:
        return None
    segments = [segment for segment in decoded.split("/") if segment not in ("", ".")]
    if any(segment == ".." or segment.startswith(".") for segment in segments):
        return None
    return segments


def resolve_request_path(root: Path, raw: str) -> Path | None:
    """Map a request path to a location inside `root`, or None (traversal, hidden, symlink)."""
    segments = split_request_path(raw)
    if segments is None:
        return None
    try:
        resolved_root = root.resolve()
        candidate = resolved_root.joinpath(*segments).resolve()
    except (OSError, RuntimeError):
        return None
    return candidate if is_within(resolved_root, candidate) else None


def content_type(path: Path) -> str:
    return MIME_TYPES.get(path.suffix.lower(), DEFAULT_MIME)


def inject_livereload(data: bytes) -> bytes:
    """Insert the reload script before the last `</body>` (or append it)."""
    matches = list(re.finditer(rb"</body\s*>", data, re.IGNORECASE))
    snippet = LIVERELOAD_SNIPPET.encode("utf-8")
    if not matches:
        return data + snippet
    position = matches[-1].start()
    return data[:position] + snippet + data[position:]


class ReloadHub:
    """A generation counter that wakes every waiting event stream after a rebuild."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._generation = 0

    @property
    def generation(self) -> int:
        with self._condition:
            return self._generation

    def notify(self) -> int:
        with self._condition:
            self._generation += 1
            self._condition.notify_all()
            return self._generation

    def wait(self, seen: int, timeout: float) -> int:
        with self._condition:
            self._condition.wait_for(lambda: self._generation != seen, timeout)
            return self._generation


def stream_events(
    write: Callable[[str], None],
    hub: ReloadHub,
    stop: threading.Event,
    keepalive: float = 15.0,
    poll: float = 0.5,
) -> None:
    """Server-sent events: `hello` on connect, `reload` per rebuild, comments as keep-alive."""
    generation = hub.generation
    write(f"retry: 1000\n\nevent: hello\ndata: {generation}\n\n")
    idle = 0.0
    while not stop.is_set():
        current = hub.wait(generation, poll)
        if current != generation:
            generation = current
            write(f"event: reload\ndata: {generation}\n\n")
            idle = 0.0
            continue
        idle += poll
        if idle >= keepalive:
            write(": keepalive\n\n")
            idle = 0.0


class PresentationRequestHandler(http.server.BaseHTTPRequestHandler):
    """Read-only static file handler: no directory listing, no traversal, no caching."""

    server_version = "wfc-presentations"
    sys_version = ""

    def do_GET(self) -> None:
        self._respond(send_body=True)

    def do_HEAD(self) -> None:
        self._respond(send_body=False)

    def log_message(self, format: str, *args: object) -> None:
        if getattr(self.server, "verbose", False):
            sys.stderr.write(f"presentations: {self.address_string()} {format % args}\n")

    def _respond(self, send_body: bool) -> None:
        server: PresentationServer = self.server  # type: ignore[assignment]
        if not self.path.startswith("/"):
            self.send_error(400, "bad request path")
            return
        # Not urlsplit: it would read a leading "//" as a host and drop the path.
        request_path = self.path.split("?", 1)[0].split("#", 1)[0]
        if request_path == LIVERELOAD_PATH and server.hub is not None:
            self._stream(server)
            return
        if request_path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        segments = split_request_path(request_path)
        target = resolve_request_path(server.root, request_path)
        if segments is None or target is None:
            self.send_error(404, "not found")
            return
        if target.is_dir():
            if not request_path.endswith("/"):
                location = "/" + "/".join(quote(segment) for segment in segments) + "/"
                self.send_response(301)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            target = resolve_request_path(server.root, request_path.rstrip("/") + "/index.html")
        if target is None or not target.is_file():
            self.send_error(404, "not found")
            return
        try:
            data = target.read_bytes()
        except OSError:
            self.send_error(404, "not found")
            return
        mime = content_type(target)
        if server.hub is not None and mime.startswith("text/html") and "reveal.js" not in segments:
            data = inject_livereload(data)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if send_body:
            self.wfile.write(data)

    def _stream(self, server: PresentationServer) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        def write(text: str) -> None:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()

        try:
            assert server.hub is not None
            stream_events(write, server.hub, server.stop_event)
        except OSError:
            pass


class PresentationServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        root: Path,
        hub: ReloadHub | None = None,
        verbose: bool = False,
    ) -> None:
        self.root = root
        self.hub = hub
        self.verbose = verbose
        self.stop_event = threading.Event()
        super().__init__(address, PresentationRequestHandler)

    def shutdown(self) -> None:
        self.stop_event.set()
        super().shutdown()

    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}/"


def make_server(
    root: Path, host: str, port: int, hub: ReloadHub | None = None, verbose: bool = False
) -> PresentationServer:
    try:
        return PresentationServer((host, port), root, hub, verbose)
    except OSError as exc:
        raise ToolError(
            f"cannot listen on {host}:{port}: {exc}; choose another port with --port"
        ) from exc


# --------------------------------------------------------------------------------------
# Change detection (`watch`)
# --------------------------------------------------------------------------------------

Snapshot = dict[str, "tuple[int, int]"]
IGNORED_FILE_SUFFIXES = (".swp", ".swx", ".tmp", "~", ".pyc")


@dataclass(frozen=True)
class RebuildScope:
    everything: bool = False
    slugs: frozenset[str] = frozenset()

    @property
    def empty(self) -> bool:
        return not self.everything and not self.slugs


def take_snapshot(project: Project) -> Snapshot:
    """Modification time and size of every watched file, keyed by repository-relative path."""
    snapshot: Snapshot = {}
    roots = [project.presentations]
    for base in roots:
        for directory, subdirectories, names in os.walk(base):
            subdirectories[:] = sorted(
                name
                for name in subdirectories
                if not name.startswith(".") and name != "__pycache__"
            )
            for name in sorted(names):
                if name.startswith(".") or name.endswith(IGNORED_FILE_SUFFIXES):
                    continue
                record_file(snapshot, project, Path(directory) / name)
    record_file(snapshot, project, project.tool)
    return snapshot


def record_file(snapshot: Snapshot, project: Project, path: Path) -> None:
    try:
        stat = path.stat()
    except OSError:
        return
    key = path.relative_to(project.root).as_posix()
    snapshot[key] = (stat.st_mtime_ns, stat.st_size)


def diff_snapshots(old: Snapshot, new: Snapshot) -> set[str]:
    """Paths added, removed or modified between two snapshots."""
    return {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)}


def rebuild_scope(project: Project, changed: Iterable[str]) -> RebuildScope:
    """Map changed repository-relative paths to what must be rebuilt.

    A change below `shared/` or `vendor/` (or in the tool itself) rebuilds everything, a change
    below one presentation directory rebuilds that presentation (the overview is always
    regenerated), everything else (README, Gemfile, `_`-prefixed directories) is ignored.
    """
    tool = project.tool.relative_to(project.root).as_posix()
    base = project.presentations.relative_to(project.root).parts
    slugs = set()
    for relative in sorted(changed):
        if relative == tool:
            return RebuildScope(everything=True)
        parts = Path(relative).parts
        if parts[: len(base)] != base:
            continue
        rest = parts[len(base) :]
        if len(rest) < 2:
            continue
        if rest[0] in RESERVED_NAMES:
            return RebuildScope(everything=True)
        if is_presentation_name(rest[0]):
            slugs.add(rest[0])
    return RebuildScope(slugs=frozenset(slugs))


def apply_scope(
    project: Project,
    out: Path,
    scope: RebuildScope,
    *,
    render: Renderer = render_with_asciidoctor,
    verify: Callable[[Project], None] | None = verify_environment,
) -> None:
    """Rebuild exactly what `scope` names (and always the overview)."""
    if scope.everything:
        build(project, out, None, render=render, verify=verify)
        return
    present = {presentation.slug for presentation in discover(project.presentations)}
    for slug in sorted(scope.slugs - present):
        remove_tree(out / slug)
        say(f"removed '{slug}' (its source no longer exists)")
    build(
        project,
        out,
        sorted(scope.slugs & present),
        render=render,
        verify=verify,
        refresh_runtime=False,
    )


def watch_loop(
    project: Project,
    rebuild: Callable[[RebuildScope], None],
    stop: threading.Event,
    interval: float,
    on_success: Callable[[], None] | None = None,
) -> None:
    """Poll modification times; rebuild affected presentations; survive build errors."""
    snapshot = take_snapshot(project)
    while not stop.wait(interval):
        current = take_snapshot(project)
        if current == snapshot:
            continue
        while True:  # let a burst of editor writes settle before building
            if stop.wait(interval):
                return
            later = take_snapshot(project)
            settled = later == current
            current = later
            if settled:
                break
        scope = rebuild_scope(project, diff_snapshots(snapshot, current))
        snapshot = current
        if scope.empty:
            continue
        target = "everything" if scope.everything else ", ".join(sorted(scope.slugs))
        say(f"change detected; rebuilding {target}")
        try:
            rebuild(scope)
        except (ToolError, OSError) as exc:
            say(f"build FAILED (watching continues; no reload):\n{indent(str(exc))}")
            continue
        say("rebuild done")
        if on_success is not None:
            on_success()


# --------------------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------------------


def clean(project: Project, out: Path) -> bool:
    """Remove an output directory created by this tool; refuse every other path."""
    default = project.resolve_out(None)
    if out.is_symlink():
        raise ToolError(f"refusing to clean {project.display(out)}: it is a symlink")
    if not out.exists():
        say(f"nothing to clean: {project.display(out)} does not exist")
        return False
    if not out.is_dir():
        raise ToolError(f"refusing to clean {project.display(out)}: it is not a directory")
    resolved = out.resolve()
    protected = (project.root.resolve(), project.presentations.resolve())
    if any(is_within(resolved, path) for path in protected):
        raise ToolError(
            f"refusing to clean {project.display(out)}: it contains the repository or its sources"
        )
    if out != default and not (out / OUTPUT_MARKER).is_file():
        raise ToolError(
            f"refusing to clean {project.display(out)}: it is not the default output "
            f"directory ({project.display(default)}) and has no {OUTPUT_MARKER} file, so it was "
            "not created by this tool"
        )
    shutil.rmtree(out)
    say(f"removed {project.display(out)}")
    return True


def require_output(project: Project, out: Path) -> None:
    if not out.is_dir():
        raise ToolError(
            f"output directory {project.display(out)} does not exist; build it first with "
            "`make presentations` (or `python3 scripts/wfc_presentations.py build`)"
        )


def run_check(project: Project, out: Path | None, allow_list: Path | None) -> int:
    allow = read_allow_list(allow_list)
    with tempfile.TemporaryDirectory(prefix="wfc-presentations-") as scratch:
        target = out if out is not None else Path(scratch) / "out"
        presentations = discover(project.presentations)
        if not presentations:
            raise ToolError("no presentations found under docs/presentations")
        build(project, target)
        problems = check_output(project, target, presentations, allow)
    if problems:
        print("presentations: check FAILED:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    say(
        f"check passed: {len(presentations)} presentation(s) and the overview are present, "
        "all local references resolve, no external reference"
    )
    return 0


def run_serve(project: Project, out: Path, host: str, port: int) -> int:
    require_output(project, out)
    server = make_server(out, host, port)
    say(f"serving {project.display(out)} at {server.url()} (Ctrl-C stops)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def make_rebuild(project: Project, out: Path) -> Callable[[RebuildScope], None]:
    def rebuild(scope: RebuildScope) -> None:
        # The toolchain was verified at start-up; only the vendored and shared inputs can change.
        apply_scope(project, out, scope, verify=verify_inputs)

    return rebuild


def initial_build(project: Project, out: Path) -> None:
    verify_environment(project)
    try:
        build(project, out, None, verify=None)
    except ToolError as exc:
        say(f"initial build FAILED (continuing; fix the source and save):\n{indent(str(exc))}")


def run_watch(project: Project, out: Path, interval: float) -> int:
    initial_build(project, out)
    say(f"watching docs/presentations and the tool every {interval:g}s (Ctrl-C stops)")
    try:
        watch_loop(project, make_rebuild(project, out), threading.Event(), interval)
    except KeyboardInterrupt:
        pass
    return 0


def run_dev(project: Project, out: Path, host: str, port: int, interval: float) -> int:
    initial_build(project, out)
    hub = ReloadHub()
    server = make_server(out, host, port, hub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    say(f"serving {project.display(out)} at {server.url()} with live reload (Ctrl-C stops)")
    stop = threading.Event()
    try:
        watch_loop(project, make_rebuild(project, out), stop, interval, on_success=hub.notify)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.shutdown()
        server.server_close()
    return 0


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------


def positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return value


def port_number(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a port number: {text}") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("must be between 0 and 65535")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def common(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--out",
            metavar="DIR",
            help="output directory, relative to the repository root (default: build/presentations)",
        )

    def network(command: argparse.ArgumentParser) -> None:
        command.add_argument("--host", default="127.0.0.1", help="address to listen on")
        command.add_argument("--port", type=port_number, default=8000, help="port (default 8000)")

    def interval(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--interval",
            type=positive_float,
            default=0.5,
            metavar="SECONDS",
            help="polling interval for file changes (default 0.5)",
        )

    build_command = commands.add_parser("build", help="render presentations and the overview")
    common(build_command)
    build_command.add_argument(
        "slugs", nargs="*", metavar="SLUG", help="presentations to build (default: all)"
    )

    check_command = commands.add_parser(
        "check", help="build and verify: offline, complete, all local references resolve"
    )
    common(check_command)
    check_command.add_argument(
        "--allow-list",
        type=Path,
        metavar="FILE",
        help="file of external <a href> targets that are allowed (one per line; default none)",
    )

    serve_command = commands.add_parser("serve", help="serve the output directory over HTTP")
    common(serve_command)
    network(serve_command)

    watch_command = commands.add_parser("watch", help="rebuild affected presentations on change")
    common(watch_command)
    interval(watch_command)

    dev_command = commands.add_parser("dev", help="build, serve and watch with live reload")
    common(dev_command)
    network(dev_command)
    interval(dev_command)

    clean_command = commands.add_parser("clean", help="remove the output directory")
    common(clean_command)
    return parser


def dispatch(arguments: argparse.Namespace, project: Project) -> int:
    out = project.resolve_out(arguments.out)
    command = arguments.command
    if command == "build":
        build(project, out, arguments.slugs or None)
        return 0
    if command == "check":
        return run_check(project, None if arguments.out is None else out, arguments.allow_list)
    if command == "serve":
        return run_serve(project, out, arguments.host, arguments.port)
    if command == "watch":
        return run_watch(project, out, arguments.interval)
    if command == "dev":
        return run_dev(project, out, arguments.host, arguments.port, arguments.interval)
    clean(project, out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        return dispatch(arguments, Project())
    except ToolError as exc:
        print(f"presentations: error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
