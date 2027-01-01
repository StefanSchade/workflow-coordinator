#!/usr/bin/env python3
"""Render an AsciiDoc document set with PlantUML diagrams into one PDF.

Documentation tooling only: Python standard library, never imported by or packaged
into the WFC product and never a prerequisite of a gate. The sources are not
touched. The script

1. copies the directory of the source index into a work directory under `build/`;
2. replaces every `[source,plantuml]` listing block of every `.adoc` file in the
   copy by an `image::` macro and writes the block's text to the diagram directory;
3. renders those diagrams with `plantuml` (PNG by default, `--format svg` on request);
4. writes one master document into the copy and renders it with `asciidoctor-pdf`.

The master document follows the reading order of the index:

* an index that contains `include::` directives is already an assembly (the
  Technical Model); the master includes it unchanged;
* an index without includes is a package README (the AR-1 draft); the master
  includes the README as the document header and then every document the README
  links to in the same directory, in the order of its first link, one section level
  down. In that mode each document's explicit anchors are prefixed with
  `doc-<stem>.` in the copy and links between the included documents are rewritten
  to internal cross-references, so the combined PDF has no duplicate ID.

Tools: `asciidoctor-pdf` always; `plantuml`, `java` (`$JAVA_HOME/bin/java` when
`JAVA_HOME` is set, as the Debian `plantuml` launcher does) and `dot` when the
source holds at least one PlantUML block. A missing tool, a malformed block, a
failing diagram or a failing PDF render ends the run with exit status 1 and one
line naming the cause (for a diagram: the source file, line and block number); a
failing PDF render first passes the diagnostics of `asciidoctor-pdf` through.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BUILD_ROOT = ROOT / "build"
PREFIX = "model-pdf"
MASTER_NAME = "_pdf_master.adoc"
FORMATS = ("png", "svg")
# PNG only: at PlantUML's default resolution a wide diagram is blurred once it is
# scaled down to the page width. Written directly after the `@start...` line,
# before any `skinparam dpi` of the diagram itself.
PNG_DPI_LINE = "skinparam dpi 150"

PLANTUML_ATTRIBUTES = re.compile(r"^\[source,\s*plantuml\s*(,[^\]]*)?\]\s*$")
VERBATIM_DELIMITER = re.compile(r"^(-{4,}|\.{4,}|/{4,}|\+{4,})\s*$")
LISTING_DELIMITER = re.compile(r"^(-{4,}|\.{4,})\s*$")
BLOCK_TITLE = re.compile(r"^\.[^.\s]")
INCLUDE_DIRECTIVE = re.compile(r"^include::[^\[]+\[[^\]]*\]\s*$")
LOCAL_LINK = re.compile(r"(?<![\w\\])link:([\w.-]+)\.adoc(?=[#\[])")
ANCHOR = re.compile(r"(?<!\\)\[\[([A-Za-z_:][\w:.-]*)")
SHORT_XREF = re.compile(r"(?<!\\)<<([A-Za-z_:][\w:.-]*)(?=,|>>)")
INTER_DOCUMENT = re.compile(r"(?<![\w\\])(?:link|xref):([\w.-]+)\.adoc(?:#([\w:.-]*))?\[")
LOCAL_FRAGMENT = re.compile(
    r"(?<![\w\\])(?:link:#|xref:)(?![\w.-]*\.adoc[#\[])([A-Za-z_:][\w:.-]*)\["
)

Runner = Callable[..., subprocess.CompletedProcess]
Which = Callable[[str], "str | None"]


class RenderError(Exception):
    """A failure reported as one line; the run stops with exit status 1."""


@dataclass(frozen=True)
class Diagram:
    """One PlantUML block: where it came from and what it renders to."""

    document: Path  # relative to the copied source directory
    line: int  # 1-based line of the `[source,plantuml]` attribute line
    number: int  # 1-based position among the document's PlantUML blocks
    name: str  # file stem in the diagram directory
    text: str  # the block content, without delimiters


# ------------------------------------------------------------------ pure text logic


def verbatim_mask(lines: Sequence[str]) -> list[bool]:
    """True for each line that is a delimiter or the content of a verbatim block.

    Listing, literal, comment and passthrough blocks are verbatim: nothing inside
    them is an attribute line, an anchor or a cross-reference. A block closes only
    at a line identical to its opening delimiter.
    """

    mask = []
    opened: str | None = None
    for line in lines:
        stripped = line.rstrip()
        if opened is not None:
            mask.append(True)
            if stripped == opened:
                opened = None
        elif VERBATIM_DELIMITER.match(stripped):
            mask.append(True)
            opened = stripped
        else:
            mask.append(False)
    return mask


def diagram_stem(document: Path) -> str:
    """A file-name stem for a document's diagrams: its relative path without `.adoc`."""

    parts = list(document.with_suffix("").parts)
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", "__".join(parts))


