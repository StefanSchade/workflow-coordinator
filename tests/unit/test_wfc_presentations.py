"""Pure-Python tests of the presentation tooling (`scripts/wfc_presentations.py`).

They need neither Ruby nor a network: rendering is replaced by a fake renderer, the server
is exercised on the loopback interface with an ephemeral port. One integration test builds
the real layout reference and is skipped when the Ruby toolchain is absent.
"""

from __future__ import annotations

import http.client
import importlib.util
import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest

import workflow_coordinator

ROOT =Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "wfc_presentations.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("wfc_presentations_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()

SVG_EMPTY = '<svg xmlns="http://www.w3.org/2000/svg"/>'


# --------------------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------------------


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path: Path):
    """A miniature repository: vendored runtime, shared theme, no presentations."""
    root = tmp_path / "repo"
    presentations = root / "docs" / "presentations"
    for name in tool.VENDOR_REQUIRED:
        write(presentations / "vendor" / "reveal.js" / name, f"/* {name} */\n")
    write(presentations / "vendor" / "reveal.js" / "LICENSE", "MIT\n")
    write(presentations / "vendor" / "reveal.js" / "VENDOR.adoc", "= Vendored\n")
    write(presentations / "vendor" / "reveal.js" / "plugin" / "highlight" / "monokai.css", "/**/")
    for name in tool.SHARED_REQUIRED:
        write(presentations / "shared" / name, "/* shared */\n")
    write(presentations / "shared" / "theme" / "wfc.css", '@import url("tokens.css");\n')
    write(presentations / "shared" / "theme" / "tokens.css", ":root { --a: 1; }\n")
    write(presentations / "shared" / "svg" / "arrow.svg", SVG_EMPTY)
    write(root / "scripts" / "wfc_presentations.py", "# the tool\n")
    return tool.Project(root)


def add_presentation(project, slug: str, title: str = "A title", header: str = "") -> Path:
    directory = project.presentations / slug
    source = write(directory / f"{slug}.adoc", f"= {title}\n{header}\n\n== Slide\n\nText\n")
    write(directory / "assets" / "pic.svg", "<svg/>")
    return source


def fake_render(project, presentation, destination: Path) -> None:
    calls = getattr(fake_render, "calls", None)
    if calls is not None:
        calls.append(presentation.slug)
    page = (
        "<!DOCTYPE html><html><head>"
        '<link rel="stylesheet" href="../reveal.js/dist/reveal.css">'
        '<link rel="stylesheet" href="../shared/theme/wfc.css">'
        f"</head><body><h1>{presentation.title}</h1>"
        '<img src="assets/pic.svg">'
        '<script src="../reveal.js/dist/reveal.js"></script></body></html>\n'
    )
    write(destination / "index.html", page)


@pytest.fixture
def recorded_renders():
    fake_render.calls = []
    yield fake_render.calls
    fake_render.calls = None


def built(project, tmp_path: Path, *slugs: str) -> Path:
    for slug in slugs:
        add_presentation(project, slug, f"Title {slug}")
    out = tmp_path / "out"
    tool.build(project, out, render=fake_render, verify=None)
    return out


# --------------------------------------------------------------------------------------
# Discovery, metadata, overview
# --------------------------------------------------------------------------------------


def test_read_header_extracts_title_and_attributes_and_stops_at_first_section():
    text = (
        "// comment\n= The Title\n:description: What it is\n:RevDate: 2026-03-04\n\n"
        "== First\n:late: not a header attribute\n"
    )
    title, attributes = tool.read_header(text)
    assert title == "The Title"
    assert attributes == {"description": "What it is", "revdate": "2026-03-04"}


def test_describe_prefers_subtitle_over_description_and_date_over_nothing(project):
    header = ":subtitle: Sub\n:description: Desc\n:date: 2026-01-02"
    source = add_presentation(project, "alpha", "Alpha", header)
    described = tool.describe("alpha", source)
    assert (described.title, described.subtitle, described.date) == ("Alpha", "Sub", "2026-01-02")
    bare = write(project.presentations / "beta" / "beta.adoc", "== no title\n")
    assert tool.describe("beta", bare).title == "beta"


def test_discovery_skips_underscore_shared_vendor_and_hidden_directories(project):
    add_presentation(project, "beta")
    add_presentation(project, "alpha")
    add_presentation(project, "_template")
    add_presentation(project, "shared_not")  # a normal name that merely starts like a reserved one
    (project.presentations / ".hidden").mkdir()
    write(project.presentations / "README.adoc", "= Readme\n")
    slugs = [presentation.slug for presentation in tool.discover(project.presentations)]
    assert slugs == ["alpha", "beta", "shared_not"]
    assert "shared" not in slugs and "vendor" not in slugs and "_template" not in slugs


def test_discovery_reports_a_directory_without_its_source_and_invalid_names(project):
    (project.presentations / "orphan").mkdir()
    with pytest.raises(tool.ToolError, match="orphan.*no source file 'orphan.adoc'"):
        tool.discover(project.presentations)
    (project.presentations / "orphan").rmdir()
    (project.presentations / "Bad Name").mkdir()
    with pytest.raises(tool.ToolError, match="invalid presentation directory name 'Bad Name'"):
        tool.discover(project.presentations)


def test_overview_is_generated_from_sources_escaped_sorted_and_offline(project):
    add_presentation(project, "zeta", "Z <b>&", ":description: Sub <i>\n:revdate: 2026-05-06")
    add_presentation(project, "alpha", "Alpha")
    page = tool.render_overview(tool.discover(project.presentations))
    assert page.index('href="alpha/index.html"') < page.index('href="zeta/index.html"')
    assert "Z &lt;b&gt;&amp;" in page and "Sub &lt;i&gt;" in page
    assert "2026-05-06 · zeta" in page
    assert 'href="shared/theme/overview.css"' in page
    assert "http://" not in page and "https://" not in page


def test_overview_without_presentations_says_so(project):
    assert "No presentations found." in tool.render_overview([])


# --------------------------------------------------------------------------------------
# Build pipeline (fake renderer)
# --------------------------------------------------------------------------------------


def test_build_assembles_a_relocatable_offline_output(project, tmp_path):
    out = built(project, tmp_path, "alpha", "beta")
    assert (out / tool.OUTPUT_MARKER).is_file()
    assert (out / "reveal.js" / "dist" / "reveal.js").is_file()
    assert (out / "reveal.js" / "plugin" / "highlight" / "monokai.css").is_file()
    assert (out / "reveal.js" / "LICENSE").is_file()
    assert not (out / "reveal.js" / "VENDOR.adoc").exists()
    assert (out / "shared" / "theme" / "wfc.css").is_file()
    assert (out / "alpha" / "assets" / "pic.svg").is_file()
    assert not (out / tool.STAGING_NAME).exists()
    page = (out / "alpha" / "index.html").read_text(encoding="utf-8")
    assert page.rstrip().endswith('<script src="../shared/js/wfc.js"></script>\n</body></html>')
    overview = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="alpha/index.html"' in overview and 'href="beta/index.html"' in overview
    presentations = tool.discover(project.presentations)
    assert tool.check_output(project, out, presentations) == []


