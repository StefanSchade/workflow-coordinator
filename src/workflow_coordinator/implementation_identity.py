"""Identity of the executing package and its reviewed bundled resources."""
from __future__ import annotations

import hashlib
from importlib.resources import files as resource_files
import subprocess
from pathlib import Path

VERSION = "0.1.0b4"
RESOURCE_DIGESTS = {
    "agent_operating_contract_v7.txt": "c0de977e8d761c2071ad683fe756d314b05bae9f8909ae1e59d81a8d09a1003b",
    "roles/reviewer.txt": "e53062e41522a4fa7fc12ee8139e7ba842cc2f9e32e7f7c5a5f8013df99f7d4e",
    "roles/simple-self-check.txt": "7b5436e7998c955b0ed06812fdfb575d27eed4879334d154f84c2b9b3c7e97cb",
    "roles/worker.txt": "179656ee9824c91c151c7edb7284ab848067a28fc575b1e0fe5549df8a99daab",
}


# The fields of an identity record that authorize anything: the version, the
# implementation tree digest and the reviewed resource digests. ``source_commit``
# is provenance only -- where the bytes came from, not which bytes they are --
# so a checkout whose HEAD moved but whose package bytes did not is the same
# authorized implementation.
AUTHORIZATION_IDENTITY_FIELDS = ('version', 'implementation_tree_sha256', 'resources')


def same_authorized_implementation(recorded: object, current: object) -> bool:
    """Whether two identity records name the same authorized implementation.

    The one comparison used wherever an identity is compared for authorization
    or recovery (launch re-verification, ``wfc resume`` and its preview). Pure:
    it reads only the fields in ``AUTHORIZATION_IDENTITY_FIELDS`` and ignores
    every other key, ``source_commit`` included, so records written before and
    after this separation compare alike. Fails closed: anything that is not a
    mapping, or lacks one of the fields on either side, is not the same.
    """
    if not isinstance(recorded, dict) or not isinstance(current, dict):
        return False
    return all(
        field in recorded and field in current and recorded[field] == current[field]
        for field in AUTHORIZATION_IDENTITY_FIELDS
    )


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc', '.pyo'))


def _source_commit(root: Path, files: list[Path]) -> str | None:
    # Only a checkout with precisely the committed package bytes can establish
    # this fact. Installed wheels and exported archives have no such proof.
    if root.parent.name != 'src':
        return None
    repo = root.parent.parent
    def git(*args: str) -> bytes:
        return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL)
    try:
        if Path(git('rev-parse', '--show-toplevel').decode().strip()).resolve() != repo.resolve():
            return None
        if git('status', '--porcelain', '--untracked-files=all'):
            return None
        commit = git('rev-parse', '--verify', 'HEAD').decode().strip()
        paths = git('ls-tree', '-r', '--name-only', commit, '--', 'src/workflow_coordinator').decode().splitlines()
        relative = {str(p.relative_to(repo)) for p in files}
        if relative != set(paths):
            return None
        for path in paths:
            if (repo / path).read_bytes() != git('show', f'{commit}:{path}'):
                return None
        return commit
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return None


def implementation_identity() -> dict:
    root = Path(str(resource_files('workflow_coordinator'))).resolve()
    for name, expected in RESOURCE_DIGESTS.items():
        path = root / 'resources' / name
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as error:
            raise RuntimeError(f'Cannot read reviewed resource {name}: {error}') from error
        if actual != expected:
            raise RuntimeError(f'Reviewed resource digest mismatch: {name}')
    files = _files(root)
    digest = hashlib.sha256()
    for path in files:
        name = path.relative_to(root).as_posix().encode('utf-8')
        data = path.read_bytes()
        digest.update(len(name).to_bytes(8, 'big'))
        digest.update(name)
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    return {'version': VERSION, 'source_commit': _source_commit(root, files),
            'implementation_tree_sha256': digest.hexdigest(), 'resources': dict(RESOURCE_DIGESTS)}