def image_macro(name: str, image_format: str) -> str:
    return f"image::{name}.{image_format}[{name},fit=scale-down]"


def extract_diagrams(
    text: str, document: Path, image_format: str = "png", shown: str | None = None
) -> tuple[str, list[Diagram]]:
    """Replace each `[source,plantuml]` block by an image macro; return text and blocks.

    Lines between the attribute line and the opening delimiter may be block
    titles; they are kept before the macro so the image carries the caption.
    `shown` names the source file in error messages (default: `document`).
    """

    lines = text.splitlines(keepends=True)
    mask = verbatim_mask(lines)
    stem = diagram_stem(document)
    output: list[str] = []
    diagrams: list[Diagram] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if mask[index] or not PLANTUML_ATTRIBUTES.match(line.rstrip()):
            output.append(line)
            index += 1
            continue
        start = index
        number = len(diagrams) + 1
        where = f"{shown or document}:{start + 1} (PlantUML block {number})"
        index += 1
        titles = []
        while index < len(lines) and BLOCK_TITLE.match(lines[index]):
            titles.append(lines[index])
            index += 1
        if index >= len(lines) or not LISTING_DELIMITER.match(lines[index].rstrip()):
            raise RenderError(f"{where}: no ---- or .... delimiter after [source,plantuml]")
        delimiter = lines[index].rstrip()
        index += 1
        body_start = index
        while index < len(lines) and lines[index].rstrip() != delimiter:
            index += 1
        if index >= len(lines):
            raise RenderError(f"{where}: the block is not closed by {delimiter}")
        body = "".join(lines[body_start:index])
        index += 1
        if not any(item.lstrip().startswith("@start") for item in body.splitlines()):
            raise RenderError(f"{where}: the block has no @start... line")
        name = f"{stem}-{number:02d}"
        diagrams.append(Diagram(document, start + 1, number, name, body))
        output.extend(titles)
        output.append(image_macro(name, image_format) + "\n")
    return "".join(output), diagrams


def plantuml_source(diagram: Diagram, image_format: str) -> str:
    """The `.puml` text written for a diagram; PNG gets the resolution line."""

    lines = diagram.text.splitlines()
    if image_format == "png":
        for position, line in enumerate(lines):
            if line.lstrip().startswith("@start"):
                lines.insert(position + 1, PNG_DPI_LINE)
                break
    return "\n".join(lines) + "\n"


def has_includes(text: str) -> bool:
    lines = text.splitlines()
    mask = verbatim_mask(lines)
    return any(not hidden and INCLUDE_DIRECTIVE.match(line) for line, hidden in zip(lines, mask))


def linked_documents(text: str, index_name: str, exists: Callable[[str], bool]) -> list[str]:
    """Local `.adoc` documents the index links to, in the order of their first link."""

    lines = text.splitlines()
    mask = verbatim_mask(lines)
    found: list[str] = []
    for line, hidden in zip(lines, mask):
        if hidden:
            continue
        for match in LOCAL_LINK.finditer(line):
            name = match.group(1) + ".adoc"
            if name != index_name and name not in found and exists(name):
                found.append(name)
    return found


