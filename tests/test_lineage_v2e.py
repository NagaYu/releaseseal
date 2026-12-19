"""E4 (merge composition) + E2 (attribution) under the opt-in ``lineage-v2e``
profile (bench/partl/E2E4-PREREG.md). ``lineage-v2`` and the default profile
must stay byte-identical."""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from releaseseal.cli import ci_exit_code, main as cli_main
from releaseseal.evidence import build_pack, render_report
from releaseseal.rules import PROFILES, load_pack, profile_pack_ids
from releaseseal.snapshot import cardparse
from releaseseal.snapshot.hf_adapter import FixtureFetcher, build_snapshot
from releaseseal.snapshot.local_adapter import snapshot_from_dir
from releaseseal.snapshot.release_detail import capture, extract_merge_sources, is_license_file
from releaseseal.snapshot.schema import finalize, make_card, make_file, make_snapshot, make_source, validate
from releaseseal.verify import verify
from releaseseal.verify.lineage_v2 import render_summary
from conftest import FIXTURES

V2, V2E = "lineage-v2", "lineage-v2e"
_ROOT = os.path.dirname(FIXTURES)
NEW_CODES = {"no_consistent_declaration", "merge_sources_mismatch", "notice_missing", "terms_copy_missing",
             "name_prefix_missing", "attribution_display_signal", "use_policy_signal"}
LLAMA31_COPY = "LLAMA 3.1 COMMUNITY LICENSE AGREEMENT\nLlama 3.1 Version Release Date: July 23, 2024\n..."
LLAMA32_COPY = "**LLAMA 3.2 COMMUNITY LICENSE AGREEMENT**\n..."


def _node(license, *, notice=False, resolved=True, depth=1, license_name=None):
    return {"license": license.lower() if isinstance(license, str) else None,
            "notice_present_in_ancestor": notice if resolved else None, "depth": depth, "parent": None,
            "resolved": resolved,
            "license_raw": ({"license": license, "license_name": license_name, "license_link": None}
                            if resolved else None)}


def _snap(license="apache-2.0", *, bases=(), lineage=None, files=(), prose="A hand-written card.",
          repo="x/release", relation=None, merge_config="absent", license_files="absent"):
    yaml = {}
    if license is not None:
        yaml["license"] = license
    if bases:
        yaml["base_model"] = list(bases)
    if relation:
        yaml["base_model_relation"] = relation
    claims = cardparse.extract_claims(yaml, prose)
    s = make_snapshot(captured_at="2026-12-19", source=make_source("hf", repo_id=repo, revision="0" * 40),
                      files=[make_file(p) for p in files], card=make_card(yaml=yaml, prose=prose, claims=claims),
                      lineage=lineage or {})
    if merge_config != "absent":
        s["merge_config"] = merge_config
    if license_files != "absent":
        s["license_files"] = license_files
    return finalize(s)


def _mc(*sources, problems=()):
    return {"path": "mergekit_config.yml", "sha256": "0" * 64, "sources": list(sources), "problems": list(problems)}


def _st(snap, profile=V2E):
    return verify(snap, profile=profile)


_NOT_MODELLED_IN_100 = ("llama2", "llama3", "qwen", "qwen-research", "tongyi-qianwen", "tongyi-qianwen-research")


def _pack_100():
    """attribution-terms-v1 as 1.0.0 behaved: no merge_start, no name variants, Llama 2/3 and Qwen
    Notice clauses not modelled (E2E4-V11-PREREG section 2: absent keys keep the 1.0.0 behaviour)."""
    import copy
    p = copy.deepcopy(load_pack("attribution-terms-v1"))
    p["version"] = "1.0.0"
    p.pop("merge_start", None)
    for eid, e in p["entries"].items():
        c = e["conditions"]
        if "name_prefix" in c:
            c["name_prefix"].pop("variants", None)
        if eid in _NOT_MODELLED_IN_100:
            c["notice_file"] = {"required": None, "modelled": False, "check": "gate"}
    return p


def _st100(snap):
    from releaseseal.rules import load_packs
    from releaseseal.verify.checks import Context
    packs = load_packs(profile_pack_ids(V2E))
    packs["attribution-terms-v1"] = _pack_100()
    return verify(snap, ctx=Context(packs=packs))


def _codes(doc, heuristic=None):
    return [f["code"] for f in doc["findings"] if f["check"] == "V3"
            and (heuristic is None or f["heuristic"] == heuristic)]


