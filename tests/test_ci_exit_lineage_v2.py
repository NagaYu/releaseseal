"""``verify --ci`` exit codes (L1-PREREG §7, owner decision 2026-12-13).

Default profile: unchanged (1 if any non-heuristic V1-V7 finding, else 0).
``lineage-v2`` only:
  1 -- a non-heuristic V1-V7 finding other than V3 ``license_undeterminable``
       (``license_conflict`` / ``propagation_missing`` / anything else, as before)
  3 -- none of those, but a V3 pair is undeterminable or not checked
  0 -- neither
"""
import json
import os

import pytest

import releaseseal.verify as verify_mod
from releaseseal.cli import ci_exit_code, main
from releaseseal.verify import verify
from conftest import FIXTURES
from test_lineage_v2 import _node, _snap

V2 = "lineage-v2"


def _rel(anc_license, **kw):
    return _snap("apache-2.0", bases=["a/anc"], lineage={"a/anc": _node(anc_license, **kw)})


SNAPS = {
    "consistent": lambda: _rel("mit"),
    "undeterminable": lambda: _rel("cc-by-nd-4.0"),            # ambiguous_terms
    "propagation_missing": lambda: _rel("llama3.1"),
    "license_conflict": lambda: _rel("cc-by-nc-4.0"),
    "not_checked": lambda: _snap("apache-2.0", bases=["a/anc"], lineage={}),
    "release_undeclared": lambda: _snap(None, bases=["a/anc"], lineage={"a/anc": _node("mit")}),
    "root": lambda: _snap("apache-2.0"),
}


def _v3_only(doc):
    """The synthetic cards also raise V4 doc_gap findings; drop every non-V3
    finding to isolate the V3 part of the rule."""
    d = dict(doc)
    d["findings"] = [f for f in doc["findings"] if f["check"] == "V3"]
    return d


# --- the rule on lineage-v2 findings documents ------------------------------ #

@pytest.mark.parametrize("name,expected", [
    ("consistent", 0),
    ("root", 0),                     # no declared lineage: nothing checked, nothing open
    ("undeterminable", 3),
    ("release_undeclared", 3),
    ("not_checked", 3),              # not_checked raises no finding but is still open
    ("propagation_missing", 1),
    ("license_conflict", 1),
])
def test_lineage_v2_exit_code_v3_part(name, expected):
    doc = verify(SNAPS[name](), profile=V2)
    assert ci_exit_code(_v3_only(doc), V2) == expected


def test_lineage_v2_state_preconditions():
    """Guard: the fixtures really are in the states the table above assumes."""
    c = lambda n: verify(SNAPS[n](), profile=V2)["v3_status"]["counts"]  # noqa: E731
    assert c("consistent") == {"consistent": 1, "conflict": 0, "undeterminable": 0, "not_checked": 0}
    assert c("undeterminable")["undeterminable"] == 1
    assert c("not_checked")["not_checked"] == 1
    assert c("propagation_missing")["conflict"] == 1
    assert c("license_conflict")["conflict"] == 1
    assert sum(c("root").values()) == 0


def test_lineage_v2_other_nonheuristic_finding_is_1_even_with_undeterminable():
    doc = verify(SNAPS["undeterminable"](), profile=V2)
    assert any(f["check"] == "V4" for f in doc["findings"])
    assert ci_exit_code(doc, V2) == 1


def test_lineage_v2_conflict_beats_undeterminable():
    s = _snap("apache-2.0", bases=["a/one", "a/two"],
              lineage={"a/one": _node("cc-by-nc-4.0"), "a/two": _node("cc-by-nd-4.0")})
    doc = _v3_only(verify(s, profile=V2))
    assert doc["findings"] and ci_exit_code(doc, V2) == 1


def test_lineage_v2_heuristic_and_v8_findings_do_not_count():
    doc = _v3_only(verify(SNAPS["consistent"](), profile=V2))
    doc["findings"] = doc["findings"] + [
        {"check": "V6", "code": "x", "severity": "low", "heuristic": True},
        {"check": "V8", "code": "y", "severity": "info", "heuristic": False},
    ]
    assert ci_exit_code(doc, V2) == 0


