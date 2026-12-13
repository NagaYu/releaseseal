"""V3 extension S1: license-terms-v2 core + card-templates-v1 under the opt-in
``lineage-v2`` profile. The default profile must stay byte-identical."""
import hashlib
import json
import os
import re

import pytest

from releaseseal.cli import main as cli_main
from releaseseal.evidence import build_pack, render_report, verify_pack
from releaseseal.rules import DEFAULT_PACK_IDS, PROFILES, load_pack, pack_path, profile_pack_ids
from releaseseal.snapshot import cardparse
from releaseseal.snapshot.hf_adapter import MultiRepoFixtureFetcher, build_snapshot
from releaseseal.snapshot.lineage import resolve_lineage
from releaseseal.snapshot.schema import finalize, make_card, make_snapshot, make_source
from releaseseal.verify import verify
from releaseseal.verify.lineage_v2 import (alias_index, classify_origin, norm_name, pair_state,
                                           render_summary, resolve)

V2 = "lineage-v2"
LICENSE_V1_SHA256 = "080817e3626d8889179541c40bd70dcb53ed949d290e46e37cb5a5dee4ee7a5e"

UNSLOTH_CARD = """
# Uploaded  model

- **Developed by:** someone
- **License:** apache-2.0
- **Finetuned from model :** some-org/some-base

This llama model was trained 2x faster with [Unsloth](https://github.com/unslothai/unsloth) and Huggingface's TRL library.

[<img src="https://raw.githubusercontent.com/unslothai/unsloth/main/images/unsloth%20made%20with%20love.png" width="200"/>](https://github.com/unslothai/unsloth)
"""


def _snap(license=None, *, license_name=None, bases=(), lineage=None, prose="A hand-written card."):
    yaml = {}
    if license is not None:
        yaml["license"] = license
    if license_name is not None:
        yaml["license_name"] = license_name
    if bases:
        yaml["base_model"] = list(bases)
    claims = cardparse.extract_claims(yaml, prose)
    return finalize(make_snapshot(
        captured_at="2026-12-13", source=make_source("hf", repo_id="x/release", revision="0" * 40),
        card=make_card(yaml=yaml, prose=prose, claims=claims), lineage=lineage or {}))


def _node(license=None, *, license_name=None, resolved=True, depth=1, raw=True, beyond=None):
    n = {"license": (license[0] if isinstance(license, list) else license), "notice_present_in_ancestor": False,
         "depth": depth, "parent": None, "resolved": resolved}
    if isinstance(n["license"], str):
        n["license"] = n["license"].lower()
    if raw:
        n["license_raw"] = ({"license": license, "license_name": license_name, "license_link": None}
                            if resolved else None)
    if beyond:
        n["bases_beyond_cap"] = beyond
    return n


def _one(release, ancestor, **kw):
    """Run lineage-v2 on a one-ancestor release; return (doc, pair)."""
    anc_kw = {k[4:]: v for k, v in kw.items() if k.startswith("anc_")}
    rel_kw = {k: v for k, v in kw.items() if not k.startswith("anc_")}
    s = _snap(release, bases=["a/anc"], lineage={"a/anc": _node(ancestor, **anc_kw)}, **rel_kw)
    doc = verify(s, profile=V2)
    return doc, doc["v3_status"]["pairs"][0]


def _v3(doc):
    return [f for f in doc["findings"] if f["check"] == "V3"]


# --- packs / profiles (additive) --------------------------------------------

def test_license_terms_v1_is_byte_unchanged():
    with open(pack_path("license-terms-v1"), "rb") as fh:
        assert hashlib.sha256(fh.read()).hexdigest() == LICENSE_V1_SHA256


def test_default_profile_is_unchanged_and_v2_is_opt_in():
    assert DEFAULT_PACK_IDS == ("hub-metadata-v1", "gpai-eu-v3", "license-terms-v1", "fingerprints-v1")
    assert PROFILES["default"] == DEFAULT_PACK_IDS
    v2 = profile_pack_ids(V2)
    assert "license-terms-v2" in v2 and "card-templates-v1" in v2 and "license-terms-v1" not in v2
    with pytest.raises(ValueError):
        profile_pack_ids("nope")


