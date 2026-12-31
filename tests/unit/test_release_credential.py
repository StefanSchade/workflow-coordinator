"""The ES-7 statuses credential: token file, prerequisite check, post-status and probe.

scripts/wfc_release_credential.py checks the token file the maintainer hands
over; scripts/wfc_release_q1.py reads it in ``post-status`` and ``probe`` only.
Everything is offline: GitHub is a fake behind the injected request seam of the
Q1 tool and the fetcher of scripts/wfc_release_facts.py. The token is an
obviously fake, recognisable string that must never appear in any output, argv,
environment of a subprocess or file the tools write.

The token files are real temporary files with real modes. Those that must be
*accepted* need a location outside every Git work tree: the pytest scratch is
configured outside the checkout for this suite (TMPDIR or --basetemp); where it
is not, those tests are skipped with that reason rather than reporting a false
refusal.
"""

from __future__ import annotations

import ast
import datetime
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


credential = _load("wfc_release_credential", SCRIPTS / "wfc_release_credential.py")
facts = _load("wfc_release_facts", SCRIPTS / "wfc_release_facts.py")
q1 = _load("wfc_release_q1_credential_under_test", SCRIPTS / "wfc_release_q1.py")

FAKE_TOKEN = "github_pat_FAKE0ES7credential0test0token0never0a0real0one"
READ_TOKEN = "github_pat_FAKE0read0token0for0variables0and0environments"
ACCOUNT = "release-status-bot"
OTHER = "someone-else"
REPO = "owner/project"
API = "https://api.github.com"
VERSION = "0.1.0b9"
SHA = "c" * 40
TODAY = datetime.date(2026, 12, 30)
WHEEL = f"workflow_coordinator-{VERSION}-py3-none-any.whl"
SDIST = f"workflow_coordinator-{VERSION}.tar.gz"


# ------------------------------------------------------------------ fixtures

@pytest.fixture
def handover(tmp_path: Path) -> Path:
    """A directory outside every Git work tree, as the maintainer's handover location."""
    directory = tmp_path / "handover"
    directory.mkdir(mode=0o700)
    if credential.work_tree_of(directory / "token") is not None:
        pytest.skip("the pytest scratch lies inside a Git work tree; run the suite with "
                    "TMPDIR (or --basetemp) outside the checkout and outside /tmp")
    return directory


def _token_file(directory: Path, content: str = FAKE_TOKEN + "\n", mode: int = 0o600,
                name: str = "es7-token") -> Path:
    path = directory / name
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def _refusal(path) -> credential.CredentialRefusal:
    with pytest.raises(credential.CredentialRefusal) as caught:
        credential.read_token_file(path)
    assert FAKE_TOKEN not in caught.value.detail and "FAKE0" not in caught.value.detail
    return caught.value


# ---------------------------------------------------------- the token file

@pytest.mark.parametrize("content", [FAKE_TOKEN, FAKE_TOKEN + "\n", f"  {FAKE_TOKEN}\n\n",
                                     FAKE_TOKEN + "\r\n"])
@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_an_owner_only_file_outside_every_work_tree_gives_the_token(handover, content, mode):
    path = _token_file(handover, content, mode)
    token, checked = credential.read_token_file(path)
    assert token == FAKE_TOKEN
    assert checked.path == Path(os.path.realpath(path))
    assert (checked.device, checked.inode) == (os.stat(path).st_dev, os.stat(path).st_ino)


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644, 0o620, 0o602, 0o700 | 0o040])
def test_a_file_group_or_others_may_access_is_refused(handover, mode):
    refusal = _refusal(_token_file(handover, mode=mode))
    assert refusal.code == "token_file_permissions" and f"{mode & 0o7777:04o}" in refusal.detail


def test_a_symbolic_link_is_refused_even_to_a_safe_file(handover):
    target = _token_file(handover)
    link = handover / "link"
    link.symlink_to(target)
    assert _refusal(link).code == "token_file_symlink"


def test_a_directory_or_a_fifo_is_not_a_regular_file(handover):
    directory = handover / "dir"
    directory.mkdir(mode=0o700)
    assert _refusal(directory).code == "token_file_not_regular"
    if hasattr(os, "mkfifo"):
        fifo = handover / "fifo"
        os.mkfifo(fifo, 0o600)
        assert _refusal(fifo).code == "token_file_not_regular"