def test_build_of_a_subset_leaves_the_others_untouched(project, tmp_path, recorded_renders):
    out = built(project, tmp_path, "alpha", "beta")
    recorded_renders.clear()
    tool.build(project, out, ["beta"], render=fake_render, verify=None, refresh_runtime=False)
    assert recorded_renders == ["beta"]
    assert 'href="alpha/index.html"' in (out / "index.html").read_text(encoding="utf-8")


def test_build_rejects_unknown_slugs_with_the_available_ones(project, tmp_path):
    add_presentation(project, "alpha")
    with pytest.raises(tool.ToolError, match="unknown presentation.*nope.*available.*alpha"):
        tool.build(project, tmp_path / "out", ["nope"], render=fake_render, verify=None)


def test_a_failing_render_keeps_the_previous_output_and_still_builds_the_others(project, tmp_path):
    out = built(project, tmp_path, "alpha", "beta")
    before = (out / "alpha" / "index.html").read_text(encoding="utf-8")
    rendered = []

    def failing(project_, presentation, destination):
        if presentation.slug == "alpha":
            raise tool.ToolError("asciidoctor failed for 'alpha': WARNING: boom")
        rendered.append(presentation.slug)
        fake_render(project_, presentation, destination)

    with pytest.raises(tool.ToolError, match="WARNING: boom"):
        tool.build(project, out, render=failing, verify=None)
    assert rendered == ["beta"]
    assert (out / "alpha" / "index.html").read_text(encoding="utf-8") == before
    assert not (out / tool.STAGING_NAME / "alpha").exists()


def test_a_full_build_removes_the_output_of_a_deleted_presentation(project, tmp_path):
    out = built(project, tmp_path, "alpha", "beta")
    for path in sorted((project.presentations / "beta").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (project.presentations / "beta").rmdir()
    tool.build(project, out, render=fake_render, verify=None)
    assert not (out / "beta").exists()
    assert 'href="beta/index.html"' not in (out / "index.html").read_text(encoding="utf-8")


def test_helper_script_is_injected_before_the_last_body_end_and_required(project):
    page = "<html><body><p>&lt;/body&gt;</p></BODY></html>"
    result = tool.inject_helper_script(page)
    assert result.index("wfc.js") < result.index("</BODY>")
    with pytest.raises(tool.ToolError, match="no </body>"):
        tool.inject_helper_script("<p>fragment</p>")
    # a character whose lower-case form is longer ("İ") must not shift the insertion point
    shifted = tool.inject_helper_script("<body>İİ</body>")
    assert shifted.startswith("<body>İİ<script") and shifted.endswith("</body>")


def test_output_directory_must_be_ours_and_outside_the_sources(project, tmp_path):
    foreign = tmp_path / "foreign"
    write(foreign / "precious.txt", "keep")
    with pytest.raises(tool.ToolError, match="not created by this tool"):
        tool.prepare_output(project, foreign)
    assert (foreign / "precious.txt").read_text(encoding="utf-8") == "keep"
    with pytest.raises(tool.ToolError, match="refusing to use"):
        tool.prepare_output(project, project.presentations / "alpha-out")
    with pytest.raises(tool.ToolError, match="refusing to use"):
        tool.prepare_output(project, project.root)
    tool.prepare_output(project, tmp_path / "fresh")
    tool.prepare_output(project, tmp_path / "fresh")  # a marked directory may be reused


def test_resolve_out_is_relative_to_the_repository_root(project):
    assert project.resolve_out(None) == project.root / "build" / "presentations"
    assert project.resolve_out("x/y") == project.root / "x" / "y"
    assert project.resolve_out("/abs/out") == Path("/abs/out")


# --------------------------------------------------------------------------------------
# Toolchain and input verification
# --------------------------------------------------------------------------------------


def _which(*present: str):
    return lambda name: f"/usr/bin/{name}" if name in present else None


def _gem(output: str, code: int = 0):
    return lambda args: (code, output)


def test_toolchain_accepts_the_pinned_version():
    tool.verify_toolchain(_which("asciidoctor", "gem"), _gem("asciidoctor-revealjs (5.2.0)"))


def test_toolchain_names_every_missing_component():
    with pytest.raises(tool.ToolError) as caught:
        tool.verify_toolchain(_which(), _gem(""))
    message = str(caught.value)
    assert "`asciidoctor` was not found" in message
    assert "gem install asciidoctor -v 2.0.23" in message
    assert "`gem` (RubyGems) was not found" in message


def test_toolchain_reports_a_missing_gem_with_the_install_command():
    with pytest.raises(tool.ToolError) as caught:
        tool.verify_toolchain(_which("asciidoctor", "gem"), _gem(""))
    message = str(caught.value)
    assert "asciidoctor-revealjs is not installed" in message
    assert "found: none, expected: 5.2.0" in message
    assert "gem install asciidoctor-revealjs -v 5.2.0" in message


def test_toolchain_reports_found_versus_expected_version():
    with pytest.raises(tool.ToolError) as caught:
        tool.verify_toolchain(_which("asciidoctor", "gem"), _gem("asciidoctor-revealjs (5.1.0)"))
    message = str(caught.value)
    assert "found: 5.1.0" in message and "expected exactly: 5.2.0" in message
    assert "gem install asciidoctor-revealjs -v 5.2.0" in message


def test_toolchain_rejects_a_newer_gem_that_would_be_loaded_instead():
    output = "asciidoctor-revealjs (5.3.0, 5.2.0)"
    with pytest.raises(tool.ToolError) as caught:
        tool.verify_toolchain(_which("asciidoctor", "gem"), _gem(output))
    assert "newer version (5.3.0)" in str(caught.value)
    assert "gem uninstall asciidoctor-revealjs -v 5.3.0" in str(caught.value)


def test_toolchain_reports_a_failing_gem_command():
    with pytest.raises(tool.ToolError, match=r"failed \(exit 2\): broken"):
        tool.verify_toolchain(_which("asciidoctor", "gem"), _gem("broken", code=2))


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("asciidoctor-revealjs (5.2.0)\n", ["5.2.0"]),
        ("asciidoctor-revealjs (5.2.0, 4.1.0)", ["5.2.0", "4.1.0"]),
        ("asciidoctor-revealjs (default: 5.2.0)", ["5.2.0"]),
        ("something-else (1.0)", []),
        ("", []),
    ],
)
def test_gem_version_parsing(output, expected):
    assert tool.parse_gem_versions(output) == expected


