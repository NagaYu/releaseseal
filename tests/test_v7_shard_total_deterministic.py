"""D-52: V7 ``index_incomplete`` picks the implied shard total deterministically.

The check used to iterate ``set(weight_map.values())`` and take the first
``-of-NNNNN`` it met, so with disagreeing totals the result depended on
``PYTHONHASHSEED``. It now takes the largest implied total.
"""
import json
import os
import subprocess
import sys

from releaseseal.verify.checks import v7_completeness
from test_negatives import CTX, _snap
from releaseseal.snapshot.schema import make_file

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


def _shards(names, present):
    return _snap(
        files=[make_file(p, size=10, sha256="a" * 64, hash_source="streamed") for p in present],
        safetensors_index={"metadata": {}, "weight_map": {f"w{i}": n for i, n in enumerate(names)}},
    )


def _v7(snap):  # evidence values are strings (make_evidence)
    return [f for f in v7_completeness(snap, CTX) if f["code"] == "index_incomplete"]


FOUR = [f"model-0000{i}-of-00004.safetensors" for i in range(1, 5)]


def test_consistent_index_no_finding():
    assert _v7(_shards(FOUR, FOUR)) == []


def test_consistent_index_missing_shard_fires():
    f = _v7(_shards(FOUR, FOUR[:3]))
    assert len(f) == 1 and f[0]["evidence"]["expected"] == "4" and f[0]["evidence"]["actual"] == "3"


def test_disagreeing_totals_take_the_largest():
    names = FOUR + ["model-99999-of-99999.safetensors"]
    f = _v7(_shards(names, FOUR))
    assert len(f) == 1
    assert f[0]["evidence"]["expected"] == "99999" and f[0]["evidence"]["actual"] == "4"
    assert "implies 99999 shards but 4 are present" in f[0]["message"]


def test_smaller_disagreeing_total_does_not_fire_when_largest_matches():
    names = FOUR + ["extra-00001-of-00002.safetensors"]
    present = FOUR  # 4 present == largest implied total 4
    assert _v7(_shards(names, present)) == []


def test_no_naming_convention_no_finding():
    assert _v7(_shards(["a.safetensors", "b.safetensors"], ["a.safetensors"])) == []


_PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
from test_v7_shard_total_deterministic import _shards, _v7, FOUR
names = FOUR + ["model-99999-of-99999.safetensors", "x-00001-of-00002.safetensors"]
print(json.dumps(_v7(_shards(names, FOUR)), sort_keys=True))
"""


def test_result_independent_of_hash_seed():
    tests_dir = os.path.dirname(os.path.abspath(__file__))
    outs = set()
    for seed in ("0", "1", "2", "3", "7", "42"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        r = subprocess.run([sys.executable, "-c", _PROBE, SRC, tests_dir], env=env,
                           capture_output=True, text=True, check=True)
        outs.add(r.stdout)
    assert len(outs) == 1
    assert json.loads(outs.pop())[0]["evidence"]["expected"] == "99999"