def document_anchor(name: str) -> str:
    """The anchor that stands for a whole included document."""

    return "doc-" + re.sub(r"[^a-z0-9]+", "-", Path(name).stem.lower()).strip("-")


def scoped(document: str, anchor: str) -> str:
    """A document's anchor ID in the assembly.

    The separator is `.`: a `--` would be turned into an em dash inside an
    `xref:` target by the replacements substitution, and `__` can start italics.
    """

    return f"{document_anchor(document)}.{anchor}"


def namespace_ids(text: str, name: str, included: Iterable[str], header: bool = False) -> str:
    """Prefix a document's anchors and retarget links between included documents.

    Outside verbatim blocks: `[[id` becomes `[[doc-<stem>.id`, `<<id` and `xref:id[`
    become references to the prefixed ID, and `link:`/`xref:` to another included
    document (with or without `#id`) become `xref:` to that document's anchor.
    Links to files that are not included are left alone. The document's own anchor
    is placed before its title, or -- for the header document -- after the header.
    """

    own = document_anchor(name)
    included = set(included)

    def retarget(match: re.Match) -> str:
        file = match.group(1) + ".adoc"
        if file not in included:
            return match.group(0)
        fragment = match.group(2)
        anchor = scoped(file, fragment) if fragment else document_anchor(file)
        return f"xref:{anchor}["

    lines = text.splitlines(keepends=True)
    mask = verbatim_mask(lines)
    output: list[str] = []
    titled = False
    in_header = False
    for line, hidden in zip(lines, mask):
        if hidden:
            output.append(line)
            continue
        if not titled and line.startswith("= "):
            titled = True
            if header:
                in_header = True
            else:
                output.append(f"[[{own}]]\n")
            output.append(line)
            continue
        if in_header and not line.strip():
            in_header = False
            output.append(line)
            output.append(f"[[{own}]]\n")
            continue
        line = ANCHOR.sub(lambda m: f"[[{scoped(name, m.group(1))}", line)
        line = SHORT_XREF.sub(lambda m: f"<<{scoped(name, m.group(1))}", line)
        line = LOCAL_FRAGMENT.sub(lambda m: f"xref:{scoped(name, m.group(1))}[", line)
        line = INTER_DOCUMENT.sub(retarget, line)
        output.append(line)
    return "".join(output)


def master_document(directory: Path, index_name: str, documents: Sequence[str]) -> str:
    """The master: the index as the header, then each document one level down.

    Targets are absolute: `asciidoctor-pdf` resolves the master's own includes
    against its base directory (the build root), not against the master's directory.
    """

    lines = [f"include::{(directory / index_name).as_posix()}[]\n"]
    for name in documents:
        lines.append("\n")
        lines.append(f"include::{(directory / name).as_posix()}[leveloffset=+1]\n")
    return "".join(lines)


# ---------------------------------------------------------------------- effects


def find_tools(
    need_diagrams: bool, which: Which = shutil.which, environ: Mapping[str, str] = os.environ
) -> dict[str, str]:
    """Resolve the host tools; raise for the first one that is missing."""

    tools = {}
    wanted = ["asciidoctor-pdf"] + (["plantuml", "java", "dot"] if need_diagrams else [])
    for tool in wanted:
        found = None
        if tool == "java" and environ.get("JAVA_HOME"):
            candidate = Path(environ["JAVA_HOME"]) / "bin" / "java"
            found = which(str(candidate))
        if found is None:
            found = which(tool)
        if found is None:
            reason = "" if tool == "asciidoctor-pdf" else " (needed for PlantUML diagrams)"
            raise RenderError(f"{tool} is not installed{reason}")
        tools[tool] = found
    return tools


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _shown(path: Path) -> str:
    """A path for a message: relative to the working directory when inside it."""

    return os.path.relpath(path) if _inside(path, Path.cwd()) else str(path)