def _item(doc, check, entry=None):
    its = [i for i in doc["v3_status"]["attribution"]["items"] + doc["v3_status"]["attribution"]["signals"]
           if i["check"] == check and (entry is None or i["entry"] == entry)]
    assert len(its) == 1, its
    return its[0]


# --- profile / pack -----------------------------------------------------------------

def test_profile_is_lineage_v2_plus_attribution_pack():
    assert profile_pack_ids(V2E) == profile_pack_ids(V2) + ("attribution-terms-v1",)
    assert PROFILES[V2] == ("hub-metadata-v1", "gpai-eu-v3", "license-terms-v2", "card-templates-v1",
                            "fingerprints-v1")


def test_attribution_pack_entries_are_table_v2_ids_and_sources_pinned():
    pack = load_pack("attribution-terms-v1")
    table = load_pack("license-terms-v2")["licenses"]
    assert set(pack["entries"]) <= set(table)
    sha_file = os.path.join(_ROOT, "audit/l1-sources/raw-sha256.txt")
    pinned = set()
    if os.path.exists(sha_file):
        pinned = {ln.split()[0] for ln in open(sha_file, encoding="utf-8") if ln.strip()}
    for eid, e in pack["entries"].items():
        if e["source"] is None:
            assert eid in ("bigscience-openrail-m", "bigcode-openrail-m", "openrail")
            continue
        if pinned:
            assert e["source"]["text_sha256"] in pinned, eid
    for code, spec in pack["codes"].items():
        assert spec["heuristic"] == (spec["severity"] == "info")


# --- byte invariance of lineage-v2 / default ------------------------------------------

def _strip_extras(doc):
    keep = []
    for f in doc["findings"]:
        if f["code"] in NEW_CODES or "attribution" in f or f.get("reason") in (
                "merge_ancestor_undeterminable", "merge_ancestor_not_checked", "no_determinable_candidate",
                "merge_config_unparsed", "merge_source_local_path"):
            continue
        keep.append(f)
    st = {k: v for k, v in doc["v3_status"].items() if k not in ("merge", "attribution", "summary")}
    return keep, st


@pytest.mark.parametrize("snap", [
    _snap("apache-2.0", bases=["a/b", "c/d"], lineage={"a/b": _node("cc-by-nc-4.0"), "c/d": _node("cc-by-sa-4.0")}),
    _snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node("llama3.1")}, license_files=[]),
    _snap(None, bases=["a/b"], lineage={"a/b": _node(None, resolved=False)}),
])
def test_v2e_adds_only_new_findings_and_blocks(snap):
    v2, v2e = _st(snap, V2), _st(snap, V2E)
    keep, st = _strip_extras(v2e)
    assert keep == v2["findings"]
    assert st == {k: v for k, v in v2["v3_status"].items() if k != "summary"}
    assert v2e["v3_status"]["summary"].startswith(v2["v3_status"]["summary"])
    assert "merge" not in v2["v3_status"] and "attribution" not in v2["v3_status"]
    assert "attribution-terms-v1" not in v2["rule_packs"]


def test_release_detail_off_is_byte_identical_and_on_adds_keys():
    bundle = {"info": {"id": "x/m", "sha": "1" * 40, "cardData": {"license": "apache-2.0", "base_model": ["a/b", "c/d"]}},
              "tree": [{"path": "README.md", "size": 10}, {"path": "mergekit_config.yml", "size": 80},
                       {"path": "LICENSE", "size": 40}, {"path": "sub/LICENSE", "size": 4}],
              "files": {"README.md": "---\nlicense: apache-2.0\n---\nhi",
                        "mergekit_config.yml": "models:\n  - model: a/b\n  - model: c/d\nmerge_method: slerp\n",
                        "LICENSE": LLAMA31_COPY}}
    a = build_snapshot("x/m", None, FixtureFetcher(bundle), captured_at="2026-12-19")
    b = build_snapshot("x/m", None, FixtureFetcher(bundle), captured_at="2026-12-19", release_detail=False)
    assert a == b and "merge_config" not in a and "license_files" not in a
    c = build_snapshot("x/m", None, FixtureFetcher(bundle), captured_at="2026-12-19", release_detail=True)
    assert validate(c) == []
    assert c["merge_config"]["sources"] == ["a/b", "c/d"] and c["merge_config"]["problems"] == []
    assert c["merge_config"]["sha256"] == hashlib.sha256(bundle["files"]["mergekit_config.yml"].encode()).hexdigest()
    assert c["license_files"] == [{"path": "LICENSE", "text": LLAMA31_COPY}]
    assert {k: v for k, v in c.items() if k not in ("merge_config", "license_files", "snapshot_sha256")} == \
           {k: v for k, v in a.items() if k != "snapshot_sha256"}


