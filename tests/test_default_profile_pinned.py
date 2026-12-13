"""lineage-v2 profile: the DEFAULT profile's outputs are pinned byte-for-byte.

The digest below was computed with the code before the lineage-v2 profile was
added (this repository at commit e22355d) over the inputs present in this
repository: the dev bench (Part A) and dev_ext cases and the hf fixtures (the
``audit/partb*`` snapshot glob matches nothing here). Each input contributes
verify() + evidence pack + Markdown report under the default profile. Any change
to default-profile output fails this test.
"""
import glob
import hashlib
import json
import os

from releaseseal.bench import generate, generate_ext
from releaseseal.evidence import build_pack, render_report
from releaseseal.snapshot.hf_adapter import MultiRepoFixtureFetcher, build_snapshot, snapshot_from_fixture
from releaseseal.verify import verify
from conftest import FIXTURES

_ROOT = os.path.dirname(FIXTURES)
PINNED = "2db124fd2c6dca1e6f99de6b7b98b452f0ad47331a64a0639d751bca1a9ea149"


def _h(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def default_profile_digest() -> str:
    out = {}

    def run(snap, tag):
        doc = verify(snap, as_of_now="2026-01-01")
        pack = build_pack(snap, doc, created_at="2026-01-01")
        out[tag] = _h([doc, pack, render_report(pack)])

    for p in sorted(glob.glob(os.path.join(_ROOT, "audit", "partb*", "*.snap.json"))):
        with open(p, encoding="utf-8") as fh:
            run(json.load(fh), os.path.relpath(p, _ROOT))
    m = generate()
    out["dev.manifest"] = _h(m)
    for i, c in enumerate(m["cases"]):
        run(c.get("snapshot") or c, f"dev.{i}")
    e = generate_ext()
    out["dev_ext.manifest"] = _h(e)
    for i, c in enumerate(e["cases"]):
        run(c.get("snapshot") or c, f"ext.{i}")
    for p in sorted(glob.glob(os.path.join(FIXTURES, "hf", "*.json"))):
        with open(p, encoding="utf-8") as fh:
            b = json.load(fh)
        if "info" in b:
            s = snapshot_from_fixture(p, b["info"].get("id") or "x/y", captured_at="2026-01-01")
        else:
            s = build_snapshot(sorted(b)[0], None, MultiRepoFixtureFetcher(b), captured_at="2026-01-01")
        out["fx." + os.path.basename(p)] = s["snapshot_sha256"]
        if s.get("schema_version", "").startswith("snapshot"):
            run(s, "fxv." + os.path.basename(p))
    return _h(out)


def test_default_profile_outputs_are_byte_identical_to_pre_extension():
    assert default_profile_digest() == PINNED