def test_v2_packs_load_and_aliases_are_unambiguous():
    lic = load_pack("license-terms-v2")
    assert lic["version"] == "2.0.0" and lic["states"] == ["consistent", "conflict", "undeterminable", "not_checked"]
    seen = {}
    for eid, e in lic["licenses"].items():
        assert e["class"] in lic["classes"], eid
        for a in [eid] + e["aliases"]:
            k = norm_name(a)
            assert seen.setdefault(k, eid) == eid, f"alias {a!r} maps to {seen[k]} and {eid}"
    tp = load_pack("card-templates-v1")
    assert tp["thresholds"] == {"template_default_min_anchors": 5, "detected_min_anchors": 3}
    for t in tp["templates"]:
        for a in t["fingerprint"]["anchors"]:
            re.compile(a["pattern"])


# --- resolution (G1, G2, G3) -------------------------------------------------

@pytest.mark.parametrize("raw,expect", [
    ({"license": "llama3"}, ("llama3", None)),
    ({"license": "llama-3-community"}, ("llama3", None)),          # v1 key is an alias
    ({"license": "Llama3.1"}, ("llama3.1", None)),
    ({"license": "llama3.2"}, ("llama3.2", None)),
    ({"license": "Apache-2.0"}, ("apache-2.0", None)),
    ({"license": ["mit"]}, ("mit", None)),                          # 1-element list
    ({"license": ["mit", "apache-2.0"]}, (None, "multi_license")),  # G3: never first-only
    ({"license": None}, (None, "undeclared")),
    ({"license": "other"}, (None, "other_unrecognized")),
    ({"license": "other", "license_name": "qwen-research"}, ("qwen-research", None)),
    ({"license": "other", "license_name": "Tongyi Qianwen"}, ("tongyi-qianwen", None)),
    ({"license": "other", "license_name": "Acme Model License 2"}, ("other:acme-model-license-2", None)),
    ({"license": "made-up-license"}, (None, "id_unrecognized")),
    ({"license": "gpl"}, (None, "id_unrecognized")),                # version-ambiguous: not guessed
])
def test_resolve(raw, expect):
    r = resolve(raw, load_pack("license-terms-v2"))
    assert (r["id"], r["problem"]) == expect


def test_alias_index_covers_v1_keys():
    idx = alias_index(load_pack("license-terms-v2"))
    for k in load_pack("license-terms-v1")["licenses"]:
        assert norm_name(k) in idx, k


# --- the pair rule (S1-PREREG §2) --------------------------------------------

@pytest.mark.parametrize("release,ancestor,state,x", [
    ("mit", "apache-2.0", "consistent", None),                    # G4 corrected
    ("llama3.1", "apache-2.0", "consistent", None),
    ("apache-2.0", "cc-by-4.0", "consistent", None),
    ("apache-2.0", "llama3.1", "conflict", "propagation_missing"),
    ("mit", "gemma", "conflict", "propagation_missing"),
    ("cc-by-4.0", "llama3", "conflict", "propagation_missing"),
    ("llama3", "llama3.1", "undeterminable", "version_mismatch"),
    ("gemma", "llama3", "undeterminable", "cross_family_terms"),
    ("llama3.2", "llama3.2", "consistent", None),
    ("apache-2.0", "cc-by-nc-4.0", "conflict", "license_conflict"),
    ("gpl-3.0", "cc-by-nc-4.0", "conflict", "license_conflict"),
    ("cc-by-nc-sa-4.0", "cc-by-nc-4.0", "consistent", None),
    ("cc-by-nc-nd-4.0", "cc-by-nc-4.0", "consistent", None),
    ("apache-2.0", "cc-by-sa-4.0", "conflict", "license_conflict"),
    ("cc-by-sa-3.0", "cc-by-sa-4.0", "undeterminable", "version_mismatch"),
    ("apache-2.0", "cc-by-nd-4.0", "undeterminable", "ambiguous_terms"),
    ("apache-2.0", "gpl-3.0", "undeterminable", "other_terms"),
    ("apache-2.0", "creativeml-openrail-m", "conflict", "propagation_missing"),
    ("openrail", "creativeml-openrail-m", "undeterminable", "version_mismatch"),
])
def test_pair_rule(release, ancestor, state, x):
    pack = load_pack("license-terms-v2")
    st, y = pair_state(resolve({"license": release}, pack), resolve({"license": ancestor}, pack))
    assert (st, y) == (state, x)