def check_layout(source: Path, output: Path, diagrams: Path, work: Path, build_root: Path) -> None:
    """Refuse any layout in which rendering could write into the sources."""

    source_directory = source.parent
    if not source.is_file():
        raise RenderError(f"source {source} is not a file")
    if output.suffix != ".pdf":
        raise RenderError(f"--output {output} does not end in .pdf")
    for label, path in (("--output", output), ("--diagrams", diagrams), ("--work", work)):
        if not _inside(path, build_root) or path == build_root:
            raise RenderError(f"{label} {path} is not inside the build root {build_root}")
    if _inside(source_directory, build_root) or _inside(build_root, source_directory):
        raise RenderError(f"the build root {build_root} and the source {source_directory} overlap")
    if _inside(diagrams, work) or _inside(work, diagrams):
        raise RenderError(f"--diagrams {diagrams} and --work {work} overlap")
    if _inside(output, work) or _inside(output, diagrams):
        raise RenderError(f"--output {output} lies inside --work or --diagrams")


def prepare_copy(
    source: Path, work: Path, diagrams_dir: Path, image_format: str
) -> tuple[Path, list[Diagram], int]:
    """Copy the source directory, extract diagrams, write the master; no tool runs.

    Returns the master, the diagrams and the number of linked documents (0 when the
    index is an include-based assembly).
    """

    for directory in (work, diagrams_dir):
        if directory.exists():
            shutil.rmtree(directory)
    shutil.copytree(source.parent, work)
    diagrams_dir.mkdir(parents=True)

    diagrams: list[Diagram] = []
    for path in sorted(work.rglob("*.adoc")):
        relative = path.relative_to(work)
        text, found = extract_diagrams(
            path.read_text(encoding="utf-8"),
            relative,
            image_format,
            shown=_shown(source.parent / relative),
        )
        if found:
            path.write_text(text, encoding="utf-8")
            diagrams.extend(found)
    for diagram in diagrams:
        (diagrams_dir / f"{diagram.name}.puml").write_text(
            plantuml_source(diagram, image_format), encoding="utf-8"
        )

    index_name = source.name
    index_text = (work / index_name).read_text(encoding="utf-8")
    if has_includes(index_text):
        documents: list[str] = []
    else:
        documents = linked_documents(index_text, index_name, lambda n: (work / n).is_file())
        if not documents:
            raise RenderError(f"{source} neither includes nor links any local .adoc document")
        included = [index_name, *documents]
        for name in included:
            path = work / name
            path.write_text(
                namespace_ids(
                    path.read_text(encoding="utf-8"), name, included, header=name == index_name
                ),
                encoding="utf-8",
            )
    master = work / MASTER_NAME
    master.write_text(master_document(work, index_name, documents), encoding="utf-8")
    return master, diagrams, len(documents)


def _one_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no diagnostic output"