def test_release_detail_without_config_records_null(tmp_path):
    (tmp_path / "README.md").write_text("---\nlicense: mit\n---\nx", encoding="utf-8")
    (tmp_path / "USE_POLICY.md").write_text("Acceptable Use Policy", encoding="utf-8")
    plain = snapshot_from_dir(str(tmp_path), captured_at="2026-12-19")
    assert "merge_config" not in plain
    s = snapshot_from_dir(str(tmp_path), captured_at="2026-12-19", release_detail=True)
    assert s["merge_config"] is None
    assert s["license_files"] == [{"path": "USE_POLICY.md", "text": "Acceptable Use Policy"}]


def test_capture_caps_and_failures():
    big = 70 * 1024
    out = capture([("mergekit_config.yml", big), ("LICENSE", big), ("MY-AGREEMENT.txt", 5)], lambda p: "x")
    assert out["merge_config"]["problems"] == ["too_large"]
    assert out["license_files"] == [{"path": "LICENSE", "text": None}, {"path": "MY-AGREEMENT.txt", "text": "x"}]
    out = capture([("mergekit_config.yml", 5)], lambda p: None)
    assert out["merge_config"]["problems"] == ["fetch_failed"] and out["license_files"] == []
    assert is_license_file("LICENCE.md") and is_license_file("Llama-Agreement.pdf")
    assert not is_license_file("docs/LICENSE") and not is_license_file("README.md")


# --- E4-5 extraction ----------------------------------------------------------------

@pytest.mark.parametrize("text,sources,problems", [
    ("slices:\n  - sources:\n      - model: a/b\n        layer_range: [0, 32]\n      - model: c/d\n"
     "        layer_range: [0, 32]\nmerge_method: slerp\nbase_model: a/b\n", ["a/b", "c/d"], []),
    ("models:\n- model: \"a/b\"  # first\n- model: 'c/d'\nbase_model: e/f\n", ["a/b", "c/d", "e/f"], []),
    ("slices:\n- sources:\n  - {model: a/b, layer_range: [0, 8]}\n  - {model: c/d, layer_range: [8, 16]}\n",
     ["a/b", "c/d"], []),
    ("models:\n  - model:\n      model:\n        path: a/b\n", [], ["structured_model_ref", "no_model_refs"]),
    ("merge_method: passthrough\ndtype: bfloat16\n", [], ["no_model_refs"]),
    ("# model: x/y\nmodels:\n  - model: a/b+lora/x\n  - model: c/d@main\n", ["a/b+lora/x", "c/d@main"], []),
])
def test_extract_merge_sources(text, sources, problems):
    assert extract_merge_sources(text) == (sources, problems)


# --- E4-1 ---------------------------------------------------------------------------

def _merge(doc):
    return doc["v3_status"]["merge"]


def test_e4_1_nc_and_sa_have_no_consistent_declaration():
    doc = _st(_snap("cc-by-sa-4.0", bases=["a/b", "c/d"],
                    lineage={"a/b": _node("cc-by-nc-4.0"), "c/d": _node("cc-by-sa-4.0")}))
    assert _merge(doc)["e4_1"]["state"] == "conflict"
    f = [f for f in doc["findings"] if f["code"] == "no_consistent_declaration"]
    assert len(f) == 1 and f[0]["severity"] == "high" and not f[0]["heuristic"]
    assert "violat" not in f[0]["message"].lower() and "illegal" not in f[0]["message"].lower()
    assert ci_exit_code(doc, V2E, "v3") == 1


def test_e4_1_consistent_and_propagation_missing_not_counted():
    doc = _st(_snap("apache-2.0", bases=["a/b", "m/l"],
                    lineage={"a/b": _node("apache-2.0"), "m/l": _node("llama3")}))
    e = _merge(doc)["e4_1"]
    assert e["state"] == "consistent"
    assert "apache-2.0" in e["consistent_candidates"] and "llama3" in e["consistent_candidates"]
    assert "propagation_missing" in _codes(doc)  # pair finding unchanged (D4)


