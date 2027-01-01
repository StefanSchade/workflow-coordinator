"""Pure-Python tests of the PDF tooling (`scripts/wfc_model_pdf.py`).

They need neither `plantuml`, `java`, `dot` nor `asciidoctor-pdf`: tool discovery is a
stub `which` and every process is a fake `run` that records its command and writes the
file the real tool would write. Fixtures are small documents built in the test.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "wfc_model_pdf.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("wfc_model_pdf_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()

DIAGRAM = "@startuml\nA -> B : call\n@enduml\n"
DOCUMENT = (
    "= Doc\n\nText.\n\n.Figure one\n[source,plantuml]\n----\n"
    + DIAGRAM
    + "----\n\n[source,python]\n----\nprint(1)\n----\n"
)
ALL_TOOLS = {
    "asciidoctor-pdf": "/t/asciidoctor-pdf",
    "plantuml": "/t/plantuml",
    "java": "/t/java",
    "dot": "/t/dot",
}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def which_of(tools: dict[str, str]):
    return lambda name: tools.get(name)


class FakeRun:
    """Records commands; writes the images and the PDF the real tools would write."""

    def __init__(self, fail_plantuml: set[str] | None = None, fail_pdf: bool = False):
        self.commands: list[list[str]] = []
        self.fail_plantuml = fail_plantuml or set()
        self.fail_pdf = fail_pdf

    def __call__(self, command, **kwargs):
        self.commands.append(list(command))
        if command[0].endswith("plantuml"):
            image_format = command[1][2:]
            names = [item for item in command[4:] if item.endswith(".puml")]
            bad = [name for name in names if name in self.fail_plantuml]
            if bad:
                return subprocess.CompletedProcess(command, 200, "", f"Error line 2 in {bad[0]}")
            for name in names:
                Path(kwargs["cwd"], name).with_suffix("." + image_format).write_text("img")
            return subprocess.CompletedProcess(command, 0, "", "")
        # Like asciidoctor-pdf, the PDF is written even when the failure level is reached.
        Path(command[command.index("-o") + 1]).write_text("%PDF")
        if self.fail_pdf:
            return subprocess.CompletedProcess(command, 1, "", "asciidoctor: WARNING: bad\n")
        return subprocess.CompletedProcess(command, 0, "", "")


# --------------------------------------------------------------------- extraction


def test_a_plantuml_block_becomes_an_image_macro_and_a_diagram():
    text, diagrams = tool.extract_diagrams(DOCUMENT, Path("ch01/view.adoc"))

    assert "[source,plantuml]" not in text and "@startuml" not in text
    assert ".Figure one\nimage::ch01__view-01.png[ch01__view-01,fit=scale-down]\n" in text
    assert "[source,python]\n----\nprint(1)\n----\n" in text
    assert diagrams == [tool.Diagram(Path("ch01/view.adoc"), 6, 1, "ch01__view-01", DIAGRAM)]


def test_blocks_are_numbered_per_document_and_the_svg_format_is_named():
    source = DOCUMENT + "\n[source, plantuml]\n....\n" + DIAGRAM + "....\n"

    text, diagrams = tool.extract_diagrams(source, Path("d.adoc"), "svg")

    assert [d.name for d in diagrams] == ["d-01", "d-02"]
    assert [d.line for d in diagrams] == [6, 18]
    assert "image::d-02.svg[d-02,fit=scale-down]" in text


def test_a_plantuml_attribute_line_inside_a_verbatim_block_is_left_alone():
    source = "= D\n\n-----\n[source,plantuml]\n----\n@startuml\n@enduml\n----\n-----\n"

    text, diagrams = tool.extract_diagrams(source, Path("d.adoc"))

    assert (text, diagrams) == (source, [])


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("= D\n\n[source,plantuml]\n----\n@startuml\n", "not closed by ----"),
        ("= D\n\n[source,plantuml]\n@startuml\n", "no ---- or .... delimiter"),
        ("= D\n\n[source,plantuml]\n----\nA -> B\n----\n", "no @start"),
    ],
)
def test_a_malformed_block_names_the_file_line_and_block(source, reason):
    with pytest.raises(tool.RenderError) as error:
        tool.extract_diagrams(source, Path("sub/d.adoc"))

    assert str(error.value).startswith("sub/d.adoc:3 (PlantUML block 1): ")
    assert reason in str(error.value)


def test_the_png_source_gets_the_resolution_line_and_the_svg_source_does_not():
    diagram = tool.Diagram(Path("d.adoc"), 1, 1, "d-01", DIAGRAM)

    assert tool.plantuml_source(diagram, "png").splitlines()[:2] == [
        "@startuml",
        tool.PNG_DPI_LINE,
    ]
    assert tool.plantuml_source(diagram, "svg") == DIAGRAM


# ------------------------------------------------------------------- assembly


def test_an_index_with_include_directives_is_its_own_assembly():
    assert tool.has_includes("= I\n\ninclude::ch01/_chapter.adoc[leveloffset=+1]\n")
    assert not tool.has_includes("= I\n\n----\ninclude::x.adoc[]\n----\nlink:x.adoc[x]\n")


def test_linked_documents_follow_the_first_link_and_skip_what_is_not_a_local_document():
    index = (
        "= R\n\nlink:02-b.adoc[b], link:01-a.adoc#x[a] and link:README.adoc[self].\n"
        "link:../other/c.adoc[c], link:missing.adoc[m], link:02-b.adoc[again]\n"
        "----\nlink:03-c.adoc[in a listing]\n----\n"
    )
    present = {"01-a.adoc", "02-b.adoc", "03-c.adoc", "README.adoc"}

    assert tool.linked_documents(index, "README.adoc", present.__contains__) == [
        "02-b.adoc",
        "01-a.adoc",
    ]


def test_anchors_and_references_are_scoped_and_links_between_documents_become_xrefs():
    source = (
        "= Doc A\n:toc:\n\n[[intro]]\n== Intro\n\nSee <<intro>>, <<intro,here>>, "
        "xref:intro[there], link:02-b.adoc#views[B views], link:02-b.adoc[B], "
        "xref:02-b.adoc#views[B again] and link:review.adoc#x[review].\n"
        "\n----\n[[kept]] <<kept>> link:02-b.adoc[kept]\n----\n"
    )

    result = tool.namespace_ids(source, "01-a.adoc", ["README.adoc", "01-a.adoc", "02-b.adoc"])

    assert result.startswith("[[doc-01-a]]\n= Doc A\n")
    assert "[[doc-01-a.intro]]\n== Intro" in result
    assert "<<doc-01-a.intro>>, <<doc-01-a.intro,here>>, xref:doc-01-a.intro[there]" in result
    assert "xref:doc-02-b.views[B views], xref:doc-02-b[B], xref:doc-02-b.views[B again]" in result
    assert "link:review.adoc#x[review]" in result
    assert "----\n[[kept]] <<kept>> link:02-b.adoc[kept]\n----\n" in result
    # A `--` in an xref target would be replaced by an em dash and break the link.
    assert "--" not in result.replace("\n----\n", "\n")


def test_the_header_document_gets_its_anchor_after_the_header():
    source = "= README\n:toc:\n:toclevels: 2\n\nStatus:: draft\n"

    result = tool.namespace_ids(source, "README.adoc", ["README.adoc"], header=True)

    assert result == "= README\n:toc:\n:toclevels: 2\n\n[[doc-readme]]\nStatus:: draft\n"


def test_the_master_includes_the_index_as_header_and_each_document_one_level_down():
    master = tool.master_document(Path("/b/w"), "README.adoc", ["01-a.adoc", "02-b.adoc"])

    assert master == (
        "include::/b/w/README.adoc[]\n\n"
        "include::/b/w/01-a.adoc[leveloffset=+1]\n\n"
        "include::/b/w/02-b.adoc[leveloffset=+1]\n"
    )


# ---------------------------------------------------------------------- tools


def test_a_missing_pdf_renderer_is_named():
    with pytest.raises(tool.RenderError, match="^asciidoctor-pdf is not installed$"):
        tool.find_tools(False, which_of({}), {})


@pytest.mark.parametrize("missing", ["plantuml", "java", "dot"])
def test_a_missing_diagram_tool_is_named_only_when_diagrams_exist(missing):
    tools = {name: path for name, path in ALL_TOOLS.items() if name != missing}

    assert tool.find_tools(False, which_of(tools), {}) == {"asciidoctor-pdf": "/t/asciidoctor-pdf"}
    with pytest.raises(tool.RenderError, match=f"^{missing} is not installed \\(needed for"):
        tool.find_tools(True, which_of(tools), {})


def test_java_home_is_preferred_as_the_plantuml_launcher_does():
    tools = {**ALL_TOOLS, "/jdk/bin/java": "/jdk/bin/java"}

    found = tool.find_tools(True, which_of(tools), {"JAVA_HOME": "/jdk"})

    assert found["java"] == "/jdk/bin/java"


# -------------------------------------------------------------------- the run


def _package(tmp_path: Path) -> tuple[Path, Path]:
    tmp_path = tmp_path.resolve()
    source = tmp_path / "docs" / "pkg"
    write(source / "README.adoc", "= Pkg\n\nRead link:01-a.adoc[A] then link:02-b.adoc[B].\n")
    write(source / "01-a.adoc", DOCUMENT + "\n[[a-end]]\nSee link:02-b.adoc#b-top[B].\n")
    write(source / "02-b.adoc", "= B\n\n[[b-top]]\n== Top\n\n<<b-top>>\n")
    write(source / "review.adoc", "= not linked\n")
    return source, tmp_path / "build"


def _arguments(source: Path, build: Path, *extra: str) -> list[str]:
    return [
        str(source / "README.adoc"),
        "--output",
        str(build / "pdf" / "draft.pdf"),
        "--diagrams",
        str(build / "pdf" / "draft-diagrams"),
        "--build-root",
        str(build),
        *extra,
    ]


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {str(p.relative_to(directory)): p.read_bytes() for p in directory.rglob("*")}


def test_a_package_is_assembled_rendered_and_the_sources_stay_unchanged(tmp_path, capsys):
    source, build = _package(tmp_path)
    before = _snapshot(source)
    run = FakeRun()

    assert tool.main(_arguments(source, build), which_of(ALL_TOOLS), run, {}) == 0

    assert _snapshot(source) == before
    work = build / "pdf" / "draft-source"
    diagrams = build / "pdf" / "draft-diagrams"
    assert (work / "_pdf_master.adoc").read_text() == tool.master_document(
        work, "README.adoc", ["01-a.adoc", "02-b.adoc"]
    )
    copied = (work / "01-a.adoc").read_text()
    assert "image::01-a-01.png[" in copied and "xref:doc-02-b.b-top[B]" in copied
    assert sorted(p.name for p in diagrams.iterdir()) == ["01-a-01.png", "01-a-01.puml"]
    plantuml, pdf = run.commands
    assert plantuml == ["/t/plantuml", "-tpng", "-charset", "UTF-8", "01-a-01.puml"]
    assert pdf[0] == "/t/asciidoctor-pdf" and "--failure-level=WARN" in pdf
    assert f"imagesdir={diagrams}" in pdf and pdf[-1] == str(work / "_pdf_master.adoc")
    assert pdf[pdf.index("--base-dir") + 1] == str(build)
    assert (build / "pdf" / "draft.pdf").read_text() == "%PDF"
    out = capsys.readouterr().out
    assert out.startswith("model-pdf: wrote ") and out.rstrip().endswith(
        "from README.adoc and 2 linked document(s), 1 PlantUML diagram(s)"
    )


def test_an_include_based_index_is_rendered_without_rewriting_and_without_plantuml(tmp_path):
    tmp_path = tmp_path.resolve()
    source = tmp_path / "docs" / "model"
    write(source / "index.adoc", "= Model\n\ninclude::ch01/_chapter.adoc[leveloffset=+1]\n")
    write(source / "ch01" / "_chapter.adoc", "== Chapter\n\n[[keep]]\nText <<keep>>.\n")
    build = tmp_path / "build"
    run = FakeRun()
    arguments = [
        str(source / "index.adoc"),
        "--output",
        str(build / "model.pdf"),
        "--diagrams",
        str(build / "model-diagrams"),
        "--build-root",
        str(build),
    ]

    assert tool.main(arguments, which_of({"asciidoctor-pdf": "/t/a"}), run, {}) == 0

    work = build / "model-source"
    assert (
        work / "ch01" / "_chapter.adoc"
    ).read_text() == "== Chapter\n\n[[keep]]\nText <<keep>>.\n"
    assert (work / "_pdf_master.adoc").read_text() == f"include::{work.as_posix()}/index.adoc[]\n"
    assert [command[0] for command in run.commands] == ["/t/a"]


def test_a_second_run_starts_from_a_clean_copy(tmp_path):
    source, build = _package(tmp_path)
    assert tool.main(_arguments(source, build), which_of(ALL_TOOLS), FakeRun(), {}) == 0
    stale = write(build / "pdf" / "draft-diagrams" / "stale.png", "old")

    assert tool.main(_arguments(source, build), which_of(ALL_TOOLS), FakeRun(), {}) == 0

    assert not stale.exists()


def test_a_failing_diagram_names_the_source_file_line_and_block(tmp_path, capsys):
    source, build = _package(tmp_path)
    write(source / "02-b.adoc", "= B\n\n[source,plantuml]\n----\n" + DIAGRAM + "----\n")
    run = FakeRun(fail_plantuml={"02-b-01.puml"})

    assert tool.main(_arguments(source, build), which_of(ALL_TOOLS), run, {}) == 1

    error = capsys.readouterr().err.strip()
    assert error.startswith(f"model-pdf: FAIL: PlantUML failed for {source / '02-b.adoc'}:3 ")
    assert "(PlantUML block 1, 02-b-01.puml): Error line 2 in 02-b-01.puml" in error
    assert "\n" not in error
    batch, first, second = run.commands[:3]
    assert batch[4:] == ["01-a-01.puml", "02-b-01.puml"] and second[4:] == ["02-b-01.puml"]
    assert not any(command[0] == "/t/asciidoctor-pdf" for command in run.commands)


def test_a_malformed_block_in_a_run_names_the_source_file(tmp_path, capsys):
    source, build = _package(tmp_path)
    write(source / "02-b.adoc", "= B\n\n[source,plantuml]\n----\n@startuml\n")
    run = FakeRun()

    assert tool.main(_arguments(source, build), which_of(ALL_TOOLS), run, {}) == 1

    assert capsys.readouterr().err.startswith(
        f"model-pdf: FAIL: {source / '02-b.adoc'}:3 (PlantUML block 1): "
    )
    assert run.commands == []


def test_a_missing_tool_fails_with_one_line_renders_nothing_and_drops_an_old_pdf(tmp_path, capsys):
    source, build = _package(tmp_path)
    old = write(build / "pdf" / "draft.pdf", "%PDF from an earlier run")
    tools = {name: path for name, path in ALL_TOOLS.items() if name != "plantuml"}
    run = FakeRun()

    assert tool.main(_arguments(source, build), which_of(tools), run, {}) == 1

    assert capsys.readouterr().err == (
        "model-pdf: FAIL: plantuml is not installed (needed for PlantUML diagrams)\n"
    )
    assert run.commands == [] and not old.exists()


def test_a_failing_pdf_render_fails_and_leaves_no_pdf(tmp_path, capsys):
    source, build = _package(tmp_path)

    assert (
        tool.main(_arguments(source, build), which_of(ALL_TOOLS), FakeRun(fail_pdf=True), {}) == 1
    )

    assert "model-pdf: FAIL: asciidoctor-pdf failed: asciidoctor: WARNING: bad" in (
        capsys.readouterr().err
    )
    assert not (build / "pdf" / "draft.pdf").exists()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda a, t: a.__setitem__(2, str(t / "elsewhere" / "x.pdf")), "is not inside the build"),
        (lambda a, t: a.__setitem__(2, str(t / "build" / "x.txt")), "does not end in .pdf"),
        (lambda a, t: a.__setitem__(6, str(t)), "overlap"),
    ],
    ids=["output-outside-build", "output-not-pdf", "build-root-holds-the-source"],
)
def test_a_layout_that_could_write_outside_build_is_refused(tmp_path, capsys, change, message):
    source, build = _package(tmp_path)
    arguments = _arguments(source, build)
    change(arguments, tmp_path)
    run = FakeRun()

    assert tool.main(arguments, which_of(ALL_TOOLS), run, {}) == 1

    assert message in capsys.readouterr().err
    assert run.commands == [] and not (tmp_path / "elsewhere").exists()