def test_named_release_over_noncommercial_is_undeterminable_not_conflict():
    pack = load_pack("license-terms-v2")
    rel = resolve({"license": "other", "license_name": "Acme License"}, pack)
    assert pair_state(rel, resolve({"license": "cc-by-nc-4.0"}, pack)) == ("undeterminable", "cross_family_terms")


def test_same_named_other_is_consistent_different_is_undeterminable():
    d, p = _one("other", "other", license_name="Acme License", anc_license_name="acme license")
    assert p["state"] == "consistent"
    d, p = _one("other", "other", license_name="Acme License", anc_license_name="Other License")
    assert (p["state"], p["reason"]) == ("undeterminable", "other_terms")


# --- findings: codes, severities, wording -------------------------------------

def test_g4_no_longer_high_under_v2_but_default_unchanged():
    s = _snap("mit", bases=["a/anc"], lineage={"a/anc": _node("apache-2.0")})
    assert "license_incompatible" in {f["code"] for f in _v3(verify(s))}   # default (v1) as before
    doc = verify(s, profile=V2)
    assert _v3(doc) == [] and doc["v3_status"]["counts"]["consistent"] == 1


def test_llama_is_checked_under_v2_but_unknown_under_v1():
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("llama3.1")})
    assert {f["code"] for f in _v3(verify(s))} == {"license_unknown"}
    doc = verify(s, profile=V2)
    (f,) = _v3(doc)
    assert (f["code"], f["severity"], f["subject"]) == ("propagation_missing", "medium", "a/anc")


def test_license_conflict_is_high_with_subject():
    doc, p = _one("apache-2.0", "cc-by-nc-4.0")
    (f,) = _v3(doc)
    assert (f["code"], f["severity"], f["subject"]) == ("license_conflict", "high", "a/anc")
    assert p["code"] == "license_conflict"


def test_undeterminable_findings_carry_reason_and_are_info():
    doc, p = _one("apache-2.0", "gpl-3.0")
    (f,) = _v3(doc)
    assert (f["code"], f["severity"], f["reason"]) == ("license_undeterminable", "info", "other_terms")


def test_release_side_undeterminable_is_one_release_level_finding():
    s = _snap(["mit", "apache-2.0"], bases=["a/x", "a/y"],
              lineage={"a/x": _node("mit"), "a/y": _node("llama3")})
    doc = verify(s, profile=V2)
    v3 = _v3(doc)
    assert len(v3) == 1 and v3[0]["subject"] is None and v3[0]["reason"] == "release_multi_license"
    assert doc["v3_status"]["undeterminable_by_reason"] == {"release_multi_license": 2}


@pytest.mark.parametrize("node,reason", [
    (_node(None, resolved=False), "ancestor_unreachable"),
    (_node(None), "ancestor_undeclared"),
    (_node(["mit", "gpl-3.0"]), "ancestor_multi_license"),
    (_node("other"), "ancestor_other_unrecognized"),
    (_node("other", raw=False), "ancestor_other_unrecognized"),   # pre-extension snapshot fallback
    (_node("weird-1.0"), "ancestor_id_unrecognized"),
    ({"license": None, "depth": 1, "parent": None}, "ancestor_unresolved"),
])
def test_ancestor_side_undeterminable_reasons(node, reason):
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": node})
    p = verify(s, profile=V2)["v3_status"]["pairs"][0]
    assert (p["state"], p["reason"]) == ("undeterminable", reason)