@pytest.mark.parametrize("lineage,reason", [
    ({"a/b": _node("apache-2.0"), "c/d": _node(None, resolved=False)}, "merge_ancestor_undeterminable"),
    ({"a/b": _node("apache-2.0")}, "merge_ancestor_not_checked"),  # c/d declared but not walked
    ({"a/b": _node("other", license_name="foo license"), "c/d": _node("other", license_name="foo license")},
     "no_determinable_candidate"),
])
def test_e4_1_undeterminable(lineage, reason):
    doc = _st(_snap("apache-2.0", bases=["a/b", "c/d"], lineage=lineage))
    e = _merge(doc)["e4_1"]
    assert (e["state"], e["reason"]) == ("undeterminable", reason)
    assert any(f["code"] == "license_undeterminable" and f.get("reason") == reason for f in doc["findings"])
    assert "no conflict" not in doc["v3_status"]["summary"].split("|")[1]


def test_e4_not_applicable_for_single_base_even_with_config_under_100():
    doc = _st100(_snap("apache-2.0", bases=["a/b"], lineage={"a/b": _node("apache-2.0")},
                       merge_config=_mc("a/b", "c/d")))
    assert _merge(doc) == {"applies": False, "relation": None,
                           "counts": {"consistent": 0, "conflict": 0, "undeterminable": 0, "not_checked": 0}}
    assert "merge_sources_mismatch" not in _codes(doc)


@pytest.mark.parametrize("mc,state,code", [
    (_mc("a/b", "c/d"), "conflict", "merge_sources_mismatch"),
    (_mc("a/b"), "consistent", None),
    (_mc("A/B"), "consistent", None),
    (_mc("./local"), "undeterminable", "license_undeterminable"),
])
def test_e4_5_only_for_single_base_with_config(mc, state, code):
    # 1.1.0 merge_start (owner decision 2): E4-5 alone, E4-1 not applicable.
    doc = _st(_snap("apache-2.0", bases=["a/b"], lineage={"a/b": _node("apache-2.0")}, merge_config=mc))
    m = _merge(doc)
    assert (m["applies"], m["scope"]) == (True, "sources_only")
    assert m["e4_1"] == {"state": "not_applicable", "reason": "single_base"}
    assert m["e4_5"]["state"] == state
    assert "carry_conditions" not in m and "name_rule" not in m
    assert sum(m["counts"].values()) == 1 and m["counts"][state] == 1
    e4 = [f["code"] for f in doc["findings"] if f["check"] == "V3" and (
        f["code"] == "merge_sources_mismatch" or f.get("reason") == "merge_source_local_path")]
    assert e4 == ([code] if code else [])
    assert "E4: composition not_applicable [single_base]; merge sources " + state in doc["v3_status"]["summary"]
    assert ci_exit_code(doc, V2E, "v3") == {"conflict": 1, "consistent": 0, "undeterminable": 3}[state]


@pytest.mark.parametrize("bases,mc", [(["a/b"], None), (["a/b"], "absent"), ((), _mc("a/b"))])
def test_e4_not_started_without_config_or_base(bases, mc):
    lin = {"a/b": _node("apache-2.0")} if bases else {}
    doc = _st(_snap("apache-2.0", bases=bases, lineage=lin, merge_config=mc))
    assert _merge(doc)["applies"] is False and "scope" not in _merge(doc)
    assert "E4: not a multi-base release" in doc["v3_status"]["summary"]


def test_e4_multi_base_shape_unchanged_by_merge_start():
    snap = _snap("apache-2.0", bases=["a/b", "c/d"],
                 lineage={"a/b": _node("apache-2.0"), "c/d": _node("apache-2.0")}, merge_config=_mc("a/b", "c/d"))
    assert _merge(_st(snap)) == _merge(_st100(snap))


# --- E4-5 ---------------------------------------------------------------------------

_LIN2 = {"a/b": _node("apache-2.0"), "c/d": _node("apache-2.0")}