def test_lineage_v2_undeterminable_finding_without_status_is_3():
    doc = {"findings": [{"check": "V3", "code": "license_undeterminable", "severity": "info",
                         "heuristic": False}]}
    assert ci_exit_code(doc, V2) == 3


# --- default profile unchanged ---------------------------------------------- #

@pytest.mark.parametrize("name", sorted(SNAPS))
def test_default_profile_rule_unchanged(name):
    doc = verify(SNAPS[name]())
    counted = [f for f in doc["findings"] if not f.get("heuristic") and f["check"] != "V8"]
    assert ci_exit_code(doc, None) == (1 if counted else 0)
    assert ci_exit_code(_v3_only(doc), None) == (1 if _v3_only(doc)["findings"] else 0)
    assert "v3_status" not in doc


def test_default_profile_never_returns_3():
    doc = {"findings": [{"check": "V3", "code": "license_undeterminable", "severity": "info",
                         "heuristic": False}],
           "v3_status": {"counts": {"undeterminable": 1}}}
    assert ci_exit_code(doc, None) == 1
    assert ci_exit_code({"findings": [], "v3_status": {"counts": {"not_checked": 2}}}, None) == 0


# --- CLI end to end ---------------------------------------------------------- #

def _write(tmp_path, snap, name="snap.json"):
    p = tmp_path / name
    p.write_text(json.dumps(snap), encoding="utf-8")
    return str(p)


@pytest.fixture
def v3_only_verify(monkeypatch):
    real = verify_mod.verify

    def fake(snapshot, **kw):
        return _v3_only(real(snapshot, **kw))
    monkeypatch.setattr(verify_mod, "verify", fake)


@pytest.mark.parametrize("name,expected", [
    ("consistent", 0), ("undeterminable", 3), ("not_checked", 3),
    ("propagation_missing", 1), ("license_conflict", 1),
])
def test_cli_lineage_v2_exit_codes(tmp_path, v3_only_verify, name, expected):
    p = _write(tmp_path, SNAPS[name]())
    assert main(["verify", p, "--ci", "--profile", V2, "-o", str(tmp_path / "f.json")]) == expected
    # without --ci the exit code stays 0
    assert main(["verify", p, "--profile", V2, "-o", str(tmp_path / "g.json")]) == 0


def test_cli_lineage_v2_real_checks_undeterminable_with_doc_gaps_is_1(tmp_path):
    p = _write(tmp_path, SNAPS["undeterminable"]())
    assert main(["verify", p, "--ci", "--profile", V2, "-o", str(tmp_path / "f.json")]) == 1


def test_cli_default_profile_exit_codes_unchanged(tmp_path, v3_only_verify):
    # undeterminable-shaped lineage under the default profile: v1 logic, exit 1 / 0
    p = _write(tmp_path, SNAPS["undeterminable"]())
    assert main(["verify", p, "--ci", "-o", str(tmp_path / "f.json")]) == 1
    p0 = _write(tmp_path, SNAPS["root"](), "root.json")
    assert main(["verify", p0, "--ci", "-o", str(tmp_path / "g.json")]) == 0
    pn = _write(tmp_path, SNAPS["not_checked"](), "nc.json")
    assert main(["verify", pn, "--ci", "--profile", "default", "-o", str(tmp_path / "h.json")]) == 1


def test_cli_default_fixture_flow_unchanged(tmp_path):
    snap_p = tmp_path / "snap.json"
    assert main(["snapshot", "--hf", "acme/tiny-undocumented",
                 "--hf-fixture", os.path.join(FIXTURES, "hf", "tiny-doc-gaps.json"),
                 "-o", str(snap_p)]) == 0
    assert main(["verify", str(snap_p), "--ci", "-o", str(tmp_path / "f.json")]) == 1
    assert main(["verify", str(snap_p), "-o", str(tmp_path / "g.json")]) == 0


def test_cli_default_output_bytes_unaffected_by_ci_flag(tmp_path):
    p = _write(tmp_path, SNAPS["undeterminable"]())
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    main(["verify", p, "-o", str(a)])
    main(["verify", p, "--ci", "-o", str(b)])
    assert a.read_bytes() == b.read_bytes()