def test_missing_vendored_dist_is_named_with_the_gitignore_hint(project):
    (project.vendor / "dist" / "reveal.js").unlink()
    with pytest.raises(tool.ToolError) as caught:
        tool.verify_inputs(project)
    message = str(caught.value)
    assert "vendor/reveal.js/dist/reveal.js" in message
    assert ".gitignore" in message and "git add -f" in message
    (project.shared / "theme" / "wfc.css").unlink()
    with pytest.raises(tool.ToolError, match="theme/wfc.css"):
        tool.verify_inputs(project)


def test_asciidoctor_command_is_an_argument_list_with_strict_failure_level(tmp_path):
    presentation = tool.Presentation("alpha", tmp_path / "alpha.adoc", "A", "", "")
    command = tool.asciidoctor_command(presentation, tmp_path / "staging")
    assert command[:7] == ["asciidoctor", "-r", "asciidoctor-revealjs", "-b", "revealjs"] + [
        "--failure-level",
        "WARN",
    ]
    assert "revealjsdir=../reveal.js" in command
    assert "revealjs_customtheme=../shared/theme/wfc.css" in command
    assert "customcss=../shared/theme/wfc-layouts.css" in command
    assert "revealjs_hash=true@" in command
    assert "revealjs_display=flex@" in command  # slides are flex columns (theme/wfc.css)
    tail = ["-D", str(tmp_path / "staging"), "-o", "index.html", str(presentation.source)]
    assert command[-5:] == tail
    assert all(isinstance(part, str) for part in command)


# --------------------------------------------------------------------------------------
# External-reference detector (`check`)
# --------------------------------------------------------------------------------------


def make_output(tmp_path: Path, files: dict[str, str]) -> Path:
    out = tmp_path / "output"
    for name, text in files.items():
        write(out / name, text)
    return out


def problems_of(project, out: Path, allow=frozenset()) -> list[str]:
    """Problems of an output directory, ignoring that these fixtures have no overview page."""
    problems = tool.check_output(project, out, [], allow)
    return [p for p in problems if p != "index.html: the overview page is missing"]


X = "https://x.test/"


@pytest.mark.parametrize(
    "files",
    [
        {
            "index.html": '<link rel="stylesheet" href="s/a.css"><script src="s/a.js"></script>',
            "s/a.css": (
                '@import url("b.css"); body { background: url(img/p.png) } /* http://x.test */'
            ),
            "s/b.css": "a { color: red }",
            "s/a.js": "// https://not-scanned.example",
            "s/img/p.png": "png",
        },
        {"index.html": '<a href="#top">x</a><a href=""></a><img src="data:image/gif;base64,AA">'},
        {"index.html": '<a href="sub/">dir</a>', "sub/index.html": "<p>ok</p>"},
        {
            "x.svg": (
                '<svg xmlns="http://www.w3.org/2000/svg"><use href="#a"/>'
                "<style>.a{fill:url(#g)}</style></svg>"
            )
        },
        {"index.html": "<p>text http://example.org/not-a-reference</p><code>https://x</code>"},
    ],
)
def test_detector_accepts_local_and_inert_references(project, tmp_path, files):
    assert problems_of(project, make_output(tmp_path, files)) == []


@pytest.mark.parametrize(
    ("name", "text", "fragment"),
    [
        ("p.html", f'<script src="{X}a.js"></script>', f"{X}a.js"),
        ("p.html", '<link rel="stylesheet" href="//x.test/b.css">', "//x.test/b.css"),
        ("p.html", f'<img src="{X}c.png">', f"{X}c.png"),
        ("p.html", f'<a href="{X}doc">doc</a>', f"{X}doc"),
        ("p.html", '<a href="mailto:someone@example.org">mail</a>', "mailto:"),
        ("p.html", f'<div style="background:url({X}d.png)"></div>', f"{X}d.png"),
        ("p.html", f"<style>a{{background:url('{X}e.png')}}</style>", f"{X}e.png"),
        ("p.html", f'<div data-background-image="{X}f.png"></div>', f"{X}f.png"),
        ("p.html", f'<img srcset="{X}g.png 2x">', f"{X}g.png"),
        ("p.html", f'<meta http-equiv="refresh" content="0; url={X}h">', f"{X}h"),
        ("a.css", f"a {{ background: url({X}i.png) }}", f"{X}i.png"),
        ("a.css", f'@import "{X}j.css";', f"{X}j.css"),
        ("a.css", f"@import url({X}k.css);", f"{X}k.css"),
        ("a.css", "@import url('//x.test/l.css');", "//x.test/l.css"),
        ("d.svg", f'<svg><image xlink:href="{X}m.png"/></svg>', f"{X}m.png"),
        ("d.svg", f"<svg><style>.a{{fill:url({X}n)}}</style></svg>", f"{X}n"),
    ],
)
def test_detector_rejects_external_references(project, tmp_path, name, text, fragment):
    problems = problems_of(project, make_output(tmp_path, {name: text}))
    assert any("references an external resource" in p and fragment in p for p in problems), problems


def test_detector_allows_listed_documentation_links_only_as_anchors(project, tmp_path):
    allow = frozenset({"https://example.org/doc"})
    ok = make_output(tmp_path, {"p.html": '<a href="https://example.org/doc">doc</a>'})
    assert problems_of(project, ok, allow) == []
    other = make_output(tmp_path / "o2", {"p.html": '<a href="https://example.org/other">x</a>'})
    assert problems_of(project, other, allow)
    link = make_output(tmp_path / "o3", {"p.html": '<link href="https://example.org/doc">'})
    assert problems_of(project, link, allow)


def test_allow_list_file_ignores_comments_and_blank_lines(tmp_path):
    text = "# comment\n\nhttps://example.org/a\n  https://example.org/b  \n"
    path = write(tmp_path / "allow.txt", text)
    assert tool.read_allow_list(path) == {"https://example.org/a", "https://example.org/b"}
    assert tool.read_allow_list(None) == frozenset()
    with pytest.raises(tool.ToolError, match="cannot read the allow-list"):
        tool.read_allow_list(tmp_path / "missing.txt")