@pytest.mark.parametrize("mc,state,reason", [
    ("absent", "not_checked", "merge_config_not_captured"),
    (None, "not_checked", "no_merge_config"),
    (_mc("a/b", "c/d"), "consistent", None),
    (_mc("a/b", "c/d@abc123", "a/b+some/lora"), "consistent", None),
    (_mc("A/B", "c/d"), "consistent", None),
    (_mc("a/b", "c/d", "e/f"), "conflict", "merge_sources_mismatch"),
    (_mc("a/b"), "conflict", "merge_sources_mismatch"),
    (_mc("a/b", "./local/model"), "undeterminable", "merge_source_local_path"),
    (_mc("a/b", "/abs/path"), "undeterminable", "merge_source_local_path"),
    (_mc("a/b", "barename"), "undeterminable", "merge_source_local_path"),
    (_mc("a/b", "x/y/z"), "undeterminable", "merge_source_local_path"),
    (_mc(problems=["no_model_refs"]), "undeterminable", "merge_config_unparsed"),
])
def test_e4_5_states(mc, state, reason):
    doc = _st(_snap("apache-2.0", bases=["a/b", "c/d"], lineage=_LIN2, merge_config=mc))
    e = _merge(doc)["e4_5"]
    assert (e["state"], e.get("reason")) == (state, reason)
    mism = [f for f in doc["findings"] if f["code"] == "merge_sources_mismatch"]
    assert len(mism) == (1 if state == "conflict" else 0)
    if mism:
        assert mism[0]["severity"] == "medium"
    if mc is not None and mc != "absent" and "A/B" in mc["sources"]:
        assert e["case_only"] == ["A/B", "a/b"]
    if mc is not None and mc != "absent" and "a/b+some/lora" in mc["sources"]:
        assert e["lora"] == ["some/lora"]
    exit_code = ci_exit_code(doc, V2E, "v3")
    assert exit_code == {"consistent": 0, "conflict": 1, "undeterminable": 3, "not_checked": 3}[state]


# --- E2-a / E2-b ----------------------------------------------------------------------

def test_e2a_apache_notice_only_when_ancestor_ships_one():
    lin = {"a/b": _node("apache-2.0", notice=True)}
    doc = _st(_snap("apache-2.0", bases=["a/b"], lineage=lin))
    assert _item(doc, "notice_file")["state"] == "missing" and "notice_missing" in _codes(doc)
    doc = _st(_snap("apache-2.0", bases=["a/b"], lineage=lin, files=["NOTICE"]))
    assert _item(doc, "notice_file")["state"] == "consistent" and "notice_missing" not in _codes(doc)
    doc = _st(_snap("apache-2.0", bases=["a/b"], lineage={"a/b": _node("apache-2.0", notice=False)}))
    assert doc["v3_status"]["attribution"]["items"] == []
    assert "E2: no attribution condition in scope" in doc["v3_status"]["summary"]
    assert ci_exit_code(doc, V2E, "v3") == 0


def test_e2a_llama31_always_llama3_not_modelled_under_100():
    doc = _st(_snap("llama3.1", bases=["m/l"], lineage={"m/l": _node("llama3.1")},
                    license_files=[{"path": "LICENSE", "text": LLAMA31_COPY}]))
    assert _item(doc, "notice_file")["state"] == "missing"
    assert ci_exit_code(doc, V2E, "v3") == 1
    doc = _st100(_snap("llama3", bases=["m/l"], lineage={"m/l": _node("llama3")}, license_files=[]))
    it = _item(doc, "notice_file")
    assert (it["state"], it["reason"]) == ("not_checked", "not_modelled")
    assert "notice_missing" not in _codes(doc)


@pytest.mark.parametrize("entry", _NOT_MODELLED_IN_100)
@pytest.mark.parametrize("files,state", [((), "missing"), (("NOTICE",), "consistent")])
def test_e2a_notice_scope_110(entry, files, state):
    # 1.1.0 (owner decision 1): the Notice clause of Llama 2, Llama 3 and the Qwen family is modelled.
    assert load_pack("attribution-terms-v1")["entries"][entry]["conditions"]["notice_file"]["required"] == "always"
    doc = _st(_snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node(entry)}, files=files))
    it = _item(doc, "notice_file")
    assert (it["state"], it["reason"]) == (state, None)
    assert ("notice_missing" in _codes(doc)) == (state == "missing")
    if state == "missing":
        assert ci_exit_code(doc, V2E, "v3") == 1


