"""Sync the bundled corpus snapshot from the authoritative workspace corpus.

The Python port of ``fuaran-ts/packages/conformance/scripts/sync-corpus.mjs``.

The authoritative corpus lives in the workspace repo at ``../wire-format-fixtures``
(relative to this repo's root — the canonical side-by-side workspace layout). F#
is the sole generator (``--emit-corpus``); this script clean-copies the
certification payload set (``manifest.json``, ``schema.json``, ``idl.json``,
``render-fidelity.json``, ``render-text.json``, ``a11y-contract.json``, ``nodes/``, ``ops/``,
``reject/``, ``lenient/``,
``envelope/``, ``elicitation/``, ``markdown/``, ``style-observer/``, ``apply/``) into this repo's
``conformance/corpus/`` snapshot. The ``conformance/`` tooling subdirectory of
the authority (its in-house cross-host gate) is intentionally NOT copied, and
neither are the ``dag/`` / ``merge-conformance/`` / ``chain/`` sub-corpora —
each carries its own manifest, its own suite, and its own skip guard keyed to
that manifest, so a checkout without them skips cleanly.

``markdown/`` and ``render-fidelity.json`` ARE copied, and were not before. The
suites that read them guard on the CORE manifest rather than on the file they
actually open (``tests/test_markdown_corpus.py``'s two non-vacuity assertions),
so a checkout carrying only the snapshot ran them against an empty fixture list
and went RED rather than skipping. Copying them makes the snapshot the whole of
what those suites need, which is the durable form of the fix. ``a11y-contract.json``
joined for the same reason (Phase 1920): ``tests/test_render_a11y_corpus.py`` reads its
vectors, so a worktree gate — which resolves no side-by-side authority and falls back
to this snapshot — needed ``FUARAN_WIRE_FIXTURES`` set to pass without it.

Run after any corpus regeneration (fuaran's ``--emit-corpus``), then commit the
snapshot with the repo. ``tests/test_corpus_sync.py`` fails the suite if the
committed snapshot drifts from the authority. The snapshot also makes
``fuaran-py`` standalone-testable: when the authority is absent (a lone
``fuaran-py`` checkout) the test suite falls back to reading it (see
``tests/_corpus.py``).

Usage::

    python conformance/sync_corpus.py
    python conformance/sync_corpus.py <path-to-wire-format-fixtures>
    python conformance/sync_corpus.py --stamp
    python conformance/sync_corpus.py --check-payload
    python conformance/sync_corpus.py --check
    python conformance/sync_corpus.py --check --remote
    python conformance/sync_corpus.py --check <path-to-wire-format-fixtures>
    python conformance/sync_corpus.py --declare
    python conformance/sync_corpus.py --declare <path-to-wire-format-fixtures>

The authority is resolved by the repository's one resolver
(``src/fuaran_ui/conformance/corpus_root.py``, loaded by path so this script needs
no installed package): the optional path argument, else ``FUARAN_WIRE_FIXTURES``,
else ``../wire-format-fixtures``. A named root holding no ``manifest.json`` is
REFUSED, exit 1 — never ignored: from a git worktree, falling back would sync from
the shared primary clone the override exists to leave alone.

The estate declaration and ``--declare``
----------------------------------------

``--declare`` (re)writes this snapshot's per-file records into the authority's
own ``copies.json`` — the estate's generated-cross-repo-copy registry that
``roadmapctl copies <workspace-root>`` projects on every sweep as
``RM-COPY-STALE``, quoting the regenerating command verbatim. The record set is
derived from the same payload list ``sync`` copies, so the declaration cannot
drift from what is actually bundled; a hand-kept list would be exactly the
hand-kept copy the registry exists to remove.

``fuaran-ts`` declares into the SAME file, so this step MERGES: it replaces only
the records whose copy lives under this snapshot and leaves every other record
untouched. Both writers emit identical byte formatting, so whichever runs second
does not re-churn the other's rows.

What this buys over the two guards above: both of them live on ONE side of the
copy and can only see their own checkout, so a corpus commit nobody re-synced is
invisible until someone runs that host's suite. The sweep holds every repo at
once and names the stale files with the command that fixes them, before anyone
inherits a red gate they did not cause.

The provenance sentinel and ``--check``
---------------------------------------

``conformance/corpus/snapshot.json`` records the authority commit the snapshot was
taken from::

    {"authorityCommit": "<40 lowercase hex>", "kind": "corpusSnapshot"}

**A sync writes only what changed.** When the snapshot already holds exactly the
authority's files, byte for byte, the sync leaves ``snapshot.json`` alone, so an
authority commit touching no bundled file makes no commit here. The recorded commit
can therefore be behind the authority's HEAD while every file is current. It is
rewritten all the same when it does not stand: when it is missing, null or
malformed, or names a commit the authority cannot resolve or no longer descends
from.

``--stamp`` syncs and ALWAYS records the authority's HEAD. A release runs it. It
refuses, exit ``1`` and nothing written, an authority whose HEAD cannot be read.

``--check-payload`` compares the FILES and ignores the recorded commit, writing
nothing: exit ``0`` when the snapshot holds exactly the authority's files, ``2``
when any differs, is missing or is extra (each is named), ``1`` when it could not
compare. It answers "does this host certify against that corpus"; ``--check``
answers "may this be released".

``--check`` measures that record against the authority clone's HEAD and reports
the distance between them, without copying anything:

* exit ``0`` — the snapshot records the authority's current HEAD;
* exit ``2`` — the snapshot is BEHIND (or otherwise differs from) the authority;
* exit ``1`` — the check could not be made (no authority beside this checkout,
  the authority is not a git clone, or the snapshot carries no sentinel).

The ``1`` and ``2`` cases are kept apart deliberately. A check that reported
drift it had not measured would be the same vacuous green this guard exists to
prevent, read backwards. Both are non-zero, so a release gate that refuses on
any non-zero refuses both; only the wording distinguishes them.

Why this exists at all: a green CI run is not evidence that the release gesture
will pass. CI and the publish workflow each check the corpus out at HEAD, so a
snapshot that matched the authority when CI ran can be behind it minutes later
when the tag is cut — which is exactly what happened to the first ``v0.1.0``
tag, whose publish run failed the gated ``test_corpus_sync`` after the authority
moved twice. The distance is recomputed on the tagged tree, before that run.

**The comparison is by COMMIT, never by payload, and that has a cost worth
knowing before you cut a tag.** A corpus commit touching none of the copied
families — a README edit, a doc pointer, anything under a path ``sync`` does not
copy — still moves the authority's HEAD, so the recorded commit stops equalling
it and the release path refuses while the snapshot's bytes are correct. The
remedy is the **stamp**: run ``python conformance/sync_corpus.py --stamp`` and
commit what it writes, often ``corpus/snapshot.json`` and the capability manifest
that quotes it, alone. That commit is the snapshot recording which revision it was
last checked against, and it is an ordinary part of the release recipe rather than
a workaround for one. Between releases nothing asks for it.

The alternative — letting ``--check`` diff the payload instead — was considered and
is refused. The authority is a REPOSITORY, so "these bytes happen to match today's" is a
weaker claim than "this was taken from that revision", and it reads a snapshot
as current whenever the authority's change happened to miss the copied set. That
is the one state a release must not be able to enter without knowing.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

_HERE = Path(__file__).resolve()


def _load_resolver() -> ModuleType:
    """This checkout's corpus-root resolver, loaded by path (standard library only)."""
    path = _HERE.parents[1] / "src" / "fuaran_ui" / "conformance" / "corpus_root.py"
    spec = importlib.util.spec_from_file_location("_fuaran_py_corpus_root", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load the corpus-root resolver from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_RESOLVER = _load_resolver()

# The canonical sibling clone beside this checkout — the resolver's fallback.
AUTHORITY: Path = _RESOLVER.sibling_corpus_root()
SNAPSHOT = _HERE.parent / "corpus"

# The provenance sentinel: which authority commit this snapshot was taken from.
# It lives at the snapshot ROOT, outside every family directory, so the
# byte-identity guard in tests/test_corpus_sync.py (which compares the families
# and the three named top-level files) never sees it and needs no exclusion.
SENTINEL = SNAPSHOT / "snapshot.json"
SENTINEL_KIND = "corpusSnapshot"

_RESYNC_COMMAND = "python conformance/sync_corpus.py"
# What a release runs, and the remedy for a recorded commit that is behind.
_STAMP_COMMAND = f"{_RESYNC_COMMAND} --stamp"

# What ``--check --remote`` asks: the authority's own remote, and the branch every publishing
# workflow checks out. Named once so the question and its report cannot drift apart.
REMOTE = "origin"
REMOTE_BRANCH = "main"

# The `regen` clause the estate sweep quotes verbatim on a stale finding. Rooted at
# the workspace, because that is where the reader of a `roadmapctl copies` finding is.
_REGEN_COMMAND = f"cd Fuaran/Fuaran-UI/fuaran-py; {_RESYNC_COMMAND}"

# The estate copy registry the `--declare` step writes into, at the authority's root.
_COPIES_MANIFEST = "copies.json"

# JSON carries no comment syntax, so the header note the registry's readers need is a
# field. `roadmapctl copies` reads `kind`, `producer` and `records` and ignores anything
# else, so this rides along unmolested. Seeded once and then preserved verbatim by both
# writers, so a hand edit to it survives the next declare.
_COPIES_NOTE = (
    "GENERATED — do not hand-edit the records. Each bundled-corpus record is (re)written by "
    "the host that bundles the snapshot: fuaran-ts via `pnpm --filter @fuaran-ui/conformance "
    "declare-corpus`, fuaran-py via `python conformance/sync_corpus.py --declare`. Each writer "
    "replaces only the records whose copy lives under its own snapshot, so the two co-own this "
    "file without clobbering each other. fuaran-go and fuaran-rs are DELIBERATELY UNDECLARED: "
    "they bundle no snapshot and read this corpus directly from the workspace (their CI checks "
    "it out to ../wire-format-fixtures), so there is no copy of it that can go stale."
)

# The core certification families — the Node/TreeOp/reject/lenient/envelope set
# the schema + cross-host runner certify. Mirrors sync-corpus.mjs exactly.
#
# Phase 1752 — ``style-observer`` joins the payload because ``manifest.json`` is
# itself in the payload and now REFERENCES that directory. A snapshot carrying a
# manifest that lists files the snapshot does not hold is internally
# inconsistent: a standalone checkout enumerates the rows and then fails to open
# them, which reads as a broken host rather than as a partial copy. (The
# TypeScript sibling derives its payload directories from the manifest and so
# picks the family up with no edit at all; this list is the one that has to be
# told, which is the cost of the two not being derived from one source.)
#
# Phase 2171 - ``apply`` joins because this host now CERTIFIES the self-enumerated
# ``apply/limits-apply.json`` family (``tests/test_limits_apply.py``). Unlike the
# ``dag/`` / ``merge-conformance/`` precedent, that suite does not skip when its
# manifest is absent: a host that enforces a limit must not go green without the
# vectors that prove it, so the family travels with the snapshot.
#
# Phase 1938 - ``laws`` joins on the same footing: the evaluator certifies against the
# ``laws/dataframeParity`` family (``tests/test_dataframe_parity.py``), the reference's answers
# with a recorded producer, which replaced this host's own unproduced parity fixture.
#
# Phase 2296 - ``idl.json`` joins because this host's STRUCTURAL layer is generated from it
# (``src/fuaran_ui/schema/generate.py``). The generator reads the bundled copy, never the authority,
# so an offline checkout regenerates exactly the committed module; and a sync that moves it
# regenerates in the same run (``main`` below), so the IDL and its projection land together.
_FILES = (
    "manifest.json",
    "schema.json",
    "idl.json",
    "render-fidelity.json",
    "render-text.json",
    "a11y-contract.json",
)

# Phase 1960 - ``row-encode`` joins on the ``apply`` footing: ``tests/test_row_encode.py`` certifies
# the two row-cell encode refusals against it and does not skip without it.
#
# Phase 2381 - ``validate`` joins on the same footing: ``tests/test_validate_corpus.py`` certifies the
# pre-emit validator's findings against it and does not skip without it.
#
# Phase 2917 - ``custom-placeholder`` joins on the same footing:
# ``tests/test_custom_placeholder_corpus.py`` certifies the Custom placeholder against it.
_DIRS = (
    "nodes",
    "ops",
    "reject",
    "lenient",
    "envelope",
    "elicitation",
    "markdown",
    "markdown-streaming",
    "style-observer",
    "apply",
    "laws",
    "row-encode",
    "validate",
    "custom-placeholder",
    "limits",
)

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def regenerate(repo: Path) -> Path | None:
    """Regenerate ``repo``'s structural module from ``repo``'s bundled ``idl.json``.

    The generator is loaded BY PATH from the checkout being synced, never imported: an editable
    install made in one checkout is importable from every other, and the generator that ran would
    then be another tree's (the Phase 2225 class). Returns the path written, or ``None`` for a
    checkout that carries no generator (a bare snapshot holder, as the sync's own tests stand up).
    """
    schema = repo / "src" / "fuaran_ui" / "schema"
    if not (schema / "generate.py").is_file():
        return None
    spec = importlib.util.spec_from_file_location("_fuaran_py_generate", schema / "generate.py")
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load the structural generator from {schema / 'generate.py'}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    written: Path = module.generate(repo / "conformance" / "corpus" / "idl.json", schema / "generated.py")
    return written


def regenerate_manifest(repo: Path) -> Path | None:
    """Regenerate ``repo``'s published capability manifest after a re-sync (Phase 2418).

    The manifest is generated output (``fuaran_ui.conformance.host_capability``) whose
    ``corpusAuthority`` is provenance read from ``corpus/snapshot.json``. Restamping that one member
    (Phase 2301) left every other byte as it was, so a re-sync that moved anything else the generator
    reads left the manifest stale and ``tests/test_host_capability_manifest.py`` red until someone ran
    ``python -m fuaran_ui.conformance.host_capability --write`` by hand. The sync now runs that step.

    It runs in a fresh interpreter with ``repo``'s own ``src`` first on the path, so the generator and
    the structural layer it reads are the ones ``regenerate`` has just written in THIS checkout, never
    an editable install made from another tree. Returns the path written, or ``None`` for a checkout
    that carries no generator.
    """
    src = repo / "src"
    if not (src / "fuaran_ui" / "conformance" / "host_capability.py").is_file():
        return None
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(src), env.get("PYTHONPATH", "")) if p)
    done = subprocess.run(
        [sys.executable, "-m", "fuaran_ui.conformance.host_capability", "--write", "--repo", str(repo)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise SystemExit(f"capability manifest regeneration failed (exit {done.returncode}):\n{done.stderr.strip()}")
    return repo / "conformance" / "host-capability-manifest.json"


def _git(repo: Path, *args: str) -> str | None:
    """Run a read-only git command in ``repo``; ``None`` when it cannot answer.

    Every failure mode is folded into ``None`` on purpose — no git on PATH, the
    directory not being a clone, a shallow checkout that cannot resolve a commit.
    The callers turn ``None`` into "I could not measure this" rather than into a
    number, because a fabricated distance is worse than an absent one.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def authority_head(authority: Path) -> str | None:
    """The authority clone's HEAD commit, or ``None`` when it cannot be read."""
    sha = _git(authority, "rev-parse", "HEAD")
    return sha if sha is not None and _SHA_RE.match(sha) else None


def recorded_commit(sentinel: Path | None = None) -> str | None:
    """The authority commit the committed snapshot records, if it records one."""
    sentinel = SENTINEL if sentinel is None else sentinel
    try:
        payload = json.loads(sentinel.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    sha = payload.get("authorityCommit")
    return sha if isinstance(sha, str) and _SHA_RE.match(sha) else None


def remote_head(authority: Path) -> str | None:
    """The commit ``main`` points at on the authority's own remote RIGHT NOW, or ``None``.

    ``git ls-remote`` asks the remote and writes nothing - no fetch, no ref update - so it is safe
    against a clone this checkout must not modify, and it answers for the remote's ``main`` whether
    or not the clone has ever fetched it. ``None`` covers every way of not getting an answer
    (offline, no ``origin``, no ``main`` there); the caller reports it UNMEASURED.
    """
    listed = _git(authority, "ls-remote", REMOTE, f"refs/heads/{REMOTE_BRANCH}")
    if not listed:
        return None
    sha = listed.split()[0]
    return sha if _SHA_RE.match(sha) else None


def commits_behind(authority: Path, snapshot_sha: str, tip: str = "HEAD") -> int | None:
    """How many authority commits land after ``snapshot_sha``, up to ``tip``.

    ``None`` when the clone cannot answer — most commonly a shallow checkout
    (``actions/checkout`` defaults to depth 1), which holds HEAD but not the
    commit the snapshot names. Both workflows here therefore check the corpus
    out at full depth; where a caller has not, the check says the distance is
    unknown rather than guessing at it.
    """
    count = _git(authority, "rev-list", "--count", f"{snapshot_sha}..{tip}")
    if count is None or not count.isdigit():
        return None
    return int(count)


def _sentinel_text(head: str | None) -> str:
    return json.dumps({"authorityCommit": head, "kind": SENTINEL_KIND}, indent=2, sort_keys=True) + "\n"


def pin_stands(authority: Path, sentinel: Path) -> bool:
    """Whether the recorded commit may stay as it is.

    The sentinel must be exactly what ``write_sentinel`` writes for a commit the authority's
    HEAD descends from (or is). A missing, null or malformed pin fails, and so does one naming a
    commit the clone cannot resolve or whose history was rewritten away.
    """
    sha = recorded_commit(sentinel)
    return (
        sha is not None
        and sentinel.read_text(encoding="utf-8") == _sentinel_text(sha)
        and _git(authority, "merge-base", "--is-ancestor", sha, "HEAD") is not None
    )


def write_sentinel(authority: Path, sentinel: Path | None = None) -> str | None:
    """Record the authority commit this snapshot was taken from.

    A clone whose HEAD cannot be read records ``null`` rather than nothing: the
    snapshot is still a valid corpus, and ``--check`` reports honestly that it
    cannot tell how old it is. Silently omitting the field would make an
    unmeasurable snapshot indistinguishable from a fresh one.
    """
    sentinel = SENTINEL if sentinel is None else sentinel
    head = authority_head(authority)
    # newline="" — no platform translation. The repo pins LF (.gitattributes),
    # and a data artefact whose bytes depend on which host last re-synced is a
    # diff waiting to happen.
    sentinel.write_text(_sentinel_text(head), encoding="utf-8", newline="")
    return head


def sync(authority: Path | None = None, snapshot: Path | None = None, *, stamp: bool = False) -> bool:
    """Copy the payload and record the authority's commit; return whether anything was written.

    Nothing is written when the snapshot already holds the authority's files and the commit it
    records still stands (``pin_stands``). ``stamp`` records the authority's HEAD regardless.
    """
    authority = AUTHORITY if authority is None else Path(authority).resolve()
    snapshot = SNAPSHOT if snapshot is None else snapshot
    if not (authority / "manifest.json").is_file():
        raise SystemExit(
            f"Authoritative corpus not found at {authority}\n"
            "This script requires the canonical workspace layout (the workspace repo's "
            "wire-format-fixtures/ as a sibling of this fuaran-py checkout), or an "
            "explicit path as the first argument."
        )

    sentinel = snapshot / SENTINEL.name
    current = not payload_drift(authority, snapshot)
    if current and not stamp and pin_stands(authority, sentinel):
        return False

    if not current:
        shutil.rmtree(snapshot, ignore_errors=True)
        snapshot.mkdir(parents=True, exist_ok=True)

        for name in _FILES:
            shutil.copyfile(authority / name, snapshot / name)
        for name in _DIRS:
            shutil.copytree(authority / name, snapshot / name)

    write_sentinel(authority, sentinel)

    return True


def payload_files(authority: Path) -> list[str]:
    """Every bundled file, authority-relative and sorted — the declaration's record set.

    Derived from the same ``_FILES`` / ``_DIRS`` the sync copies, never from a second
    list: a declaration that enumerated the payload independently could go out of step
    with what is actually bundled, which is precisely the drift this exists to report.
    """
    files = [name for name in _FILES if (authority / name).is_file()]
    for name in _DIRS:
        root = authority / name
        if not root.is_dir():
            continue
        files.extend(sorted(p.relative_to(authority).as_posix() for p in root.rglob("*") if p.is_file()))
    return sorted(files)


def payload_drift(authority: Path, snapshot: Path) -> list[str]:
    """Every bundled file that is not the authority's, named with how; empty when none differs.

    The snapshot is walked whole rather than through ``payload_files``, so a family the
    authority has retired is reported and the sync removes it.
    """
    expected = set(payload_files(authority))
    held = {p.relative_to(snapshot).as_posix() for p in snapshot.rglob("*") if p.is_file()} - {SENTINEL.name}
    drift = {rel: "missing from the snapshot" for rel in expected - held}
    drift |= {rel: "not in the authority" for rel in held - expected}
    drift |= {
        rel: "bytes differ"
        for rel in expected & held
        if (authority / rel).read_bytes() != (snapshot / rel).read_bytes()
    }
    return [f"{rel} ({how})" for rel, how in sorted(drift.items())]


def check_payload(authority: Path, snapshot: Path) -> int:
    """Report whether the snapshot holds exactly the authority's files, whatever commit it records."""
    if not (authority / "manifest.json").is_file():
        print(
            f"corpus payload UNMEASURED: no authoritative corpus at {authority} — nothing to compare the snapshot with",
            file=sys.stderr,
        )
        return 1
    try:
        drift = payload_drift(authority, snapshot)
    except OSError as why:
        print(f"corpus payload UNMEASURED: cannot read a file to compare: {why}", file=sys.stderr)
        return 1
    if drift:
        print(
            f"corpus snapshot differs from the authority in {len(drift)} file(s):\n  "
            + "\n  ".join(drift)
            + f"\nre-sync and commit the snapshot: {_RESYNC_COMMAND}",
            file=sys.stderr,
        )
        return 2
    print(f"corpus snapshot holds the authority's files ({len(payload_files(authority))} files)", file=sys.stderr)
    return 0


class _CannotDeclare(Exception):
    """The consumer prefix cannot be established; the message names why."""


def consumer_prefix(snapshot: Path) -> str:
    """The workspace-relative prefix this snapshot's records are declared under (Phase 1802).

    It names the REPOSITORY as the estate places it, plus the snapshot's path inside it —
    never the checkout's own absolute path. The prefix used to be the snapshot's path
    relative to a workspace root inferred from the authority, so a run from a git worktree
    declared the worktree as the estate copy and exited 0. The repository's PRIMARY
    checkout is the parent of git's common dir, which a worktree shares with the checkout
    it was cut from, so a worktree and a full checkout now write byte-identical records.

    Raises ``_CannotDeclare`` — never guesses — when git cannot name the repository, when
    its git directory is not a checkout's ``.git`` (a bare repository, or a separated git
    dir), or when the primary checkout does not sit in the canonical side-by-side layout
    beside the corpus, so its workspace-relative path is unknown.
    """
    anchor = snapshot.parent
    toplevel = _git(anchor, "rev-parse", "--show-toplevel")
    common = _git(anchor, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not toplevel or not common:
        raise _CannotDeclare(f"git cannot name the repository holding {anchor} (not a clone, or no git on PATH).")

    common_dir = Path(common).resolve()
    if common_dir.name != ".git":
        raise _CannotDeclare(
            f"the repository's git directory {common_dir} is not a checkout's .git, so there is no "
            "checkout to name it by (a bare repository, or a separated git dir)."
        )

    # A worktree's common dir is the .git of the checkout it was cut from, so this is the
    # PRIMARY checkout whichever of the two is running.
    checkout = common_dir.parent
    try:
        in_repo = snapshot.resolve().relative_to(Path(toplevel).resolve()).as_posix()
    except ValueError:
        in_repo = ""
    if in_repo in ("", "."):
        raise _CannotDeclare(f"the snapshot at {snapshot} does not sit inside its repository's toplevel {toplevel}.")

    # The workspace root: three levels above a checkout in the canonical layout
    # (<workspace>/Fuaran/Fuaran-UI/<repo>). `roadmapctl copies` resolves every consumer
    # path against it, and there is no other root that can address a file in another repo.
    if len(checkout.parents) < 3 or not (checkout.parent / _RESOLVER.CORPUS_DIR_NAME / "manifest.json").is_file():
        raise _CannotDeclare(
            f"the repository's primary checkout {checkout} does not sit in the canonical side-by-side "
            "layout (no wire-format-fixtures corpus beside it), so its workspace-relative path is unknown."
        )
    return f"{checkout.relative_to(checkout.parents[2]).as_posix()}/{in_repo}"


def declare(authority: Path | None = None, snapshot: Path | None = None) -> int:
    """(Re)write this snapshot's per-file records into the authority's ``copies.json``.

    One record per COPY, not per source. A source bundled by two hosts is two records,
    because a record carries exactly one ``regen`` clause and the two hosts are re-synced
    by different commands — the sweep must be able to quote the right one at whoever is
    reading the finding.

    ``check: "fingerprint"`` rather than ``bytes``: the corpus generator writes the
    platform newline, so a freshly regenerated authority working tree can be CRLF while a
    committed snapshot is the LF its ``.gitattributes`` pins. A registry that reported all
    ~600 files as drifted on that is a registry the estate learns to scroll past.
    """
    authority = AUTHORITY if authority is None else Path(authority).resolve()
    snapshot = SNAPSHOT if snapshot is None else Path(snapshot).resolve()

    if not (authority / "manifest.json").is_file():
        print(
            f"cannot declare: no authoritative corpus at {authority}",
            file=sys.stderr,
        )
        return 1

    try:
        prefix = consumer_prefix(snapshot)
    except _CannotDeclare as why:
        print(
            f"cannot declare: {why} The estate copy registry addresses a consumer by the "
            "repository's workspace-relative path, and this step refuses rather than write one it "
            "cannot establish.",
            file=sys.stderr,
        )
        return 1

    mine = [
        {
            "source": rel,
            "consumers": [f"{prefix}/{rel}"],
            "check": "fingerprint",
            "regen": _REGEN_COMMAND,
        }
        for rel in payload_files(authority)
    ]

    # Merge: keep every record that is not about a copy under THIS snapshot.
    manifest_path = authority / _COPIES_MANIFEST
    existing: list[dict] = []
    note = ""
    if manifest_path.is_file():
        parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
        if parsed.get("kind") != "copies":
            print(
                f'cannot declare: {manifest_path} exists but is not a "kind": "copies" manifest',
                file=sys.stderr,
            )
            return 1
        note = parsed["note"] if isinstance(parsed.get("note"), str) else ""
        existing = [
            r for r in parsed.get("records", []) if not any(c.startswith(f"{prefix}/") for c in r.get("consumers", []))
        ]

    records = sorted(existing + mine, key=lambda r: (r["source"], (r["consumers"] or [""])[0]))

    payload = {
        "kind": "copies",
        "producer": "wire-format-fixtures",
        "note": note or _COPIES_NOTE,
        "records": records,
    }
    # ensure_ascii=False and the explicit newline="" so these bytes match the ones
    # fuaran-ts's sync-corpus.mjs writes for the same content — the two hosts co-own this
    # file, and a formatting difference would make each rewrite churn the other's rows.
    manifest_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="",
    )

    print(
        f"Declared {len(mine)} bundled snapshot file(s) as estate copies in {manifest_path}\n"
        f"  consumer prefix: {prefix}\n"
        f"  total records now: {len(records)}",
        file=sys.stderr,
    )
    return 0


def check(authority: Path | None = None, sentinel: Path | None = None, *, remote: bool = False) -> int:
    """Report the snapshot's distance from the authority. See the module docstring.

    ``remote`` measures against the authority remote's ``main`` as it is NOW instead of the clone's
    HEAD - the question a tag has to answer, because the publish job checks out the former.
    """
    authority = AUTHORITY if authority is None else Path(authority).resolve()
    sentinel = SENTINEL if sentinel is None else sentinel

    if not (authority / "manifest.json").is_file():
        print(
            f"corpus drift UNMEASURED: no authoritative corpus at {authority} — "
            "nothing to measure the snapshot against",
            file=sys.stderr,
        )
        return 1

    snapshot_sha = recorded_commit(sentinel)
    if snapshot_sha is None:
        print(
            f"corpus drift UNMEASURED: the snapshot at {sentinel.parent} records no authority commit "
            f"(expected {sentinel.name} to carry a 40-character authorityCommit) — "
            f"re-sync to record one: {_RESYNC_COMMAND}",
            file=sys.stderr,
        )
        return 1

    named = f"{REMOTE}/{REMOTE_BRANCH}"
    head = remote_head(authority) if remote else authority_head(authority)
    if head is None:
        if remote:
            print(
                f"corpus drift UNMEASURED: cannot ask {named} what {REMOTE_BRANCH} is now "
                f"(authority at {authority}: offline, no {REMOTE!r} remote, or no {REMOTE_BRANCH!r} there). "
                "A tag is not cut on a check that could not ask.",
                file=sys.stderr,
            )
        else:
            print(
                f"corpus drift UNMEASURED: cannot read HEAD of the authority at {authority} "
                "(not a git clone, or git is unavailable)",
                file=sys.stderr,
            )
        return 1

    if snapshot_sha == head:
        print(
            f"corpus snapshot in sync with the authority ({head}{f', {named}' if remote else ''})",
            file=sys.stderr,
        )
        return 0

    behind = commits_behind(authority, snapshot_sha, head)
    if behind is None:
        headline = "snapshot behind authority by an unknown number of commits"
    elif behind == 0:
        # HEAD is not a descendant of the recorded commit: the authority's
        # history was rewritten, or the snapshot came off another branch. Not
        # "behind", and calling it that would be a guess.
        headline = "snapshot does not match the authority and is not behind it (rewritten history, or another branch)"
    else:
        headline = f"snapshot behind authority by {behind} commit{'' if behind == 1 else 's'}"

    print(f"{headline} (authority {head}, snapshot {snapshot_sha})", file=sys.stderr)
    if remote:
        print(
            f"  (authority here is {named} as the remote reports it now, not this clone's HEAD)",
            file=sys.stderr,
        )
        if behind is None:
            print(
                f"  this clone has not fetched that commit: git -C {authority} fetch {REMOTE} {REMOTE_BRANCH}",
                file=sys.stderr,
            )
        print(
            f"update the authority clone (git -C {authority} pull --ff-only), then sync, record its commit and "
            f"commit the snapshot: {_STAMP_COMMAND}",
            file=sys.stderr,
        )
    else:
        print(
            f"before a release, sync, record the authority's commit and commit the snapshot: {_STAMP_COMMAND}",
            file=sys.stderr,
        )
    # The commonest instance, said out loud so it is not read as a fixture change
    # that this host has failed to adopt: the comparison is by COMMIT, so an
    # authority commit touching none of the copied families lands here with the
    # payload already correct, and the stamp then moves only the recorded commit.
    print(
        "  (this compares the authority COMMIT, not the payload — an authority commit touching no bundled "
        "fixture lands here too; --check-payload compares the files)",
        file=sys.stderr,
    )
    return 2


def _take_repo_option(args: list[str]) -> tuple[list[str], str | None]:
    """Split ``--repo <path>`` / ``--repo=<path>`` out of ``args``."""
    rest: list[str] = []
    named: str | None = None
    it = iter(args)
    for arg in it:
        if arg == "--repo":
            named = next(it, "")
        elif arg.startswith("--repo="):
            named = arg.partition("=")[2]
        else:
            rest.append(arg)
    return rest, named


def main(argv: list[str]) -> int:
    args, repo_arg = _take_repo_option(list(argv))
    modes = {a for a in args if a in ("--check", "--check-payload", "--declare", "--stamp")}
    remote = "--remote" in args
    args = [a for a in args if a not in modes and a != "--remote"]
    if len(args) > 1 or len(modes) > 1 or (remote and modes != {"--check"}) or repo_arg == "":
        print(
            f"usage: {_RESYNC_COMMAND} [--stamp | --check-payload | --check [--remote] | --declare] "
            "[--repo <checkout>] [<path-to-wire-format-fixtures>]",
            file=sys.stderr,
        )
        return 1

    # The checkout to operate on is the one named, else the one the caller is standing in - and only
    # when neither names one, the checkout this script sits in. Locating it from the script alone
    # wrote the snapshot into whichever tree the script was run BY PATH from, whatever the caller's cwd.
    try:
        found = _RESOLVER.find_repo_root(repo_arg)
    except _RESOLVER.RepoRootRefused as refused:
        print(str(refused), file=sys.stderr)
        return 1
    repo = _HERE.parents[1] if found is None else found
    snapshot = repo / "conformance" / "corpus"
    sentinel = snapshot / SENTINEL.name
    sibling = _RESOLVER.sibling_corpus_root(repo)

    try:
        source: Path = _RESOLVER.resolve_corpus_root(args[0] if args else None, sibling=sibling)
    except _RESOLVER.CorpusRootRefused as refused:
        print(str(refused), file=sys.stderr)
        return 1
    if "--check" in modes:
        return check(source, sentinel, remote=remote)
    if "--check-payload" in modes:
        return check_payload(source, snapshot)
    if "--declare" in modes:
        return declare(source, snapshot)

    stamp = "--stamp" in modes
    head = authority_head(source)
    if stamp and head is None:
        print(
            f"cannot stamp: the authority at {source} has no commit to record "
            "(not a git clone, or git is unavailable). Nothing was written.",
            file=sys.stderr,
        )
        return 1

    if sync(source, snapshot, stamp=stamp):
        print(f"Corpus snapshot synced: {source} -> {snapshot} (authority commit {head or 'unknown'})", file=sys.stderr)
    else:
        recorded = recorded_commit(sentinel)
        print(
            f"Corpus snapshot already holds the authority's files; left as it is (authority commit {recorded})",
            file=sys.stderr,
        )
        if recorded != head:
            print(f"  the authority's HEAD is {head}; before a release, record it: {_STAMP_COMMAND}", file=sys.stderr)
    written = regenerate(repo)
    if written is not None:
        print(f"Structural layer regenerated: {written}", file=sys.stderr)
    manifest = regenerate_manifest(repo)
    if manifest is not None:
        print(f"Capability manifest regenerated: {manifest}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