def test_messages_make_no_legal_claim():
    for rel, anc in (("apache-2.0", "cc-by-nc-4.0"), ("apache-2.0", "llama3"), ("apache-2.0", "gpl-3.0")):
        doc, _ = _one(rel, anc)
        for f in _v3(doc):
            assert not re.search(r"violat|illegal|unlawful|infring", f["message"], re.I)


# --- four states + P2 summary --------------------------------------------------

def test_not_checked_when_lineage_absent():
    s = _snap("apache-2.0", bases=["a/anc"])
    assert {f["code"] for f in _v3(verify(s))} == {"license_unknown"}   # v1 unchanged
    st = verify(s, profile=V2)["v3_status"]
    assert st["counts"]["not_checked"] == 1 and st["not_checked_by_reason"] == {"lineage_not_resolved": 1}
    assert "no conflict" not in st["summary"]


def test_p2_summary_never_says_no_conflict_with_undeterminable_or_not_checked():
    s = _snap("apache-2.0", bases=["a/x", "a/y"], lineage={"a/x": _node("mit"), "a/y": _node("other")})
    st = verify(s, profile=V2)["v3_status"]
    assert st["counts"] == {"consistent": 1, "conflict": 0, "undeterminable": 1, "not_checked": 0}
    assert "no conflict" not in st["summary"] and "1 undeterminable" in st["summary"]
    ok = verify(_snap("apache-2.0", bases=["a/x"], lineage={"a/x": _node("mit")}), profile=V2)["v3_status"]
    assert "no conflict within the checked scope" in ok["summary"]
    for counts in ({"consistent": 3, "conflict": 0, "undeterminable": 0, "not_checked": 1},
                   {"consistent": 3, "conflict": 0, "undeterminable": 2, "not_checked": 0}):
        assert "no conflict" not in render_summary({"counts": counts, "table": {}})


def test_root_release_reports_nothing_checked_not_clean():
    doc = verify(_snap("apache-2.0"), profile=V2)
    assert _v3(doc) == [] and "nothing checked" in doc["v3_status"]["summary"]


# --- lineage detail (opt-in snapshot fields) ----------------------------------

def _chain(n, lic="apache-2.0"):
    b = {}
    for i in range(n):
        cd = {"license": lic}
        if i + 1 < n:
            cd["base_model"] = [f"c/{i + 1}"]
        b[f"c/{i}"] = {"info": {"id": f"c/{i}", "cardData": cd}, "tree": []}
    return MultiRepoFixtureFetcher(b)


def test_lineage_detail_off_is_unchanged_and_on_only_adds_fields():
    off = resolve_lineage(_chain(4), ["c/0"], depth=2)
    on = resolve_lineage(_chain(4), ["c/0"], depth=2, detail=True)
    for node in off.values():
        assert set(node) == {"license", "notice_present_in_ancestor", "depth", "parent", "resolved"}
    for k in off:
        assert {kk: vv for kk, vv in on[k].items() if kk not in ("license_raw", "bases_beyond_cap")} == off[k]
    assert on["c/1"]["bases_beyond_cap"] == ["c/2"]
    assert on["c/0"]["license_raw"] == {"license": "apache-2.0", "license_name": None, "license_link": None}


def test_depth_cap_ancestors_are_not_checked():
    snap = build_snapshot("c/0", None, _chain(5), captured_at="2026-12-13", lineage_depth=2, lineage_detail=True)
    st = verify(snap, profile=V2)["v3_status"]
    assert st["not_checked_by_reason"] == {"depth_cap": 1}
    assert "no conflict" not in st["summary"]


def test_build_snapshot_default_has_no_detail_fields():
    snap = build_snapshot("c/0", None, _chain(3), captured_at="2026-12-13")
    assert all("license_raw" not in n for n in snap["lineage"].values())