@pytest.mark.parametrize("lf,files,state,reason,evidence", [
    ("absent", (), "undeterminable", "release_license_text_absent", None),
    ([{"path": "LICENSE", "text": LLAMA31_COPY}], (), "consistent", None, "agreement_copy"),
    ([{"path": "LICENSE", "text": LLAMA32_COPY}], (), "undeterminable", "version_mismatch", "none"),
    ([{"path": "LICENSE", "text": None}], (), "undeterminable", "license_text_unavailable", None),
    ([{"path": "LICENSE", "text": "Apache License 2.0 ..."}], (), "missing", None, "none"),
    ([], ("NOTICE",), "missing", None, "notice_only"),
])
def test_e2b_terms_copy(lf, files, state, reason, evidence):
    doc = _st(_snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node("llama3.1")}, files=files,
                    license_files=lf))
    it = _item(doc, "carry_agreement")
    assert (it["state"], it["reason"], it["carry_evidence"]) == (state, reason, evidence)
    assert ("terms_copy_missing" in _codes(doc)) == (state == "missing")
    # D4: propagation_missing is independent of the copy
    assert _codes(doc).count("propagation_missing") == 1
    v2 = _st(_snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node("llama3.1")}, files=files,
                   license_files=lf), V2)
    assert [f for f in doc["findings"] if f["code"] == "propagation_missing"] == \
           [f for f in v2["findings"] if f["code"] == "propagation_missing"]


def test_e2_unresolved_ancestor_is_never_reported_clean():
    doc = _st(_snap("apache-2.0", bases=["a/b"], lineage={"a/b": _node(None, resolved=False)}))
    a = doc["v3_status"]["attribution"]
    assert a["counts"]["undeterminable"] == 1 and a["undeterminable_by_reason"] == {"ancestor_unreachable": 1}
    tail = doc["v3_status"]["summary"].split("| E2:")[1]
    assert "no missing" not in tail
    # no duplicate finding: the pair already reported the ancestor
    assert sum(1 for f in doc["findings"] if f["code"] == "license_undeterminable") == 1


# --- signals ----------------------------------------------------------------------------

def test_signals_are_heuristic_info_and_not_counted():
    lin = {"m/l": _node("llama3.1")}
    lf = [{"path": "LICENSE", "text": LLAMA31_COPY}]
    doc = _st(_snap("llama3.1", bases=["m/l"], lineage=lin, files=["NOTICE"], license_files=lf,
                    repo="u/my-model"))
    sig = [f for f in doc["findings"] if f["heuristic"]]
    assert sorted(f["code"] for f in sig) == ["attribution_display_signal", "name_prefix_missing", "use_policy_signal"]
    assert all(f["severity"] == "info" for f in sig)
    assert ci_exit_code(doc, V2E, "v3") == 0 and ci_exit_code(doc, V2E) == 1  # 1 from V4 doc_gap only
    assert "no missing attribution within the checked scope" in doc["v3_status"]["summary"]
    doc = _st(_snap("llama3.1", bases=["m/l"], lineage=lin, files=["NOTICE", "USE_POLICY.md"], license_files=lf,
                    repo="u/Llama-3.1-my_model", prose="Built with Llama."))
    assert not [f for f in doc["findings"] if f["heuristic"]]


@pytest.mark.parametrize("repo,entry,relation,state", [
    ("u/Llama-3-8B-x", "llama3", None, "consistent"),
    ("u/llama_3_8b", "llama3", None, "consistent"),
    ("u/llama3-8b", "llama3", None, "consistent"),
    ("u/LLama3-Lexi-Aura", "llama3", None, "consistent"),
    ("u/Meta-Llama-3-8B", "llama3", None, "missing"),
    ("u/Llama-3.1-8B", "llama3.1", None, "consistent"),
    ("u/my-llama-3.1", "llama3.1", None, "missing"),
    ("u/my-llama-3.1", "llama3.1", "quantized", "undeterminable"),
])
def test_e2c_name_prefix(repo, entry, relation, state):
    # 1.1.0 variants (owner decision 4): "Llama3" counts as "Llama 3".
    doc = _st(_snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node(entry)}, repo=repo, relation=relation))
    assert _item(doc, "name_prefix")["state"] == state


def test_e2c_name_prefix_unspaced_under_100():
    doc = _st100(_snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node("llama3")}, repo="u/llama3-8b"))
    assert _item(doc, "name_prefix")["state"] == "missing"


def test_openrail_unpinned_is_undeterminable_signal():
    doc = _st(_snap("apache-2.0", bases=["o/r"], lineage={"o/r": _node("bigscience-openrail-m")}))
    it = _item(doc, "use_policy")
    assert (it["state"], it["reason"]) == ("undeterminable", "source_unpinned")
    assert "use_policy_signal" not in _codes(doc)