@pytest.mark.parametrize(
    ("files", "fragment"),
    [
        ({"p.html": '<img src="missing.png">'}, "missing file for 'missing.png'"),
        ({"s/a.css": "a { background: url(nope.png) }"}, "missing file for 'nope.png'"),
        ({"s/a.css": '@import "gone.css";'}, "missing file for 'gone.css'"),
        ({"p.html": '<img src="/abs/p.png">'}, "root-absolute reference"),
        ({"p.html": '<img src="../../outside.png">'}, "leaves the output directory"),
        ({"p.html": '<a href="nodir/">x</a>'}, "missing file for 'nodir/'"),
    ],
)
def test_detector_reports_unresolvable_local_references(project, tmp_path, files, fragment):
    problems = problems_of(project, make_output(tmp_path, files))
    assert any(fragment in p for p in problems), problems


def test_detector_reports_absolute_private_paths(project, tmp_path):
    out = make_output(tmp_path, {"p.html": "<p>/home/someone/project/file</p>"})
    assert any("absolute private path" in p for p in problems_of(project, out))
    out2 = make_output(tmp_path / "o2", {"p.html": f"<p>{project.root}/x</p>"})
    assert any("absolute private path" in p for p in problems_of(project, out2))


def test_check_verifies_presence_of_presentations_and_the_overview_listing(project, tmp_path):
    out = built(project, tmp_path, "alpha", "beta")
    presentations = tool.discover(project.presentations)
    assert tool.check_output(project, out, presentations) == []
    (out / "beta" / "index.html").unlink()
    overview = (out / "index.html").read_text(encoding="utf-8")
    (out / "index.html").write_text(overview.replace("alpha/index.html", "x/index.html"))
    problems = tool.check_output(project, out, presentations)
    assert "beta/index.html: the presentation is missing" in problems
    assert "index.html: the overview does not list 'alpha'" in problems
    (out / "index.html").unlink()
    assert "index.html: the overview page is missing" in tool.check_output(
        project, out, presentations
    )


# --------------------------------------------------------------------------------------
# Server: path safety, MIME types, live reload
# --------------------------------------------------------------------------------------


def test_request_paths_cannot_leave_the_root(tmp_path):
    root = tmp_path / "root"
    write(root / "ok" / "a.txt", "a")
    write(tmp_path / "secret.txt", "secret")
    write(root / ".staging" / "hidden.txt", "h")
    assert tool.resolve_request_path(root, "/ok/a.txt") == (root / "ok" / "a.txt").resolve()
    assert tool.resolve_request_path(root, "/") == root.resolve()
    for bad in (
        "/../secret.txt",
        "/ok/../../secret.txt",
        "/%2e%2e/secret.txt",
        "/ok/%2E%2E/%2e%2e/secret.txt",
        "/ok\\..\\..\\secret.txt",
        "/ok/a.txt%00.png",
        "/.staging/hidden.txt",
        "/%ff",
    ):
        assert tool.resolve_request_path(root, bad) is None, bad


def test_symlinks_leaving_the_root_are_refused(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    write(tmp_path / "outside" / "s.txt", "s")
    try:
        (root / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    assert tool.resolve_request_path(root, "/link/s.txt") is None


def test_mime_types_are_fixed_and_unknown_types_are_opaque():
    assert tool.content_type(Path("x.html")) == "text/html; charset=utf-8"
    assert tool.content_type(Path("x.CSS")) == "text/css; charset=utf-8"
    assert tool.content_type(Path("x.js")) == "text/javascript; charset=utf-8"
    assert tool.content_type(Path("x.svg")) == "image/svg+xml"
    assert tool.content_type(Path("x.woff2")) == "font/woff2"
    assert tool.content_type(Path("x.unknown")) == "application/octet-stream"


def test_livereload_script_goes_before_the_last_body_end_or_is_appended():
    page = b"<html><body>text</body></html>"
    injected = tool.inject_livereload(page)
    assert injected.index(b"/__livereload") < injected.index(b"</body>")
    assert injected.endswith(b"</body></html>")
    assert tool.inject_livereload(b"<p>x</p>").startswith(b"<p>x</p><script>")
    assert tool.inject_livereload(b"<BODY>x</BODY >").count(b"<script>") == 1


class Served:
    def __init__(self, root: Path, hub=None) -> None:
        self.server = tool.make_server(root, "127.0.0.1", 0, hub)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def connection(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)

    def get(self, path: str, method: str = "GET"):
        connection = self.connection()
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def site(tmp_path: Path):
    root = tmp_path / "site"
    write(root / "index.html", "<html><body>overview</body></html>")
    write(root / "deck" / "index.html", "<html><body>deck</body></html>")
    write(root / "deck" / "style.css", "body { color: red }")
    write(root / "deck" / "pic.svg", "<svg/>")
    write(root / "deck" / "app.js", "console.log(1)")
    write(root / "reveal.js" / "plugin" / "notes" / "speaker-view.html", "<body>notes</body>")
    (root / "empty").mkdir()
    write(tmp_path / "secret.txt", "secret")
    served = []

    def start(hub=None):
        item = Served(root, hub)
        served.append(item)
        return item

    yield start
    for item in served:
        item.close()


def test_server_serves_files_with_correct_types_and_no_caching(site):
    served = site()
    status, headers, body = served.get("/deck/style.css")
    assert status == 200 and body == b"body { color: red }"
    assert headers["Content-Type"] == "text/css; charset=utf-8"
    assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"
    assert served.get("/deck/pic.svg")[1]["Content-Type"] == "image/svg+xml"
    assert served.get("/deck/app.js")[1]["Content-Type"] == "text/javascript; charset=utf-8"
    status, headers, body = served.get("/")
    assert status == 200 and body == b"<html><body>overview</body></html>"
    status, headers, body = served.get("/deck/", "HEAD")
    assert status == 200 and body == b"" and int(headers["Content-Length"]) > 0


def test_server_refuses_traversal_hidden_paths_and_directory_listings(site):
    served = site()
    traversals = ("/../secret.txt", "/%2e%2e/secret.txt", "/deck/../../secret.txt")
    for bad in (*traversals, "/.wfc-x", "/%ff"):
        status, _, body = served.get(bad)
        assert status in (400, 404), bad
        assert b"secret" not in body
    status, _, body = served.get("/empty/")
    assert status == 404 and b"Index of" not in body
    status, headers, _ = served.get("/deck")
    assert (status, headers["Location"]) == (301, "/deck/")
    status, headers, _ = served.get("//deck")
    assert status == 301 and headers["Location"] == "/deck/"
    assert served.get("/nothing.html")[0] == 404
    assert served.get("/favicon.ico")[0] == 204


def test_server_without_live_reload_serves_html_unchanged_and_has_no_event_endpoint(site):
    served = site()
    assert served.get("/deck/")[2] == b"<html><body>deck</body></html>"
    assert served.get("/__livereload")[0] == 404


def test_live_reload_is_injected_into_served_html_only(site, tmp_path):
    served = site(tool.ReloadHub())
    _, headers, body = served.get("/deck/")
    assert b"/__livereload" in body and body.index(b"<script>") < body.index(b"</body>")
    assert int(headers["Content-Length"]) == len(body)
    for path in ("/deck/style.css", "/deck/pic.svg", "/deck/app.js"):
        assert b"__livereload" not in served.get(path)[2], path
    # the vendored speaker view and the files on disk stay untouched
    assert b"__livereload" not in served.get("/reveal.js/plugin/notes/speaker-view.html")[2]
    on_disk = (tmp_path / "site" / "deck" / "index.html").read_bytes()
    assert b"__livereload" not in on_disk


def _read_event_lines(response, until: str, limit: int = 20) -> list[str]:
    lines = []
    for _ in range(limit):
        line = response.fp.readline().decode("utf-8").rstrip("\n")
        lines.append(line)
        if line == until:
            break
    return lines


def test_event_stream_announces_itself_and_pushes_a_reload_per_rebuild(site):
    hub = tool.ReloadHub()
    served = site(hub)
    connection = served.connection()
    try:
        connection.request("GET", "/__livereload")
        response = connection.getresponse()
        assert response.status == 200
        assert response.getheader("Content-Type") == "text/event-stream"
        assert response.getheader("Cache-Control") == "no-cache"
        first = _read_event_lines(response, "data: 0")
        assert "event: hello" in first
        generation = hub.notify()
        pushed = _read_event_lines(response, f"data: {generation}")
        assert "event: reload" in pushed
    finally:
        connection.close()


def test_stream_events_emits_hello_reload_and_keepalive_until_stopped():
    hub = tool.ReloadHub()
    stop = threading.Event()
    written: list[str] = []
    worker = threading.Thread(
        target=tool.stream_events, args=(written.append, hub, stop, 0.05, 0.01), daemon=True
    )
    worker.start()
    wait_for(lambda: any(text.startswith(": keepalive") for text in written))
    hub.notify()
    wait_for(lambda: any("event: reload" in text for text in written))
    stop.set()
    worker.join(5)
    assert not worker.is_alive()
    assert "event: hello\ndata: 0\n\n" in written[0]
    assert ": keepalive\n\n" in written
    assert "event: reload\ndata: 1\n\n" in written


def test_reload_hub_wait_returns_on_notify_and_on_timeout():
    hub = tool.ReloadHub()
    assert hub.wait(0, 0.01) == 0
    threading.Timer(0.05, hub.notify).start()
    assert hub.wait(0, 5) == 1


def test_a_busy_port_is_reported_with_the_remedy(site):
    served = site()
    port = served.server.server_address[1]
    with pytest.raises(tool.ToolError, match=rf"cannot listen on 127.0.0.1:{port}.*--port"):
        tool.make_server(Path("."), "127.0.0.1", port)


# --------------------------------------------------------------------------------------
# Change detection and rebuild scope (`watch`)
# --------------------------------------------------------------------------------------


def touch(path: Path, text: str) -> None:
    write(path, text)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000))