# --- template origin (E3) ------------------------------------------------------

def _origin(prose, license="apache-2.0"):
    pack = load_pack("license-terms-v2")
    return classify_origin({"card": {"prose": prose}}, load_pack("card-templates-v1"),
                           resolve({"license": license}, pack))


def test_template_default_on_full_unsloth_card():
    o = _origin(UNSLOTH_CARD)
    assert o["origin"] == "template_default" and o["anchors_matched"] == 6


def test_template_edited_when_license_changed_or_partial():
    assert _origin(UNSLOTH_CARD.replace("**License:** apache-2.0", "**License:** mit"), "mit")["origin"] == "template_edited"
    assert _origin(UNSLOTH_CARD, "mit")["origin"] == "template_edited"
    partial = "\n".join(l for l in UNSLOTH_CARD.splitlines()
                        if "Unsloth" not in l and "unsloth" not in l and "Uploaded" not in l)
    assert _origin(partial)["anchors_matched"] == 3
    assert _origin(partial)["origin"] == "template_edited"


def test_explicit_and_unknown():
    assert _origin("# My model\n\nWe fine-tuned it ourselves with Unsloth.")["origin"] == "explicit"
    assert _origin("")["origin"] == "unknown"


def test_origin_is_attached_but_never_changes_severity_or_removes_findings():
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("llama3.2")}, prose=UNSLOTH_CARD)
    (f,) = _v3(verify(s, profile=V2))
    assert (f["code"], f["severity"], f["declaration_origin"]) == ("propagation_missing", "medium", "template_default")
    s2 = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("llama3.2")})
    (f2,) = _v3(verify(s2, profile=V2))
    assert f2["severity"] == f["severity"] and f2["declaration_origin"] == "explicit"


# --- outputs: findings doc, evidence pack, report, CLI ------------------------

def test_status_block_and_pack_record_only_under_v2():
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("other")})
    d1 = verify(s)
    assert "v3_status" not in d1
    p1 = build_pack(s, d1, created_at="2026-12-13")
    assert all(r["type"] != "v3_status" for r in p1["records"])
    d2 = verify(s, profile=V2)
    p2 = build_pack(s, d2, created_at="2026-12-13")
    assert [r["type"] for r in p2["records"]][-1] == "v3_status"
    assert verify_pack(p2, s)["ok"]
    rep = render_report(p2)
    assert "V3 lineage status" in rep and "1 undeterminable" in rep and "no conflict" not in rep
    assert "V3 lineage status" not in render_report(p1)


def test_report_headline_is_recomputed_from_counts():
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("other")})
    d = verify(s, profile=V2)
    d["v3_status"]["summary"] = "V3: no conflict within the checked scope"   # tampered text
    assert "no conflict" not in render_report(build_pack(s, d, created_at="2026-12-13"))


def test_cli_profile_flag(tmp_path, capsys):
    s = _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node("llama3.1")})
    p = tmp_path / "s.json"
    p.write_text(json.dumps(s))
    assert cli_main(["verify", str(p), "--as-of", "2026-12-13"]) == 0
    default_out = json.loads(capsys.readouterr().out)
    assert default_out == verify(s, as_of_now="2026-12-13") and "v3_status" not in default_out
    assert cli_main(["verify", str(p), "--as-of", "2026-12-13", "--profile", "lineage-v2"]) == 0
    v2_out = json.loads(capsys.readouterr().out)
    assert v2_out["v3_status"]["conflict_by_code"] == {"propagation_missing": 1}
    assert "license-terms-v2" in v2_out["rule_packs"] and "license-terms-v1" not in v2_out["rule_packs"]
    out = tmp_path / "pack.json"
    assert cli_main(["pack", str(p), "-o", str(out), "--profile", "lineage-v2"]) == 0
    assert any(r["type"] == "v3_status" for r in json.loads(out.read_text())["records"])