def test_a_file_with_a_second_hard_link_is_refused(handover):
    path = _token_file(handover)
    os.link(path, handover / "second-name")
    assert _refusal(path).code == "token_file_hard_linked"


def test_a_missing_file_is_refused(handover):
    assert _refusal(handover / "absent").code == "token_file_missing"


def test_a_file_of_another_owner_is_refused(handover, monkeypatch):
    path = _token_file(handover)
    owner = os.stat(path).st_uid
    monkeypatch.setattr(credential.os, "geteuid", lambda: owner + 1)
    assert _refusal(path).code == "token_file_foreign_owner"


@pytest.mark.parametrize("entry", ["directory", "file"])
def test_a_file_inside_a_git_work_tree_is_refused(tmp_path, entry):
    tree = tmp_path / "some-checkout"
    (tree / "sub").mkdir(parents=True)
    if entry == "directory":
        (tree / ".git").mkdir()
    else:   # a linked worktree or a submodule has a `.git` file
        (tree / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    path = _token_file(tree / "sub")
    refusal = _refusal(path)
    assert refusal.code == "token_file_in_work_tree"
    assert path.exists()


def test_a_link_in_the_directory_chain_cannot_hide_a_work_tree(tmp_path, handover):
    tree = tmp_path / "checkout"
    tree.mkdir()
    (tree / ".git").mkdir()
    (handover / "inside").symlink_to(tree, target_is_directory=True)
    path = _token_file(tree, name="token")
    assert _refusal(handover / "inside" / path.name).code == "token_file_in_work_tree"


@pytest.mark.parametrize("content", ["", "\n", "   \n\t\n"])
def test_an_empty_file_is_refused(handover, content):
    assert _refusal(_token_file(handover, content)).code == "token_file_empty"


@pytest.mark.parametrize("content", [
    f"{FAKE_TOKEN}\nsecond line\n", f"{FAKE_TOKEN} trailing words\n",
    f"export WFC_RELEASE_STATUS_TOKEN={FAKE_TOKEN} x\n", f"{FAKE_TOKEN}\x00\n",
    f"{FAKE_TOKEN}é\n", "x" * (credential.MAX_TOKEN_FILE_BYTES + 1),
])
def test_anything_beyond_one_token_and_whitespace_is_refused(handover, content):
    assert _refusal(_token_file(handover, content)).code == "token_file_malformed"


def test_the_registered_file_must_still_be_the_same_file(handover):
    path = _token_file(handover)
    checked = credential.inspect_token_file(path)
    assert credential.still_registered(path, checked.device, checked.inode) == checked
    # a new file of the same name is another file (created while the old one still
    # holds its inode, so the inode cannot be reused)
    os.replace(_token_file(handover, name="renewed"), path)
    with pytest.raises(credential.CredentialRefusal) as caught:
        credential.still_registered(path, checked.device, checked.inode)
    assert caught.value.code == "token_file_changed"


def test_mask_replaces_every_occurrence_and_ignores_an_empty_secret():
    text = f"Bearer {FAKE_TOKEN} and {FAKE_TOKEN}"
    assert credential.mask(text, FAKE_TOKEN) == "Bearer *** and ***"
    assert credential.mask(text, None, "") == text


@pytest.mark.parametrize("text, expected", [
    ("2027-01-31 12:00:00 UTC", datetime.date(2027, 1, 31)),
    ("2027-01-31 12:00:00 +0100", datetime.date(2027, 1, 31)),
    ("2027-01-31", datetime.date(2027, 1, 31)),
    ("2027-02-30 00:00:00 UTC", None), ("next tuesday", None), ("", None), (None, None),
])
def test_the_expiry_text_is_read_as_a_date_or_not_at_all(text, expected):
    assert credential.parse_expiry(text) == expected


# --------------------------------------------------- the GitHub prerequisites

def _json(status: int, data, headers: dict | None = None):
    return status, dict(headers or {}), json.dumps(data).encode()


class GitHubReads:
    """The GET endpoints the prerequisite check reads, answered by the token they carry."""

    def __init__(self, change: dict | None = None):
        self.routes = {
            ("/user", FAKE_TOKEN): _json(200, {"login": ACCOUNT}, {
                "github-authentication-token-expiration": "2027-01-31 12:00:00 UTC"}),
            ("/user", None): _json(401, {"message": "Requires authentication"}),
            (f"/repos/{REPO}/commits/main/statuses?per_page=1", FAKE_TOKEN): _json(200, []),
            (f"/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT", READ_TOKEN):
                _json(200, {"name": "WFC_RELEASE_STATUS_ACCOUNT", "value": ACCOUNT}),
            (f"/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT", None):
                _json(401, {"message": "Requires authentication"}),
            (f"/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT", FAKE_TOKEN):
                _json(403, {"message": "Resource not accessible by personal access token"}),
            (f"/repos/{REPO}/environments/pypi", READ_TOKEN): _json(200, {
                "name": "pypi", "protection_rules": [{"type": "required_reviewers", "reviewers": [
                    {"type": "User", "reviewer": {"login": "the-maintainer"}}]}]}),
            (f"/repos/{REPO}/environments/pypi", None): _json(403, {"message": "Forbidden"}),
        }
        self.routes.update(change or {})
        self.requests: list = []

    def __call__(self, request):
        self.requests.append(request)
        headers = dict(request.headers)
        bearer = headers.get("Authorization", "").removeprefix("Bearer ") or None
        assert request.url.startswith(API), request.url
        path = request.url[len(API):]
        answer = self.routes.get((path, bearer)) or _json(404, {"message": "Not Found"})
        return facts.Response(*answer)


def _items(reads: GitHubReads, *, read_token: str | None = READ_TOKEN,
           account: str | None = ACCOUNT, today: datetime.date = TODAY) -> dict:
    items = credential.check_prerequisites(
        token_reader=facts.Reader(reads, token=FAKE_TOKEN, repository=REPO),
        read_reader=facts.Reader(reads, token=read_token, repository=REPO),
        status_account=account, today=today)
    for item in items:
        assert FAKE_TOKEN not in item.detail and READ_TOKEN not in item.detail
    return {item.code or item.name: item for item in items}


def _states(items: dict) -> dict:
    return {key: item.state for key, item in items.items()}


def test_every_prerequisite_is_satisfied_only_by_what_was_read():
    items = credential.check_prerequisites(
        token_reader=facts.Reader(GitHubReads(), token=FAKE_TOKEN, repository=REPO),
        read_reader=facts.Reader(GitHubReads(), token=READ_TOKEN, repository=REPO),
        status_account=ACCOUNT, today=TODAY)
    assert [i.state for i in items] == [credential.SATISFIED] * 5
    text = " ".join(i.detail for i in items)
    assert ACCOUNT in text and "2027-01-31" in text and "the-maintainer" in text
    assert "write permission shows only at the first post" in text


def test_an_unaccepted_token_fails_and_nothing_else_is_read_with_it():
    reads = GitHubReads({("/user", FAKE_TOKEN): _json(401, {"message": "Bad credentials"})})
    items = _items(reads)
    assert items["credential_invalid"].state == credential.FAILED
    assert not any("statuses" in r.url for r in reads.requests)


def test_a_token_that_does_not_reach_the_repository_fails():
    route = (f"/repos/{REPO}/commits/main/statuses?per_page=1", FAKE_TOKEN)
    for status in (403, 404):
        items = _items(GitHubReads({route: _json(status, {"message": "Not Found"})}))
        assert items["credential_repository_unreachable"].state == credential.FAILED


def test_a_transport_failure_is_unreadable_and_never_satisfied():
    def broken(request):
        raise facts.FetchError(f"{request.url}: connection refused")
    items = credential.check_prerequisites(
        token_reader=facts.Reader(broken, token=FAKE_TOKEN, repository=REPO),
        read_reader=facts.Reader(broken, token=None, repository=REPO),
        status_account=ACCOUNT, today=TODAY)
    assert credential.SATISFIED not in {i.state for i in items}
    assert {i.code for i in items} >= {"credential_unreadable", "status_account_unreadable",
                                       "environment_unreadable"}


def test_the_variable_is_unset_different_or_unreadable_and_never_assumed():
    route = (f"/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT", READ_TOKEN)
    unset = _items(GitHubReads({route: _json(404, {"message": "Not Found"})}))
    assert unset["status_account_unset"].state == credential.FAILED
    other = _items(GitHubReads({route: _json(200, {"value": OTHER})}))
    assert other["status_account_mismatch"].state == credential.FAILED
    # without the read token (the statuses token has no Variables permission): unreadable
    unread = _items(GitHubReads(), read_token=None)
    item = unread["status_account_unreadable"]
    assert item.state == credential.UNREADABLE and item.carriable
    assert unread["environment_unreadable"].carriable


@pytest.mark.parametrize("user_answer", [
    _json(401, {"message": "Bad credentials"}),
    _json(500, {"message": "Server Error"}),
    _json(403, {"message": "API rate limit exceeded"}),
])
def test_the_variable_is_never_satisfied_when_the_token_login_was_not_read(user_answer):
    reads = GitHubReads({("/user", FAKE_TOKEN): user_answer})
    # the variable equals the order's account, but the token's login was never read
    variable = [i for i in _items(reads).values() if "repository variable" in i.name]
    assert [i.state for i in variable] == [credential.UNREADABLE]
    assert variable[0].code == "status_account_unreadable" and not variable[0].carriable
    # a variable naming another login than the order's account fails, naming the order
    route = (f"/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT", READ_TOKEN)
    other = _items(GitHubReads({("/user", FAKE_TOKEN): user_answer,
                                route: _json(200, {"value": OTHER})}))
    item = other["status_account_mismatch"]
    assert item.state == credential.FAILED and "the token belongs to" not in item.detail
    # without the order's account nothing is compared either
    bare = _items(reads, account=None)
    assert bare["status_account_unreadable"].state == credential.UNREADABLE


@pytest.mark.parametrize("user_answer", [
    _json(401, {"message": "Bad credentials"}),
    _json(500, {"message": "Server Error"}),
])
def test_the_probe_prints_no_ok_line_for_the_variable_when_the_login_was_not_read(
        tmp_path, handover, capsys, user_answer):
    calls: list = []
    reads = GitHubReads({("/user", FAKE_TOKEN): user_answer})
    assert _probe(_probe_context(tmp_path, reads, calls), _token_file(handover)) == 1
    out = _never_leaked(capsys, calls)
    assert "equals the token's login" in out
    assert not [ln for ln in out.splitlines()
                if ln.startswith("ok") and "repository variable" in ln]


def test_the_token_login_must_be_the_account_of_the_release_order():
    items = _items(GitHubReads(), account=OTHER)
    assert items["credential_login_mismatch"].state == credential.FAILED


def test_the_environment_without_a_required_reviewer_fails():
    route = (f"/repos/{REPO}/environments/pypi", READ_TOKEN)
    items = _items(GitHubReads({route: _json(200, {"protection_rules": []})}))
    assert items["environment_reviewer_missing"].state == credential.FAILED


def test_the_expiry_is_read_from_the_header_and_a_near_one_fails():
    soon = _items(GitHubReads(), today=datetime.date(2027, 1, 29))
    assert soon["credential_expiring"].state == credential.FAILED
    none = _items(GitHubReads({("/user", FAKE_TOKEN): _json(200, {"login": ACCOUNT})}))
    assert none["credential_expiry_unreported"].state == credential.UNREADABLE
    odd = _items(GitHubReads({("/user", FAKE_TOKEN): _json(200, {"login": ACCOUNT}, {
        "github-authentication-token-expiration": "soon"})}))
    assert odd["credential_expiry_unrecognised"].carriable


def test_each_token_goes_only_to_the_api_and_only_by_its_own_reader():
    reads = GitHubReads()
    _items(reads)
    for request in reads.requests:
        authorization = dict(request.headers).get("Authorization", "")
        if request.url.endswith("/user") or "/statuses" in request.url:
            assert authorization == f"Bearer {FAKE_TOKEN}"
        else:
            assert authorization == f"Bearer {READ_TOKEN}"


# ----------------------------------------------------------- the probe (q1)

def _probe_context(tmp_path: Path, reads, calls: list, *, environ: dict | None = None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "codex"):
        (bin_dir / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)

    def run(argv, *, cwd=None, env=None, timeout=None, input_text=None):
        calls.append(([str(a) for a in argv], dict(env or {}), input_text))
        if [str(a) for a in argv[:2]] == ["git", "config"]:
            return q1.Result(1, "", "")
        return q1.Result(0, "OK\n", "")

    base = {"PATH": str(bin_dir), "HOME": str(tmp_path / "h"), "XDG_STATE_HOME": str(state),
            q1.DEFAULT_STATUS_TOKEN_ENV: FAKE_TOKEN, q1.DEFAULT_READ_TOKEN_ENV: READ_TOKEN}
    return q1.Context(run=run, environ={**base, **(environ or {})}, fetcher=reads,
                      today=lambda: TODAY)


def _probe(ctx, token_file, *extra):
    argv = ["probe", "--github-repo", REPO, "--status-account", ACCOUNT]
    if token_file is not None:
        argv += ["--token-file", str(token_file)]
    return q1.main([*argv, *extra], ctx)


def _never_leaked(capsys, calls) -> str:
    out = capsys.readouterr()
    assert FAKE_TOKEN not in out.out + out.err and READ_TOKEN not in out.out + out.err
    for argv, env, stdin in calls:
        assert not any(FAKE_TOKEN in a or READ_TOKEN in a for a in argv)
        assert FAKE_TOKEN not in json.dumps(env) and READ_TOKEN not in json.dumps(env)
        assert stdin is None or FAKE_TOKEN not in stdin
    return out.out


def test_the_probe_with_the_token_file_reports_each_prerequisite(tmp_path, handover, capsys):
    calls: list = []
    reads = GitHubReads()
    code = _probe(_probe_context(tmp_path, reads, calls), _token_file(handover))
    out = _never_leaked(capsys, calls)
    assert code == 0, out
    assert "ok       ES-7 token file" in out and f"login {ACCOUNT}" in out
    assert "expires 2027-01-31" in out and "probe passed" in out
    assert {r.url for r in reads.requests} == {
        f"{API}/user", f"{API}/repos/{REPO}/commits/main/statuses?per_page=1",
        f"{API}/repos/{REPO}/actions/variables/WFC_RELEASE_STATUS_ACCOUNT",
        f"{API}/repos/{REPO}/environments/pypi"}
    # the provider calls of the probe got no credential in their environment
    assert calls and all(q1.DEFAULT_STATUS_TOKEN_ENV not in env for _, env, _ in calls)


def test_an_unreadable_item_fails_the_probe_unless_the_order_carries_it(tmp_path, handover,
                                                                        capsys):
    calls: list = []
    token_file = _token_file(handover)
    ctx = _probe_context(tmp_path, GitHubReads(), calls,
                         environ={q1.DEFAULT_READ_TOKEN_ENV: ""})
    assert _probe(ctx, token_file) == 1
    out = _never_leaked(capsys, calls)
    assert "UNREAD   repository variable WFC_RELEASE_STATUS_ACCOUNT" in out
    assert "not satisfied" in out and "probe refused: 2 check(s) failed" in out
    assert _probe(ctx, token_file, "--settings-confirmed") == 0
    out = _never_leaked(capsys, calls)
    assert "carried by the release order's settings sentence, not satisfied" in out
    assert "probe passed" in out


def test_the_settings_sentence_never_carries_a_failed_or_an_invalid_token(tmp_path, handover,
                                                                         capsys):
    calls: list = []
    reads = GitHubReads({("/user", FAKE_TOKEN): _json(401, {"message": "Bad credentials"})})
    ctx = _probe_context(tmp_path, reads, calls)
    assert _probe(ctx, _token_file(handover), "--settings-confirmed") == 1
    assert "REFUSED  ES-7 token accepted by GitHub [credential_invalid]" in \
        _never_leaked(capsys, calls)


def test_an_unsafe_token_file_is_refused_before_any_github_read(tmp_path, handover, capsys):
    calls: list = []
    reads = GitHubReads()
    ctx = _probe_context(tmp_path, reads, calls)
    assert _probe(ctx, _token_file(handover, mode=0o644)) == 1
    out = _never_leaked(capsys, calls)
    assert "REFUSED  ES-7 token file [token_file_permissions]" in out
    assert reads.requests == []


def test_the_probe_without_a_token_file_says_what_it_did_not_check(tmp_path, capsys):
    calls: list = []
    reads = GitHubReads()
    assert _probe(_probe_context(tmp_path, reads, calls), None) == 0
    out = _never_leaked(capsys, calls)
    assert "not checked: the ES-7 statuses credential" in out and "probe passed" in out
    assert reads.requests == []


# ----------------------------------------------------- post-status (q1)

def _q1_root(tmp_path: Path) -> Path:
    root = tmp_path / "q1-root"
    (root / q1.FILES_DIR).mkdir(parents=True)
    files = {}
    for kind, name in (("wheel", WHEEL), ("sdist", SDIST)):
        data = f"the {kind}".encode()
        (root / q1.FILES_DIR / name).write_bytes(data)
        files[kind] = {"filename": name, "sha256": hashlib.sha256(data).hexdigest(), "url": None}
    manifest = {"schema_version": 1, "version": VERSION, "tag": f"v{VERSION}",
                "tagged_commit": SHA, "status": "q1_launched", "resources": [],
                "files": files, "variants": {"A": {}, "B": {}}}
    (root / q1.MANIFEST_NAME).write_text(q1.canonical_json(manifest), encoding="utf-8")
    return root


class StatusesApi:
    """GET the statuses of the commit, POST one as ``ACCOUNT``; a refusal echoes the header."""

    def __init__(self, post_status: int = 201, raise_on_post: bool = False):
        self.post_status = post_status
        self.raise_on_post = raise_on_post
        self.calls: list = []

    def __call__(self, method, url, headers, body=None):
        self.calls.append((method, url, dict(headers), body))
        if method == "GET" and url == f"{API}/repos/{REPO}/commits/{SHA}/statuses?per_page=100":
            return 200, {}, b"[]"
        if method == "POST" and url == f"{API}/repos/{REPO}/statuses/{SHA}":
            if self.raise_on_post:
                raise q1.Refusal("request_failed", f"POST {url}: {headers['Authorization']}")
            if self.post_status != 201:
                return self.post_status, {}, json.dumps(
                    {"message": f"Resource not accessible: {headers['Authorization']}"}).encode()
            posted = json.loads(body)
            return 201, {}, json.dumps({**posted, "creator": {"login": ACCOUNT}}).encode()
        return 404, {}, b"{}"


def _post_status(root: Path, api: StatusesApi, *extra: str, environ: dict | None = None):
    argv = ["post-status", "--root", str(root), "--state", "pending", "--status-account",
            ACCOUNT, "--github-repo", REPO, *extra]
    return q1.main(argv, q1.Context(request=api, environ=environ or {"PATH": "/usr/bin:/bin"}))


def _files_under(*roots: Path) -> bytes:
    return b"".join(p.read_bytes() for r in roots for p in sorted(r.rglob("*")) if p.is_file())


def test_post_status_reads_the_token_file_itself_and_never_shows_the_token(
        tmp_path, handover, capsys):
    root, api = _q1_root(tmp_path), StatusesApi()
    before = (root / q1.MANIFEST_NAME).read_bytes()
    assert _post_status(root, api, "--token-file", str(_token_file(handover))) == 0
    out = capsys.readouterr()
    assert FAKE_TOKEN not in out.out + out.err and "posted `pending`" in out.out
    assert [c[2].get("Authorization") for c in api.calls] == [f"Bearer {FAKE_TOKEN}"] * 2
    assert all(c[1].startswith(API) for c in api.calls)
    # nothing written: the manifest is unchanged and no file of the root holds the token
    assert (root / q1.MANIFEST_NAME).read_bytes() == before
    assert FAKE_TOKEN.encode() not in _files_under(root)


def test_post_status_dry_run_with_the_token_file_names_the_source_only(tmp_path, handover,
                                                                       capsys):
    root, api = _q1_root(tmp_path), StatusesApi()
    assert _post_status(root, api, "--token-file", str(_token_file(handover)), "--dry-run") == 0
    out = capsys.readouterr()
    assert "token: the token file is read and checked; nothing was posted" in out.out
    assert FAKE_TOKEN not in out.out + out.err
    assert [c[0] for c in api.calls] == ["GET"]


@pytest.mark.parametrize("mode, code", [(0o640, "token_file_permissions"),
                                        (0o604, "token_file_permissions")])
def test_post_status_refuses_an_unsafe_token_file_before_any_request(tmp_path, handover, capsys,
                                                                      mode, code):
    root, api = _q1_root(tmp_path), StatusesApi()
    assert _post_status(root, api, "--token-file", str(_token_file(handover, mode=mode))) == 1
    err = capsys.readouterr().err
    assert f"refused ({code})" in err and FAKE_TOKEN not in err and api.calls == []


def test_post_status_refuses_a_token_file_in_a_work_tree_or_a_link(tmp_path, handover, capsys):
    root, api = _q1_root(tmp_path), StatusesApi()
    tree = tmp_path / "checkout"
    tree.mkdir()
    (tree / ".git").mkdir()
    assert _post_status(root, api, "--token-file", str(_token_file(tree))) == 1
    assert "refused (token_file_in_work_tree)" in capsys.readouterr().err
    (handover / "link").symlink_to(_token_file(handover))
    assert _post_status(root, api, "--token-file", str(handover / "link")) == 1
    assert "refused (token_file_symlink)" in capsys.readouterr().err
    assert api.calls == []


def test_post_status_takes_one_token_source_only(tmp_path, handover, capsys):
    root, api = _q1_root(tmp_path), StatusesApi()
    assert _post_status(root, api, "--token-file", str(_token_file(handover)),
                        "--token-env", "SOME_VARIABLE") == 1
    assert "refused (token_source_ambiguous)" in capsys.readouterr().err and api.calls == []


def test_post_status_with_the_environment_variable_still_works(tmp_path, capsys):
    root, api = _q1_root(tmp_path), StatusesApi()
    environ = {"PATH": "/usr/bin:/bin", "OTHER_NAME": FAKE_TOKEN}
    assert _post_status(root, api, "--token-env", "OTHER_NAME", environ=environ) == 0
    assert FAKE_TOKEN not in capsys.readouterr().out
    assert _post_status(root, StatusesApi(), environ={"PATH": "/usr/bin:/bin"}) == 1
    assert "refused (token_missing)" in capsys.readouterr().err


@pytest.mark.parametrize("api", [StatusesApi(post_status=403), StatusesApi(raise_on_post=True)])
def test_a_refused_or_failed_post_masks_the_token_in_the_refusal(tmp_path, handover, capsys,
                                                                 api):
    root = _q1_root(tmp_path)
    assert _post_status(root, api, "--token-file", str(_token_file(handover))) == 1
    err = capsys.readouterr().err
    assert FAKE_TOKEN not in err and "***" in err
    assert "refused (status_post_failed)" in err or "refused (request_failed)" in err


# ------------------------------------------------------------- no handover

class _Callers(ast.NodeVisitor):
    def __init__(self):
        self.stack: list[str] = []
        self.found: set[str] = set()

    def visit_FunctionDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node):
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
        if name == "read_token_file":
            self.found.add(self.stack[0] if self.stack else "<module>")
        self.generic_visit(node)