def scope_of(project, *changed: str):
    return tool.rebuild_scope(project, changed)


def test_snapshot_detects_added_modified_and_removed_files_and_ignores_editor_noise(project):
    add_presentation(project, "alpha")
    first = tool.take_snapshot(project)
    assert "docs/presentations/alpha/alpha.adoc" in first
    assert "scripts/wfc_presentations.py" in first
    write(project.presentations / "alpha" / ".alpha.adoc.swp", "x")
    write(project.presentations / "alpha" / "alpha.adoc~", "x")
    write(project.presentations / "alpha" / "__pycache__" / "x.pyc", "x")
    assert tool.take_snapshot(project) == first
    touch(project.presentations / "alpha" / "alpha.adoc", "= Changed\n\n== More\n\nText\n")
    write(project.presentations / "alpha" / "assets" / "new.svg", "<svg/>")
    (project.presentations / "alpha" / "assets" / "pic.svg").unlink()
    changed = tool.diff_snapshots(first, tool.take_snapshot(project))
    assert changed == {
        "docs/presentations/alpha/alpha.adoc",
        "docs/presentations/alpha/assets/new.svg",
        "docs/presentations/alpha/assets/pic.svg",
    }


def test_rebuild_scope_follows_the_directory_that_changed(project):
    assert scope_of(project, "docs/presentations/alpha/alpha.adoc") == tool.RebuildScope(
        slugs=frozenset({"alpha"})
    )
    assert scope_of(
        project,
        "docs/presentations/alpha/assets/p.svg",
        "docs/presentations/beta/beta.adoc",
    ).slugs == frozenset({"alpha", "beta"})
    for everything in (
        "docs/presentations/shared/theme/wfc.css",
        "docs/presentations/vendor/reveal.js/dist/reveal.js",
        "scripts/wfc_presentations.py",
    ):
        assert scope_of(project, everything).everything, everything
    mixed = scope_of(project, "docs/presentations/shared/x.css", "docs/presentations/a/a.adoc")
    assert mixed.everything


def test_rebuild_scope_ignores_files_that_cannot_affect_the_output(project):
    ignored = (
        "docs/presentations/README.adoc",
        "docs/presentations/Gemfile",
        "docs/presentations/_template/template.adoc",
        "docs/presentations/.hidden/x",
        "docs/other/file.adoc",
        "src/workflow_coordinator/x.py",
    )
    assert scope_of(project, *ignored).empty


def wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_watch_loop_rebuilds_what_changed_survives_failures_and_notifies(project):
    add_presentation(project, "alpha")
    add_presentation(project, "beta")
    scopes: list = []
    notified: list[int] = []
    outcome = {"fail": True}

    def rebuild(scope):
        scopes.append(scope)
        if outcome["fail"]:
            raise tool.ToolError("asciidoctor failed: boom")

    stop = threading.Event()
    worker = threading.Thread(
        target=tool.watch_loop,
        args=(project, rebuild, stop, 0.02, lambda: notified.append(1)),
        daemon=True,
    )
    worker.start()
    time.sleep(0.2)  # let the watcher take its first snapshot
    try:
        touch(project.presentations / "alpha" / "alpha.adoc", "= One\n\n== A\n\nText 1\n")
        assert wait_for(lambda: len(scopes) == 1)
        assert scopes[0].slugs == frozenset({"alpha"}) and not scopes[0].everything
        assert notified == []  # a failed build triggers no reload and does not stop the watcher
        outcome["fail"] = False
        touch(project.presentations / "shared" / "theme" / "wfc.css", "/* changed */ a{}\n")
        assert wait_for(lambda: len(scopes) == 2)
        assert scopes[1].everything
        assert wait_for(lambda: notified == [1])
        time.sleep(0.15)
        assert len(scopes) == 2  # nothing changed since: no further rebuild
    finally:
        stop.set()
        worker.join(5)
    assert not worker.is_alive()