# --- summary / report / CLI ------------------------------------------------------------

def test_summary_never_clean_while_open():
    st = {"table": {"pack_id": "license-terms-v2", "version": "2.0.0"},
          "counts": {"consistent": 1, "conflict": 0, "undeterminable": 0, "not_checked": 0},
          "merge": {"applies": True, "e4_1": {"state": "consistent", "reason": None},
                    "e4_5": {"state": "not_checked", "reason": "no_merge_config"}},
          "attribution": {"counts": {"consistent": 2, "missing": 0, "undeterminable": 1, "not_checked": 0},
                          "undeterminable_by_reason": {"release_license_text_absent": 1}, "signals": []}}
    s = render_summary(st)
    assert "E2: 0 missing; 1 undeterminable [release_license_text_absent 1]" in s
    assert "no missing" not in s and "merge sources not_checked [no_merge_config]" in s


def test_report_lines_only_under_v2e():
    snap = _snap("apache-2.0", bases=["a/b", "c/d"], lineage=_LIN2, merge_config=_mc("a/b", "c/d"))
    r2 = render_report(build_pack(snap, _st(snap, V2), created_at="2026-12-19"))
    r2e = render_report(build_pack(snap, _st(snap, V2E), created_at="2026-12-19"))
    assert "Merge (E4)" not in r2 and "Attribution (E2" not in r2
    assert "- Merge (E4): consistent 2, conflict 0, undeterminable 0, not_checked 0" in r2e


def test_cli_profile_and_ci_scope(tmp_path):
    snap = _snap("apache-2.0", bases=["m/l"], lineage={"m/l": _node("llama3.1")}, license_files=[])
    p = tmp_path / "s.json"
    p.write_text(json.dumps(snap), encoding="utf-8")
    out = tmp_path / "f.json"
    assert cli_main(["verify", str(p), "--profile", V2E, "-o", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert "attribution-terms-v1" in doc["rule_packs"] and "attribution" in doc["v3_status"]
    # notice_missing + terms_copy_missing + propagation_missing -> 1
    assert cli_main(["verify", str(p), "--profile", V2E, "--ci", "--ci-scope", "v3", "-o", str(out)]) == 1
    assert cli_main(["verify", str(p), "--profile", V2, "--ci", "--ci-scope", "v3", "-o", str(out)]) == 1


def test_cli_snapshot_release_detail(tmp_path):
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "README.md").write_text("---\nlicense: apache-2.0\nbase_model:\n- a/b\n- c/d\n---\nx", encoding="utf-8")
    (rel / "mergekit_config.yml").write_text("models:\n  - model: a/b\n  - model: c/d\n", encoding="utf-8")
    out = tmp_path / "s.json"
    assert cli_main(["snapshot", "--local", str(rel), "--release-detail", "-o", str(out)]) == 0
    s = json.loads(out.read_text(encoding="utf-8"))
    assert s["merge_config"]["sources"] == ["a/b", "c/d"] and s["license_files"] == []
    assert cli_main(["snapshot", "--local", str(rel), "-o", str(out)]) == 0
    assert "merge_config" not in json.loads(out.read_text(encoding="utf-8"))


# --- determinism -------------------------------------------------------------------------

_DET = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import test_lineage_v2e as t
from releaseseal.verify import verify
snaps = [t._snap("cc-by-sa-4.0", bases=["a/b", "c/d", "e/f"],
                 lineage={"a/b": t._node("cc-by-nc-4.0"), "c/d": t._node("cc-by-sa-4.0"), "e/f": t._node("llama3.1")},
                 merge_config=t._mc("c/d", "a/b", "g/h"), license_files=[]),
         t._snap("apache-2.0", bases=["m/l", "g/g"], lineage={"m/l": t._node("llama3"), "g/g": t._node("gemma")},
                 license_files=[{"path": "LICENSE", "text": t.LLAMA32_COPY}])]
print(json.dumps([verify(s, profile="lineage-v2e") for s in snaps], sort_keys=True))
"""


def test_v2e_output_independent_of_hash_seed():
    here = os.path.dirname(os.path.abspath(__file__))
    outs = set()
    for seed in ("0", "1", "7", "123"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        r = subprocess.run([sys.executable, "-c", _DET, os.path.join(_ROOT, "src"), here],
                           capture_output=True, text=True, env=env, check=True)
        outs.add(r.stdout)
    assert len(outs) == 1