def test_only_post_status_and_the_probe_read_the_token_file():
    callers = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        visitor = _Callers()
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        if visitor.found:
            callers[path.name] = visitor.found
    assert callers == {"wfc_release_q1.py": {"status_token", "run_credential_probe"}}
    # the closure checks and removes the registered file, but never reads its content
    closure = (SCRIPTS / "wfc_release_closure.py").read_text(encoding="utf-8")
    assert "read_token_file" not in closure and "inspect_token_file" in closure


def test_no_subprocess_of_the_q1_tool_gets_a_credential_variable():
    ctx = q1.Context(environ={"PATH": "/bin", q1.DEFAULT_STATUS_TOKEN_ENV: FAKE_TOKEN,
                              q1.DEFAULT_READ_TOKEN_ENV: READ_TOKEN})
    environment = ctx.clean_environ(TMPDIR="/scratch")
    assert environment == {"PATH": "/bin", "TMPDIR": "/scratch"}
    assert q1.DEFAULT_READ_TOKEN_ENV == facts.DEFAULT_TOKEN_ENV


def test_no_option_takes_the_token_itself():
    parser = q1.build_parser()
    actions = parser._subparsers._group_actions[0].choices
    for command in ("post-status", "probe"):
        options = {o for a in actions[command]._actions for o in a.option_strings}
        assert not {o for o in options if o.startswith("--token")} - {"--token-env",
                                                                      "--token-file"}