def test_apply_scope_builds_only_the_affected_presentations(project, tmp_path, recorded_renders):
    out = built(project, tmp_path, "alpha", "beta")
    recorded_renders.clear()
    tool.apply_scope(
        project,
        out,
        tool.RebuildScope(slugs=frozenset({"alpha"})),
        render=fake_render,
        verify=None,
    )
    assert recorded_renders == ["alpha"]
    recorded_renders.clear()
    everything = tool.RebuildScope(everything=True)
    tool.apply_scope(project, out, everything, render=fake_render, verify=None)
    assert recorded_renders == ["alpha", "beta"]


def test_apply_scope_removes_the_output_of_a_vanished_presentation(project, tmp_path):
    out = built(project, tmp_path, "alpha", "beta")
    for path in sorted((project.presentations / "beta").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (project.presentations / "beta").rmdir()
    scope = tool.RebuildScope(slugs=frozenset({"beta"}))
    tool.apply_scope(project, out, scope, render=fake_render, verify=None)
    assert not (out / "beta").exists()
    assert 'href="beta/index.html"' not in (out / "index.html").read_text(encoding="utf-8")
    assert 'href="alpha/index.html"' in (out / "index.html").read_text(encoding="utf-8")


# --------------------------------------------------------------------------------------
# clean and the command line
# --------------------------------------------------------------------------------------


def test_clean_removes_only_directories_created_by_the_tool(project, tmp_path):
    foreign = tmp_path / "foreign"
    write(foreign / "precious.txt", "keep")
    with pytest.raises(tool.ToolError, match="not created by this tool"):
        tool.clean(project, foreign)
    assert (foreign / "precious.txt").is_file()
    for protected in (project.root, project.presentations, project.root / "docs"):
        with pytest.raises(tool.ToolError, match="refusing to clean"):
            tool.clean(project, protected)
        assert protected.is_dir()
    marked = tmp_path / "marked"
    write(marked / tool.OUTPUT_MARKER, "")
    write(marked / "x" / "index.html", "x")
    assert tool.clean(project, marked) is True
    assert not marked.exists()


def test_clean_accepts_the_default_output_and_tolerates_a_missing_one(project):
    default = project.resolve_out(None)
    assert tool.clean(project, default) is False
    write(default / "index.html", "x")
    assert tool.clean(project, default) is True
    assert not default.exists()
    assert (project.root / "docs").is_dir()


def test_clean_refuses_files_and_symlinks(project, tmp_path):
    plain = write(tmp_path / "file.txt", "x")
    with pytest.raises(tool.ToolError, match="not a directory"):
        tool.clean(project, plain)
    target = tmp_path / "target"
    write(target / tool.OUTPUT_MARKER, "")
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    with pytest.raises(tool.ToolError, match="symlink"):
        tool.clean(project, link)
    assert target.is_dir()


def test_clean_command_refuses_a_foreign_path_through_the_dispatcher(project):
    arguments = tool.build_parser().parse_args(["clean", "--out", "docs"])
    with pytest.raises(tool.ToolError, match="refusing to clean"):
        tool.dispatch(arguments, project)
    assert (project.root / "docs" / "presentations").is_dir()


@pytest.mark.parametrize("command", ["build", "check", "serve", "watch", "dev", "clean"])
def test_every_command_has_help(command, capsys):
    with pytest.raises(SystemExit) as caught:
        tool.build_parser().parse_args([command, "--help"])
    assert caught.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_command_line_defaults_and_validation(capsys):
    parser = tool.build_parser()
    arguments = parser.parse_args(["dev"])
    assert (arguments.host, arguments.port, arguments.interval) == ("127.0.0.1", 8000, 0.5)
    assert parser.parse_args(["serve", "--port", "9000"]).port == 9000
    invalid = (["serve", "--port", "x"], ["serve", "--port", "70000"], ["watch", "--interval", "0"])
    for bad in invalid:
        with pytest.raises(SystemExit):
            parser.parse_args(bad)
    capsys.readouterr()


def test_serve_requires_a_built_output(project, tmp_path):
    with pytest.raises(tool.ToolError, match="does not exist; build it first"):
        tool.run_serve(project, tmp_path / "absent", "127.0.0.1", 0)


def test_errors_are_printed_without_a_traceback(monkeypatch, capsys):
    def explode(arguments, project):
        raise tool.ToolError("precise problem")

    monkeypatch.setattr(tool, "dispatch", explode)
    assert tool.main(["clean"]) == 1
    captured = capsys.readouterr()
    assert "presentations: error: precise problem" in captured.err
    assert "Traceback" not in captured.err


# --------------------------------------------------------------------------------------
# Repository guards: no product coupling, no new dependency, Make targets, sources
# --------------------------------------------------------------------------------------


def test_pyproject_declares_no_new_dependency_and_does_not_package_the_script():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    dependencies = re.search(r"^dependencies = \[(.*?)\]", text, re.MULTILINE).group(1)
    assert [item.strip() for item in dependencies.split(",")] == ['"PyYAML>=6"']
    dev = re.search(r"^dev = \[(.*?)\]", text, re.MULTILINE).group(1)
    assert "asciidoctor" not in dev and "reveal" not in dev
    for forbidden in ("wfc_presentations", "asciidoctor", "reveal.js", "node"):
        assert forbidden not in text.lower().replace("nodeid", ""), forbidden
    assert 'where = ["src"]' in text  # the scripts directory is not packaged


def _assert_no_module_mentions_the_presentation_tool(package: Path) -> None:
    """No module below ``package`` names the tool or its sources; at least one
    module is read, so a moved tree fails instead of passing with nothing read."""
    paths = sorted(package.rglob("*.py"))
    assert paths, f"no product module found below {package}"
    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "wfc_presentations" not in source, path
        assert "docs/presentations" not in source, path


def test_no_product_module_imports_or_mentions_the_presentation_tool():
    _assert_no_module_mentions_the_presentation_tool(Path(workflow_coordinator.__file__).resolve().parent)


def test_presentation_tool_scan_fails_when_it_reads_no_module(tmp_path):
    with pytest.raises(AssertionError, match="no product module found"):
        _assert_no_module_mentions_the_presentation_tool(tmp_path)
    write(tmp_path / "moved" / "module.py", '"""Clean."""\n')
    _assert_no_module_mentions_the_presentation_tool(tmp_path)


def test_make_targets_exist_and_existing_targets_are_untouched():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert re.search(
        r"^\.PHONY: presentations presentations-check presentations-clean serve watch dev$",
        text,
        re.MULTILINE,
    )
    new_targets = ("presentations", "presentations-check", "presentations-clean")
    for target in (*new_targets, "serve", "watch", "dev"):
        assert re.search(rf"^{target}:", text, re.MULTILINE), target
    assert "PRESENTATIONS_OUT ?= build/presentations" in text
    assert "PORT ?= 8000" in text
    assert "check: lint format-check test\n" in text
    assert "check-docs: check docs-render\n" in text
    docs_render = r"^docs-render:\n\t\$\(PYTHON\) scripts/wfc_docs_render.py"
    assert re.search(docs_render, text, re.MULTILINE)
    for existing in ("test", "lint", "format-check", "check", "build", "docs-render", "check-docs"):
        for line in re.findall(rf"^{existing}:(.*)$", text, re.MULTILINE):
            assert "presentations" not in line, existing


LAYOUT_ROLES = (
    "divider",
    "statement",
    "columns",
    "column",
    "old",
    "new",
    "kpis",
    "case",
    "context",
    "facts",
    "takeaway",
    "diagram",
    "flow",
    "timeline",
    "terminal",
    "frame",
    "git-log",
    "enforced",
    "probabilistic",
    "human",
    "limits",
    "closing",
    "appendix",
    "kicker",
    "notes",
)


def test_layout_reference_demonstrates_every_layout_and_the_theme_styles_it():
    project = tool.Project()
    source = (project.presentations / "layout-reference" / "layout-reference.adoc").read_text(
        encoding="utf-8"
    )
    css = (project.shared / "theme" / "wfc-layouts.css").read_text(encoding="utf-8")
    for role in LAYOUT_ROLES:
        used = re.search(rf"\[[^\]\n]*\.{re.escape(role)}[\]%.,]", source)
        assert used, f"{role} is not demonstrated"
        if role != "notes":
            assert f".{role}" in css, f"{role} has no CSS rule"
    assert "[quote," in source
    assert "layered-architecture.svg" in source


# The theme cannot be rendered in a unit test; these tests pin the numbers and the structure
# that the visual requirements (type scale, box widths, frame fit, markers) depend on.

CANVAS_WIDTH = 1280
CANVAS_HEIGHT = 720
MINIMUM_SIZES_PX = {
    "wfc-fs-title": 46,
    "wfc-fs-body": 30,
    "wfc-fs-card": 28,
    "wfc-fs-caption": 20,
    "wfc-fs-label": 18,
    "wfc-fs-kpi": 88,
    "wfc-fs-kpi-label": 24,
    "wfc-fs-flow": 32,
    "wfc-fs-terminal": 22,
    "wfc-fs-terminal-bar": 18,
    "wfc-fs-statement": 56,
    "wfc-fs-divider": 72,
    "wfc-fs-quote": 40,
    "wfc-fs-heading-slide": 72,
    "wfc-fs-subtitle": 32,
}


def _theme_text(name: str) -> str:
    text = (tool.Project().shared / "theme" / name).read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def _tokens() -> dict[str, str]:
    declarations = re.findall(r"--([\w-]+):\s*([^;]+);", _theme_text("tokens.css"))
    return {name: value.strip() for name, value in declarations}


def _px(value: str) -> float:
    assert value.endswith("px"), value
    return float(value[:-2])


def _declarations(css: str, selector: str) -> dict[str, str]:
    """The merged declarations of every rule whose selector list contains `selector`."""
    merged: dict[str, str] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in [part.strip() for part in selectors.split(",")]:
            for entry in body.split(";"):
                if ":" in entry:
                    name, _, value = entry.partition(":")
                    merged[name.strip()] = " ".join(value.split())
    return merged


def test_type_scale_meets_the_projector_minimums():
    tokens = _tokens()
    for name, minimum in MINIMUM_SIZES_PX.items():
        assert _px(tokens[name]) >= minimum, name
    assert 88 <= _px(tokens["wfc-fs-kpi"]) <= 96
    wfc = _theme_text("wfc.css")
    # Reveal.js leaves the base size to the theme: without this rule text is the browser default
    assert _declarations(wfc, ".reveal")["font-size"] == "var(--wfc-fs-body)"
    assert _declarations(wfc, ".reveal .slides h2")["font-size"] == "var(--wfc-fs-title)"


def test_card_rows_have_a_common_generous_height():
    tokens = _tokens()
    assert _px(tokens["wfc-h-columns"]) >= 0.45 * CANVAS_HEIGHT
    assert _px(tokens["wfc-h-tiles"]) >= 0.38 * CANVAS_HEIGHT
    assert _px(tokens["wfc-h-callouts"]) >= 0.50 * CANVAS_HEIGHT
    layouts = _theme_text("wfc-layouts.css")
    two = _declarations(layouts, ".reveal .slides .columns > .content")
    three = _declarations(layouts, ".reveal .slides .columns.three > .content")
    assert two["min-height"] == "var(--wfc-h-columns)"
    assert three["min-height"] == "var(--wfc-h-callouts)"


def test_slides_are_full_height_flex_columns_with_centred_content():
    wfc = _theme_text("wfc.css")
    frame = _declarations(wfc, ".reveal .slides section")
    assert frame["height"] == "100%" and frame["box-sizing"] == "border-box"
    assert frame["flex-direction"] == "column"
    assert "var(--wfc-pad-x)" in frame["padding"]
    # the content is centred by auto margins around it; nothing sets display on all slides
    assert "margin-top: auto" in wfc.replace("\n", " ")
    assert "display" not in frame
    soft = dict(tool.SOFT_ATTRIBUTES)
    assert soft["revealjs_display"] == "flex"
    assert (soft["revealjs_width"], soft["revealjs_height"]) == ("1280", "720")


def test_terminal_bar_and_body_have_the_same_width_and_the_dots_do_not_cover_the_title():
    layouts = _theme_text("wfc-layouts.css")
    for selector in (
        ".reveal .slides .terminal > .title",
        ".reveal .slides .terminal pre",
        ".reveal .slides .git-log pre",
        ".reveal .slides .terminal",
    ):
        rule = _declarations(layouts, selector)
        assert rule["box-sizing"] == "border-box", selector
        assert rule["width"] == "100%", selector
    base = _declarations(_theme_text("wfc.css"), ".reveal pre")
    assert base["box-sizing"] == "border-box"
    bar = _declarations(layouts, ".reveal .slides .terminal > .title")
    dots = _declarations(layouts, ".reveal .slides .terminal > .title::before")
    shadows = [_px(part) for part in re.findall(r"(\d+px) 0 0", dots["box-shadow"])]
    dots_end = _px(dots["left"]) + max(shadows) + _px(dots["width"])
    text_start = _px(bar["padding"].split()[3])
    assert text_start >= dots_end + 16, (text_start, dots_end)


def test_character_grid_frame_fits_100_columns_and_31_rows_below_a_slim_title():
    tokens = _tokens()
    font, pitch = _px(tokens["wfc-frame-font"]), float(tokens["wfc-frame-line"])
    usable = CANVAS_WIDTH - 2 * _px(tokens["wfc-pad-x"])
    frame_padding = 16  # horizontal padding of the frame, see the rule below
    assert 100 * 0.62 * font + 2 * frame_padding <= usable  # glyph advance up to 0.62 em
    assert font >= 17 and 1.0 <= pitch <= 1.2
    layouts = _theme_text("wfc-layouts.css")
    pre = _declarations(layouts, ".reveal .slides .terminal.frame > .content pre")
    assert pre["width"] == "max-content" and pre["max-width"] == "100%"
    assert _declarations(layouts, ".reveal .slides .terminal pre")["white-space"] == "pre"
    assert pre["font-size"] == "var(--wfc-frame-font)"
    assert pre["line-height"] == "var(--wfc-frame-line)"
    assert pre["padding"] == "6px 16px"
    slide = _declarations(layouts, ".reveal .slides section:has(.terminal.frame)")
    title = _declarations(layouts, ".reveal .slides section:has(.terminal.frame) > h2")
    caption = _declarations(layouts, ".reveal .slides .terminal.frame > .title")
    assert caption["order"] == "2"  # the caption sits below the frame
    height = (
        _px(slide["padding-top"])
        + _px(title["font-size"]) * float(title["line-height"])
        + _px(title["margin"].split()[2])
        + (31 * font * pitch + 2 * 6 + 2)  # rows, vertical padding, border
        + _px(caption["margin"].split()[0])
        + _px(tokens["wfc-fs-caption"]) * 1.3
        + _px(slide["padding-bottom"])
    )
    assert height <= CANVAS_HEIGHT, height


def test_title_slide_decoration_stays_within_the_margins_and_the_slide():
    layouts = _theme_text("wfc-layouts.css")
    after = _declarations(layouts, ".reveal .slides section.title::after")
    assert after["left"] == after["right"] == "var(--wfc-pad-x)"
    assert after["position"] == "absolute" and "space" in after["background"]
    assert _px(after["bottom"]) >= 24  # inside the slide, above its lower edge
    h1 = _declarations(layouts, ".reveal .slides section.title > h1")
    assert _px(_tokens()["wfc-fs-heading-slide"]) >= 72
    assert h1["font-size"] == "var(--wfc-fs-heading-slide)"


def test_callout_markers_are_drawn_with_css_inside_the_card():
    layouts = _theme_text("wfc-layouts.css")
    marker = _declarations(layouts, ".reveal .slides .enforced::before")
    assert marker["content"] == '""' and "\\25" not in layouts  # no glyph from a fallback font
    assert 28 <= _px(marker["width"]) <= 32 and marker["height"] == marker["width"]
    assert _px(marker["right"]) >= 16 and _px(marker["top"]) >= 8
    borders = {
        kind: _declarations(layouts, f".reveal .slides .{kind}::before")["border"]
        for kind in ("enforced", "probabilistic", "human")
    }
    assert [value.split()[1] for value in borders.values()] == ["solid", "dashed", "solid"]
    colours = {value.split()[2] for value in borders.values()}
    assert len(colours) == 3  # three distinct treatments


def test_diagram_slot_and_flow_use_the_available_space():
    layouts = _theme_text("wfc-layouts.css")
    image = _declarations(layouts, ".reveal .slides .imageblock.diagram img")
    assert _px(image["height"]) >= 0.8 * 520 and image["object-fit"] == "contain"
    node = _declarations(layouts, ".reveal .slides .flow li")
    assert node["font-size"] == "var(--wfc-fs-flow)" and node["overflow-wrap"] == "break-word"
    arrow = _declarations(layouts, ".reveal .slides .flow li:not(:last-child)::after")
    assert "var(--flow-gap)" in arrow["width"]  # arrows scale with the gap between the nodes


def test_repository_presentations_are_discovered_and_the_template_is_not():
    project = tool.Project()
    slugs = [presentation.slug for presentation in tool.discover(project.presentations)]
    assert "layout-reference" in slugs
    assert not any(slug.startswith("_") or slug in ("shared", "vendor") for slug in slugs)
    template = project.presentations / "_template"
    assert (template / "template.adoc").is_file() and (template / "assets").is_dir()
    assert (project.presentations / "Gemfile").is_file()
    assert (project.presentations / "README.adoc").is_file()


def test_shared_files_are_offline_and_free_of_private_paths():
    project = tool.Project()
    for name in tool.SHARED_REQUIRED:
        assert (project.shared / name).is_file(), name
    for path in sorted(project.shared.rglob("*")):
        if path.suffix in tool.SCANNED_SUFFIXES and path.is_file():
            assert tool.check_file(project.shared, path, frozenset()) == [], path
    sources = [*project.shared.rglob("*"), *project.presentations.glob("*/*.adoc")]
    sources += [project.presentations / "README.adoc", project.presentations / "Gemfile"]
    for path in sources:
        if not path.is_file() or "vendor" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert "/home/" not in text and "/Users/" not in text, path
        remote = re.findall(r"https?://[^\s\"')]+", text)
        allowed = ("http://www.w3.org/2000/svg", "https://rubygems.org", "http://127.0.0.1")
        assert all(url.startswith(allowed) for url in remote), (path, remote)


# --------------------------------------------------------------------------------------
# Integration: the real build (needs the Ruby toolchain)
# --------------------------------------------------------------------------------------


def _toolchain_problem() -> str | None:
    try:
        tool.verify_toolchain()
    except tool.ToolError as exc:
        return str(exc).splitlines()[0]
    return None


_TOOLCHAIN_PROBLEM = _toolchain_problem()


@pytest.mark.skipif(
    _TOOLCHAIN_PROBLEM is not None,
    reason=f"Ruby toolchain for presentations unavailable: {_TOOLCHAIN_PROBLEM}",
)
def test_real_build_of_the_layout_reference_passes_the_offline_check(tmp_path):
    project = tool.Project()
    tool.verify_inputs(project)
    out = tmp_path / "out"
    tool.build(project, out)
    presentations = tool.discover(project.presentations)
    assert tool.check_output(project, out, presentations) == []
    page = (out / "layout-reference" / "index.html").read_text(encoding="utf-8")
    assert "../shared/theme/wfc.css" in page and "../shared/theme/wfc-layouts.css" in page
    assert "../reveal.js/dist/reveal.js" in page and "../shared/js/wfc.js" in page