def render_diagrams(
    diagrams: Sequence[Diagram],
    directory: Path,
    source_directory: Path,
    image_format: str,
    tools: Mapping[str, str],
    run: Runner = subprocess.run,
) -> None:
    """Render every diagram in one PlantUML process; on failure find the first bad one."""

    if not diagrams:
        return
    base = [tools["plantuml"], f"-t{image_format}", "-charset", "UTF-8"]
    names = [f"{diagram.name}.puml" for diagram in diagrams]
    result = run([*base, *names], cwd=directory, capture_output=True, text=True, check=False)
    if result.returncode == 0:
        missing = [d for d in diagrams if not (directory / f"{d.name}.{image_format}").is_file()]
        if not missing:
            return
        failing = missing[0]
        detail = f"no {failing.name}.{image_format} was written"
    else:
        failing, detail = None, _one_line(result.stderr + result.stdout)
        for diagram in diagrams:
            single = run(
                [*base, f"{diagram.name}.puml"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
            if single.returncode != 0:
                failing, detail = diagram, _one_line(single.stderr + single.stdout)
                break
        if failing is None:
            raise RenderError(f"PlantUML failed, but no single diagram fails alone: {detail}")
    raise RenderError(
        f"PlantUML failed for {_shown(source_directory / failing.document)}:{failing.line} "
        f"(PlantUML block {failing.number}, {failing.name}.puml): {detail}"
    )


def render_pdf(
    master: Path,
    output: Path,
    diagrams_dir: Path,
    build_root: Path,
    tools: Mapping[str, str],
    run: Runner = subprocess.run,
) -> None:
    """Render the master; any warning (a missing image among them) is a failure.

    `asciidoctor-pdf` writes the PDF even when the failure level is reached; such a
    PDF is removed, so a PDF under the output path is always a successful one.
    """

    command = [
        tools["asciidoctor-pdf"],
        "--safe-mode=safe",
        "--base-dir",
        str(build_root),
        "--failure-level=WARN",
        "-a",
        "doctype=book",
        "-a",
        "toc",
        "-a",
        "toclevels=2",
        "-a",
        f"imagesdir={diagrams_dir}",
        "-o",
        str(output),
        str(master),
    ]
    result = run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output.is_file():
        output.unlink(missing_ok=True)
        sys.stderr.write(result.stderr)
        raise RenderError(f"asciidoctor-pdf failed: {_one_line(result.stderr + result.stdout)}")


def build(
    source: Path,
    output: Path,
    diagrams_dir: Path,
    work: Path,
    build_root: Path,
    image_format: str = "png",
    which: Which = shutil.which,
    run: Runner = subprocess.run,
    environ: Mapping[str, str] = os.environ,
) -> str:
    """Produce the PDF and return the success line; raise `RenderError` on failure."""

    source, output, diagrams_dir, work, build_root = (
        path.resolve() for path in (source, output, diagrams_dir, work, build_root)
    )
    check_layout(source, output, diagrams_dir, work, build_root)
    # An earlier PDF goes first, so after a failed run no PDF looks current.
    output.unlink(missing_ok=True)
    tools = find_tools(False, which, environ)
    master, diagrams, documents = prepare_copy(source, work, diagrams_dir, image_format)
    if diagrams:
        tools = find_tools(True, which, environ)
    render_diagrams(diagrams, diagrams_dir, source.parent, image_format, tools, run)
    output.parent.mkdir(parents=True, exist_ok=True)
    render_pdf(master, output, diagrams_dir, build_root, tools, run)
    assembly = f"{source.name} and {documents} linked document(s)" if documents else source.name
    return f"wrote {_shown(output)} from {assembly}, {len(diagrams)} PlantUML diagram(s)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", type=Path, help="the index: an include-based index or a README")
    parser.add_argument("--output", type=Path, required=True, help="the PDF, under the build root")
    parser.add_argument(
        "--diagrams", type=Path, required=True, help="directory for .puml and rendered images"
    )
    parser.add_argument(
        "--work",
        type=Path,
        help="directory for the build copy (default: <output without .pdf>-source)",
    )
    parser.add_argument(
        "--build-root",
        type=Path,
        default=DEFAULT_BUILD_ROOT,
        help="every generated path must lie inside it (default: the repository's build/)",
    )
    parser.add_argument("--format", choices=FORMATS, default="png", help="diagram image format")
    return parser


def main(
    argv: Sequence[str] | None = None,
    which: Which = shutil.which,
    run: Runner = subprocess.run,
    environ: Mapping[str, str] = os.environ,
) -> int:
    arguments = build_parser().parse_args(argv)
    work = arguments.work or arguments.output.with_name(arguments.output.stem + "-source")
    try:
        message = build(
            arguments.source,
            arguments.output,
            arguments.diagrams,
            work,
            arguments.build_root,
            arguments.format,
            which,
            run,
            environ,
        )
    except RenderError as error:
        print(f"{PREFIX}: FAIL: {error}", file=sys.stderr)
        return 1
    print(f"{PREFIX}: {message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