# --- --ci-scope v3 (D-51): the exit code from V3 alone, lineage-v2 only ------- #

@pytest.mark.parametrize("name,expected", [
    ("consistent", 0), ("root", 0),
    ("undeterminable", 3), ("release_undeclared", 3), ("not_checked", 3),
    ("propagation_missing", 1), ("license_conflict", 1),
])
def test_scope_v3_rule_with_real_doc_gaps(name, expected):
    """Unlike scope 'all', the V4 doc_gap findings on these cards do not count."""
    doc = verify(SNAPS[name](), profile=V2)
    assert any(f["check"] == "V4" for f in doc["findings"])
    assert ci_exit_code(doc, V2, "v3") == expected
    assert ci_exit_code(doc, V2, "all") == 1
    assert ci_exit_code(doc, V2) == ci_exit_code(doc, V2, "all")


def test_scope_v3_ignores_v3_heuristic():
    doc = verify(SNAPS["consistent"](), profile=V2)
    doc["findings"].append({"check": "V3", "code": "x", "severity": "low", "heuristic": True})
    assert ci_exit_code(doc, V2, "v3") == 0


def test_scope_v3_needs_lineage_v2_and_known_scope():
    doc = verify(SNAPS["consistent"]())
    with pytest.raises(ValueError):
        ci_exit_code(doc, None, "v3")
    with pytest.raises(ValueError):
        ci_exit_code(doc, V2, "v4")


@pytest.mark.parametrize("name,expected", [
    ("consistent", 0), ("undeterminable", 3), ("not_checked", 3),
    ("propagation_missing", 1), ("license_conflict", 1),
])
def test_cli_scope_v3(tmp_path, name, expected):
    p = _write(tmp_path, SNAPS[name]())
    out_v3, out_all = tmp_path / "v3.json", tmp_path / "all.json"
    assert main(["verify", p, "--ci", "--ci-scope", "v3", "--profile", V2, "-o", str(out_v3)]) == expected
    assert main(["verify", p, "--ci", "--ci-scope", "all", "--profile", V2, "-o", str(out_all)]) == 1
    # the scope changes only the exit code, never the findings document
    assert out_v3.read_bytes() == out_all.read_bytes()


def test_cli_scope_all_is_the_default(tmp_path):
    p = _write(tmp_path, SNAPS["undeterminable"]())
    for prof in (["--profile", V2], [], ["--profile", "default"]):
        a = main(["verify", p, "--ci", *prof, "-o", str(tmp_path / "a.json")])
        b = main(["verify", p, "--ci", "--ci-scope", "all", *prof, "-o", str(tmp_path / "b.json")])
        assert a == b == 1
        assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()


def test_cli_scope_v3_misuse_is_exit_2(tmp_path, capsys):
    p = _write(tmp_path, SNAPS["consistent"]())
    out = tmp_path / "f.json"
    assert main(["verify", p, "--ci-scope", "v3", "--profile", V2, "-o", str(out)]) == 2
    assert "requires --ci" in capsys.readouterr().err
    assert main(["verify", p, "--ci", "--ci-scope", "v3", "-o", str(out)]) == 2
    assert "requires --profile lineage-v2" in capsys.readouterr().err
    assert main(["verify", p, "--ci", "--ci-scope", "v3", "--profile", "default", "-o", str(out)]) == 2
    assert not out.exists()  # nothing written on a usage error


def test_cli_scope_v3_dataset_snapshot_is_exit_2(tmp_path, capsys):
    from releaseseal.snapshot.dschema import finalize as dfinalize, make_dsnapshot, make_dsource
    ds = dfinalize(make_dsnapshot(captured_at="2026-12-13", source=make_dsource("local_dataset", path="/x")))
    p = _write(tmp_path, ds, "ds.json")
    out = tmp_path / "f.json"
    assert main(["verify", p, "--ci", "--ci-scope", "v3", "--profile", V2, "-o", str(out)]) == 2
    assert "model snapshots only" in capsys.readouterr().err
    assert not out.exists()
