"""The Compute-layer Python leg, certified against the reference evaluator's own answers.

The oracle is the corpus ``laws/`` family ``dataframeParity`` (Phase 1938): one named
(source, pipeline) pair per evaluator feature, each answer computed by the reference
evaluator at emit time and the file carried with a recorded producer commit in
``laws/manifest.json``. (Until Phase 1938 this host carried the same cases as its own
``tests/fixtures/dataframe_parity.json``, with hand-recorded answers and no producer.)
Three legs pin the Python host to it:

* **codec round-trip** — ``encode(decode(source))`` and ``encode(decode(pipeline))`` are
  byte-identical to the reference's canonical wire;
* **evaluator parity** — decode the source + pipeline, evaluate with the Python
  evaluator, encode the result, and assert it is **byte-identical** to the reference's
  ``expected.table`` (or that both sides refuse);
* **totality** — the evaluator returns a structured result, never throws.

The family travels in the bundled snapshot (``conformance/sync_corpus.py``), so the leg
reads ``CORPUS_ROOT`` and never skips.
"""

from __future__ import annotations

import json
import warnings

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui.dataframe import (
    Embedded,
    decode_pipeline,
    decode_source,
    encode_pipeline,
    encode_source,
    eval_pipeline,
)

FAMILY = "dataframeParity"


def _vectors() -> list[dict]:
    laws = CORPUS_ROOT / "laws"
    manifest = json.loads((laws / "manifest.json").read_text(encoding="utf-8"))
    rows = [f for f in manifest["families"] if f["id"] == FAMILY]
    assert len(rows) == 1, f"laws/manifest.json declares {len(rows)} {FAMILY} families"
    vectors = json.loads((laws / rows[0]["file"]).read_text(encoding="utf-8"))["vectors"]
    assert vectors, f"the {FAMILY} family carries no vectors"
    return vectors


_NO_EFFECTIVE_N = "this host's evaluator has no weighted aggregate: its codec does not decode an effectiveN group-by"
_NO_KMEANS = "this host's evaluator has no k-means step: its codec does not decode a kmeans pipeline"
_NO_INT64 = "this host's table model holds no 64-bit integer column: its codec does not decode an int64 source"
_NO_CASE = "this host does not yet change case as the reference does (Phase 3269)"

#: The vectors this host does not evaluate, each by name and with its reason (Phase 356's rule: never
#: a silent skip). A name the family does not carry fails the leg, so the list cannot go stale.
NOT_RUN = {
    "kmeans-past-range": _NO_KMEANS,
    "kmeans-standardised-past-range": _NO_KMEANS,
    "int64-filter-past-2-53": _NO_INT64,
    "int64-groupby-sum-exact": _NO_INT64,
    "int64-derive-int-exact": _NO_INT64,
    "err-int64-beside-float": _NO_INT64,
    "effectiven-small-weights": _NO_EFFECTIVE_N,
    "derive-upper-recent-letters": _NO_CASE,
    "derive-lower-recent-letters": _NO_CASE,
    "derive-lower-i-letters": _NO_CASE,
}

ALL_VECTORS = _vectors()
VECTORS = [v for v in ALL_VECTORS if v["id"] not in NOT_RUN]
IDS = [v["id"] for v in VECTORS]


def test_the_vectors_not_run_are_named() -> None:
    """Every name in ``NOT_RUN`` is a vector of the family, and the run output reports each one."""
    carried = {v["id"] for v in ALL_VECTORS}
    assert set(NOT_RUN) <= carried, f"NOT_RUN names vectors the family does not carry: {set(NOT_RUN) - carried}"
    lines = [f"{vid} — {reason}" for vid, reason in NOT_RUN.items()]
    warnings.warn(f"dataframeParity: {len(lines)} vector(s) not run:\n" + "\n".join(lines), stacklevel=1)


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_source_codec_round_trip(vector: dict) -> None:
    source = vector["input"]["source"]
    decoded = decode_source(source)
    assert decoded.ok, f"{vector['id']}: source decode failed: {getattr(decoded, 'error', None)}"
    assert encode_source(decoded.value) == source


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_pipeline_codec_round_trip(vector: dict) -> None:
    pipeline = vector["input"]["pipeline"]
    decoded = decode_pipeline(pipeline)
    assert decoded.ok, f"{vector['id']}: pipeline decode failed: {getattr(decoded, 'error', None)}"
    assert encode_pipeline(decoded.value) == pipeline


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_evaluator_byte_identical_to_reference(vector: dict) -> None:
    src = decode_source(vector["input"]["source"])
    pipe = decode_pipeline(vector["input"]["pipeline"])
    assert src.ok and pipe.ok
    assert isinstance(src.value, Embedded)

    result = eval_pipeline(pipe.value, src.value.table)
    expected = vector["expected"]

    if expected["verdict"] == "ok":
        assert result.ok, f"{vector['id']}: evaluator errored, reference succeeded: {getattr(result, 'error', None)}"
        wire = encode_source(Embedded(result.value))
        assert wire == expected["table"], f"{vector['id']}: evaluator ≠ reference"
    else:
        assert not result.ok, f"{vector['id']}: evaluator succeeded, reference refused"


def _evaluated(pipeline: str, y_type: str, ys: str) -> dict[str, list[object]]:
    keys = ["a", "a", "b", "b", "c", "c"][: len(json.loads(ys))]
    source = (
        '{"columns":{"k":{"values":' + json.dumps(keys) + '},"y":{"values":' + ys + "}},"
        '"schema":[{"name":"k","type":"string"},{"name":"y","type":"' + y_type + '"}]}'
    )
    src, pipe = decode_source(source), decode_pipeline(pipeline)
    assert src.ok and pipe.ok
    assert isinstance(src.value, Embedded)
    result = eval_pipeline(pipe.value, src.value.table)
    assert result.ok, getattr(result, "error", None)
    return {c.name: [cell.value for cell in c.cells] for c in result.value.columns}


def test_a_standard_deviation_answers_small_values() -> None:
    """A standard deviation over very small values, and over values whose squares overflow, answers
    the reference's figure (fuaran-core#623) on every path that computes one: a group, a pivot and a
    decimal column. No window function of this evaluator is a standard deviation; its rolling mean
    over the same small values is held beside them."""
    floats = "[1e-200,3e-200,2e-310,6e-310,1e200,-1e200]"
    group = '[{"$type":"groupBy","aggs":[{"fn":"stddev","name":"sd","of":"y"}],"keys":["k"]}]'
    pivot = '[{"$type":"pivot","agg":"stddev","index":[],"on":"k","values":"y"}]'
    window = '[{"$type":"window","as":"m","fn":"rollingMean","of":"y","orderBy":[],"partitionBy":["k"]}]'
    zeros = "0." + "0" * 199

    assert _evaluated(group, "float", floats)["sd"] == [1e-200, 2e-310, 1e200]
    assert _evaluated(pivot, "float", floats) == {"a": [1e-200], "b": [2e-310], "c": [1e200]}
    assert _evaluated(group, "decimal", f'["{zeros}1","{zeros}3"]')["sd"] == [1e-200]
    means = _evaluated(window, "float", floats)["m"]
    assert [means[1], means[3]] == [2e-200, 4e-310]
