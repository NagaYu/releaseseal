"""V3 E4 (merge composition) and E2 (attribution) for the opt-in ``lineage-v2e``
profile. Rules: ``bench/partl/E2E4-PREREG.md`` (fixed before this code); pack
1.1.0 additions: ``bench/partl/E2E4-V11-PREREG.md`` (also fixed before the code).

Active only when the ``attribution-terms-v1`` pack is loaded (profile
``lineage-v2e``). ``lineage-v2`` and the default profile never reach this
module, so their outputs are unchanged.

Discipline (design P1/P2/P5):

* Declaration- and file-level relations under versioned tables, never legal
  conclusions.
* Every gate-counted item is ``consistent`` / ``missing`` (or ``conflict``) /
  ``undeterminable`` (reason) / ``not_checked`` (reason); summaries never say
  "no conflict"/"no missing" while anything is undeterminable or not checked.
* Name prefix (E2-c), display phrase (E2-d) and use policy (E2-e) are signals:
  ``heuristic: true``, ``info``; never counted in gates, summaries or CI.
* ``propagation_missing`` and every lineage-v2 finding are left untouched (D4).
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from .findings import finding, make_evidence

ATTRIBUTION_V1 = "attribution-terms-v1"
LICENSE_V2 = "license-terms-v2"
ITEM_STATES = ("consistent", "missing", "undeterminable", "not_checked")
MERGE_STATES = ("consistent", "conflict", "undeterminable", "not_checked")
_GATE_CHECKS = ("ancestor", "notice_file", "carry_agreement")
_SIGNAL_CHECKS = ("name_prefix", "display_phrase", "use_policy")
_MISSING_CODE = {"notice_file": "notice_missing", "carry_agreement": "terms_copy_missing"}
_SIGNAL_CODE = {"name_prefix": "name_prefix_missing", "display_phrase": "attribution_display_signal",
                "use_policy": "use_policy_signal"}


def active(ctx) -> bool:
    return ATTRIBUTION_V1 in (ctx.packs or {})


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("*", "")).strip()


def _norm_name(s: str) -> str:
    return re.sub(r"[\s_\-]+", " ", s.lower()).strip()


def _has_notice(snap) -> bool:
    from .checks import _has_notice as v1_has_notice  # same detector as v1 attribution_missing
    return v1_has_notice(snap)


# --- E4 ----------------------------------------------------------------------------

def _candidate(eid: str, table: dict) -> dict:
    e = table[eid]
    return {"id": eid, "class": e.get("class"), "group": e.get("group"), "version": e.get("version"),
            "problem": None}


def _e4_1(pairs: list, anc_resolved: dict, table: dict) -> dict:
    from .lineage_v2 import pair_state
    n = len(pairs)
    if any(a["problem"] for a in anc_resolved.values()):
        return {"state": "undeterminable", "reason": "merge_ancestor_undeterminable", "ancestors": n,
                "consistent_candidates": None}
    if any(p["state"] == "not_checked" for p in pairs):
        return {"state": "undeterminable", "reason": "merge_ancestor_not_checked", "ancestors": n,
                "consistent_candidates": None}
    ancs = [anc_resolved[a] for a in sorted(anc_resolved)]
    consistent, all_conflict = [], True
    for d in sorted(table):
        cand = _candidate(d, table)
        states = [pair_state(cand, a) for a in ancs]
        if not any(s == ("conflict", "license_conflict") for s in states):
            all_conflict = False
        if all(s[0] == "consistent" or s == ("conflict", "propagation_missing") for s in states):
            consistent.append(d)
    if ancs and all_conflict:
        return {"state": "conflict", "reason": "no_consistent_declaration", "ancestors": n,
                "consistent_candidates": []}
    if consistent:
        return {"state": "consistent", "reason": None, "ancestors": n, "consistent_candidates": consistent}
    return {"state": "undeterminable", "reason": "no_determinable_candidate", "ancestors": n,
            "consistent_candidates": []}


def _is_local_ref(s: str) -> bool:
    return (s.startswith(("/", "./", "../", "~")) or "/" not in s or s.count("/") >= 2)


def _e4_5(snap: dict, bases: list) -> dict:
    if "merge_config" not in snap:
        return {"state": "not_checked", "reason": "merge_config_not_captured"}
    mc = snap.get("merge_config")
    if mc is None:
        return {"state": "not_checked", "reason": "no_merge_config"}
    out = {"path": mc.get("path"), "sha256": mc.get("sha256"), "sources_raw": list(mc.get("sources") or []),
           "problems": list(mc.get("problems") or [])}
    if out["problems"] or not out["sources_raw"]:
        out.update(state="undeterminable", reason="merge_config_unparsed")
        return out
    norm, loras, local = [], [], []
    for s in out["sources_raw"]:
        m, _, lora = s.partition("+")
        if lora:
            loras.append(lora.strip())
        m = m.split("@", 1)[0].strip()
        if _is_local_ref(m):
            local.append(m)
        elif m not in norm:
            norm.append(m)
    out.update(sources=sorted(norm), lora=sorted(set(loras)), local_paths=sorted(set(local)))
    if local:
        out.update(state="undeterminable", reason="merge_source_local_path")
        return out
    cfg, bm = set(norm), set(bases)
    if cfg == bm:
        out.update(state="consistent", reason=None, case_only=[])
    elif {x.lower() for x in cfg} == {x.lower() for x in bm}:
        out.update(state="consistent", reason=None, case_only=sorted(cfg ^ bm))
    else:
        out.update(state="conflict", reason="merge_sources_mismatch",
                   only_in_config=sorted(cfg - bm), only_in_base_model=sorted(bm - cfg))
    return out


# --- E2 ----------------------------------------------------------------------------

def _license_texts(snap: dict) -> Optional[list]:
    if "license_files" not in snap:
        return None
    return [lf for lf in (snap.get("license_files") or []) if isinstance(lf, dict)]


def _items(snap: dict, pairs: list, anc_resolved: dict, apack: dict, table: dict) -> tuple:
    entries = apack.get("entries") or {}
    items, signals = [], []
    for p in pairs:
        if p["state"] == "not_checked":
            items.append({"check": "ancestor", "entry": None, "ancestors": [p["ancestor"]],
                          "state": "not_checked", "reason": p["reason"]})
    by_entry = {}
    for anc in sorted(anc_resolved):
        a = anc_resolved[anc]
        if a["problem"]:
            items.append({"check": "ancestor", "entry": None, "ancestors": [anc],
                          "state": "undeterminable", "reason": f"ancestor_{a['problem']}"})
        elif a["id"] in entries:
            by_entry.setdefault(a["id"], []).append(anc)

    lineage = snap.get("lineage") or {}
    notice = _has_notice(snap)
    texts = _license_texts(snap)
    norm_texts = None if texts is None else [_norm_text(t["text"]) for t in texts if isinstance(t.get("text"), str)]
    text_gaps = texts is not None and any(not isinstance(t.get("text"), str) for t in texts)
    prose = (snap.get("card") or {}).get("prose") or ""
    prose_n = _norm_text(prose) if isinstance(prose, str) else ""
    files_up = [str(f.get("path", "")).rsplit("/", 1)[-1].upper() for f in snap.get("files") or []]
    repo = (snap.get("source") or {}).get("repo_id")
    relation = ((snap.get("card") or {}).get("claims") or {}).get("base_model_relation")

    def phrase_entry_found(eid):
        ca = (entries.get(eid) or {}).get("conditions", {}).get("carry_agreement") or {}
        ph = ca.get("phrase")
        return bool(ph) and norm_texts is not None and any(ph in t for t in norm_texts)

    for eid in sorted(by_entry):
        ancs = by_entry[eid]
        cond = (entries[eid] or {}).get("conditions") or {}
        # E2-a notice file
        nf = cond.get("notice_file")
        if nf is not None:
            if nf.get("modelled") is False:
                items.append({"check": "notice_file", "entry": eid, "ancestors": ancs,
                              "state": "not_checked", "reason": "not_modelled"})
            else:
                req = ancs
                if nf.get("required") == "if_ancestor_ships":
                    unknown = [x for x in ancs if (lineage.get(x) or {}).get("notice_present_in_ancestor") is None]
                    req = [x for x in ancs if (lineage.get(x) or {}).get("notice_present_in_ancestor") is True]
                    if unknown:
                        items.append({"check": "notice_file", "entry": eid, "ancestors": unknown,
                                      "state": "undeterminable", "reason": "ancestor_files_unknown"})
                if req:
                    items.append({"check": "notice_file", "entry": eid, "ancestors": req,
                                  "state": "consistent" if notice else "missing", "reason": None})
        # E2-b copy of the terms
        ca = cond.get("carry_agreement")
        if ca is not None and ca.get("required"):
            it = {"check": "carry_agreement", "entry": eid, "ancestors": ancs}
            if norm_texts is None:
                it.update(state="undeterminable", reason="release_license_text_absent", carry_evidence=None)
            elif phrase_entry_found(eid):
                it.update(state="consistent", reason=None, carry_evidence="agreement_copy")
            else:
                group = (table.get(eid) or {}).get("group")
                sib = [o for o in sorted(entries) if o != eid and (table.get(o) or {}).get("group") == group
                       and phrase_entry_found(o)]
                ev = "notice_only" if notice else "none"
                if sib:
                    it.update(state="undeterminable", reason="version_mismatch", carry_evidence=ev,
                              found_entries=sib)
                elif text_gaps:
                    it.update(state="undeterminable", reason="license_text_unavailable", carry_evidence=None)
                else:
                    it.update(state="missing", reason=None, carry_evidence=ev)
            items.append(it)
        # E2-c name prefix (signal)
        npf = cond.get("name_prefix")
        if npf is not None:
            it = {"check": "name_prefix", "entry": eid, "ancestors": ancs, "value": npf.get("value")}
            if not repo:
                it.update(state="not_checked", reason="no_repo_name")
            elif relation == "quantized":
                it.update(state="undeterminable", reason="ambiguous_terms")
            else:
                name = _norm_name(str(repo).split("/", 1)[-1])
                # 1.1.0 ``variants`` (E2E4-V11-PREREG §2.3); absent -> value only (1.0.0).
                vals = [npf.get("value") or ""] + list(npf.get("variants") or [])
                ok = any(name.startswith(_norm_name(v)) for v in vals)
                it.update(state="consistent" if ok else "missing", reason=None, repo_name=str(repo).split("/", 1)[-1])
            signals.append(it)
        # E2-d display phrase (signal)
        dp = cond.get("display_phrase")
        if dp is not None:
            it = {"check": "display_phrase", "entry": eid, "ancestors": ancs, "phrases": dp.get("phrases")}
            if not prose_n:
                it.update(state="undeterminable", reason="no_card_text")
            else:
                ok = any(_norm_text(ph) in prose_n for ph in dp.get("phrases") or [])
                it.update(state="consistent" if ok else "missing", reason=None)
            signals.append(it)
        # E2-e use policy (signal)
        up = cond.get("use_policy")
        if up is not None:
            it = {"check": "use_policy", "entry": eid, "ancestors": ancs}
            if (entries[eid] or {}).get("source") is None:
                it.update(state="undeterminable", reason="source_unpinned")
            else:
                phrases = [_norm_text(ph) for ph in up.get("phrases") or []]
                hay = [prose_n] + (norm_texts or [])
                by_file = any(f.startswith(tuple(up.get("files") or [])) for f in files_up) if up.get("files") else False
                if by_file or any(ph in h for ph in phrases for h in hay if h):
                    it.update(state="consistent", reason=None)
                elif not prose_n and norm_texts is None:
                    it.update(state="undeterminable", reason="no_card_text")
                else:
                    it.update(state="missing", reason=None)
            signals.append(it)

    def order(it, checks):
        return (checks.index(it["check"]), it["entry"] or "", it["ancestors"])
    items.sort(key=lambda it: order(it, _GATE_CHECKS))
    signals.sort(key=lambda it: order(it, _SIGNAL_CHECKS))
    return items, signals


# --- evaluation ----------------------------------------------------------------------

def evaluate_extra(snap: dict, ctx, pairs: list, anc_resolved: dict, bases: list) -> dict:
    """Return {"findings": [...], "merge": {...}, "attribution": {...}}."""
    apack = ctx.packs[ATTRIBUTION_V1]
    table = (ctx.packs[LICENSE_V2] or {}).get("licenses") or {}
    findings = []

    # E4
    relation = ((snap.get("card") or {}).get("claims") or {}).get("base_model_relation")
    merge = {"applies": len(bases) >= 2, "relation": relation}
    items, signals = _items(snap, pairs, anc_resolved, apack, table)
    if merge["applies"]:
        e41 = _e4_1(pairs, anc_resolved, table)
        e45 = _e4_5(snap, bases)
        carry = [{"condition": it["check"], "entry": it["entry"], "ancestors": it["ancestors"]}
                 for it in items if it["check"] in ("notice_file", "carry_agreement")
                 and it["state"] != "not_checked"]
        prefixes = sorted({_norm_name(s["value"]) for s in signals if s["check"] == "name_prefix" and s.get("value")})
        clash = any(not a.startswith(b) and not b.startswith(a) for a in prefixes for b in prefixes)
        merge.update(e4_1=e41, e4_5=e45, carry_conditions=carry,
                     name_rule={"state": "undeterminable" if clash else "determined",
                                "reason": "name_rule_conflict" if clash else None, "values": prefixes,
                                "signal": True})
        c = Counter([e41["state"], e45["state"]])
        merge["counts"] = {s: c.get(s, 0) for s in MERGE_STATES}
        if e41["state"] == "conflict":
            findings.append(finding(
                "V3", "no_consistent_declaration", "high",
                f"Under {LICENSE_V2}, no declaration among the table's entries is consistent with all "
                f"{e41['ancestors']} ancestor declaration(s) of this multi-base release "
                f"({', '.join(sorted(anc_resolved))}).",
                evidence=make_evidence(field="base_model", expected="a declaration consistent with every ancestor",
                                       actual="none in table v2")))
        elif e41["state"] == "undeterminable":
            findings.append(_with(finding(
                "V3", "license_undeterminable", "info",
                f"Merge composition of {e41['ancestors']} ancestor(s) is undeterminable under {LICENSE_V2} "
                f"(reason: {e41['reason']}); never treated as consistent.",
                evidence=make_evidence(field="base_model", expected="a determinable composition",
                                       actual=e41["reason"])), reason=e41["reason"]))
        findings.extend(_e4_5_findings(e45, bases))
    elif _sources_only(snap, bases, apack):
        # 1.1.0 ``merge_start`` (E2E4-V11-PREREG §2.2): a single-base release that ships a
        # merge config gets E4-5 only; E4-1 is not applicable with one ancestor.
        e45 = _e4_5(snap, bases)
        merge.update(applies=True, scope="sources_only",
                     e4_1={"state": "not_applicable", "reason": "single_base"}, e4_5=e45)
        c = Counter([e45["state"]])
        merge["counts"] = {s: c.get(s, 0) for s in MERGE_STATES}
        findings.extend(_e4_5_findings(e45, bases))
    else:
        merge["counts"] = {s: 0 for s in MERGE_STATES}

    # E2 gate-counted items
    for it in items:
        if it["check"] == "ancestor":
            continue  # already reported per pair by lineage-v2
        ancs = ", ".join(it["ancestors"])
        if it["state"] == "missing":
            if it["check"] == "notice_file":
                msg = (f"The release ships no NOTICE-type file; under {ATTRIBUTION_V1}, ancestor(s) {ancs} "
                       f"('{it['entry']}') carry a Notice-file condition.")
                ev = make_evidence(field="files", expected="NOTICE-type file", actual="absent")
                extra = {}
            else:
                ph = (apack["entries"][it["entry"]]["conditions"]["carry_agreement"]["phrase"])
                msg = (f"No LICENSE-type file of the release contains the '{ph}' text that, under "
                       f"{ATTRIBUTION_V1}, ancestor(s) {ancs} ('{it['entry']}') ask to be provided.")
                ev = make_evidence(field="files", expected=f"a LICENSE-type file containing '{ph}'",
                                   actual="absent")
                extra = {"carry_evidence": it.get("carry_evidence")}
            findings.append(_with(finding("V3", _MISSING_CODE[it["check"]], "medium", msg, evidence=ev,
                                          subject=it["ancestors"][0]),
                                  attribution={"check": it["check"], "entry": it["entry"],
                                               "ancestors": it["ancestors"]}, **extra))
        elif it["state"] == "undeterminable":
            findings.append(_with(finding(
                "V3", "license_undeterminable", "info",
                f"Attribution condition '{it['check']}' of ancestor(s) {ancs} ('{it['entry']}') is "
                f"undeterminable under {ATTRIBUTION_V1} (reason: {it['reason']}); never treated as present.",
                evidence=make_evidence(field="files", expected=f"a determinable {it['check']}",
                                       actual=it["reason"]), subject=it["ancestors"][0]),
                reason=it["reason"],
                attribution={"check": it["check"], "entry": it["entry"], "ancestors": it["ancestors"]}))

    # E2 signals (heuristic, never gate-counted)
    for s in signals:
        if s["state"] != "missing":
            continue
        ancs = ", ".join(s["ancestors"])
        if s["check"] == "name_prefix":
            msg = (f"Signal: the repository name '{s['repo_name']}' does not begin with '{s['value']}' "
                   f"(name rule of ancestor(s) {ancs}, '{s['entry']}'; interpretation ambiguous).")
        elif s["check"] == "display_phrase":
            msg = (f"Signal: the card text does not contain {s['phrases']} (display rule of ancestor(s) "
                   f"{ancs}, '{s['entry']}').")
        else:
            msg = (f"Signal: no reference to the use restrictions of ancestor(s) {ancs} ('{s['entry']}') "
                   f"found in the card text, LICENSE-type files or file names.")
        findings.append(_with(finding("V3", _SIGNAL_CODE[s["check"]], "info", msg, heuristic=True,
                                      evidence=make_evidence(field="card", expected=s["check"], actual="not found"),
                                      subject=s["ancestors"][0]),
                              attribution={"check": s["check"], "entry": s["entry"], "ancestors": s["ancestors"]}))

    c = Counter(it["state"] for it in items)
    attribution = {
        "pack": {"pack_id": ATTRIBUTION_V1, "version": apack.get("version")},
        "items": items,
        "signals": signals,
        "counts": {s: c.get(s, 0) for s in ITEM_STATES},
        "missing_by_code": dict(sorted(Counter(_MISSING_CODE[it["check"]] for it in items
                                               if it["state"] == "missing").items())),
        "undeterminable_by_reason": dict(sorted(Counter(it["reason"] for it in items
                                                        if it["state"] == "undeterminable").items())),
        "not_checked_by_reason": dict(sorted(Counter(it["reason"] for it in items
                                                     if it["state"] == "not_checked").items())),
        "signal_counts": dict(sorted(Counter(f"{s['check']}:{s['state']}" for s in signals).items())),
    }
    return {"findings": findings, "merge": merge, "attribution": attribution}


def _sources_only(snap: dict, bases: list, apack: dict) -> bool:
    """E4-5 alone for a release below the composition threshold (pack ``merge_start``, 1.1.0)."""
    ms = apack.get("merge_start")
    if not isinstance(ms, dict) or ms.get("sources_with_config_min_bases") is None:
        return False  # 1.0.0: E4 starts only at two or more bases
    return (ms["sources_with_config_min_bases"] <= len(bases) < ms.get("composition_min_bases", 2)
            and isinstance(snap.get("merge_config"), dict))


def _e4_5_findings(e45: dict, bases: list) -> list:
    if e45["state"] == "conflict":
        return [_with(finding(
            "V3", "merge_sources_mismatch", "medium",
            f"base_model and the model sources of {e45['path']} differ "
            f"(only in config: {e45['only_in_config']}; only in base_model: {e45['only_in_base_model']}).",
            evidence=make_evidence(file=e45["path"], field="base_model",
                                   expected=sorted(bases), actual=e45["sources"])),
            merge_sources={"only_in_config": e45["only_in_config"],
                           "only_in_base_model": e45["only_in_base_model"]})]
    if e45["state"] == "undeterminable":
        return [_with(finding(
            "V3", "license_undeterminable", "info",
            f"Merge sources of {e45['path']} cannot be compared with base_model "
            f"(reason: {e45['reason']}); never treated as consistent.",
            evidence=make_evidence(file=e45["path"], field="base_model",
                                   expected="hub repository ids", actual=e45["reason"])),
            reason=e45["reason"])]
    return []


def _with(f: dict, **extra) -> dict:
    f.update(extra)
    return f


def open_count(status: dict) -> int:
    """Undeterminable + not_checked over the E4 and gate-counted E2 items."""
    n = 0
    for blk in ("merge", "attribution"):
        c = (status.get(blk) or {}).get("counts") or {}
        n += c.get("undeterminable", 0) + c.get("not_checked", 0)
    return n


def render_extra(status: dict) -> str:
    """Summary tail for E4/E2 (P2: no "consistent"/"no missing" while open)."""
    parts = []
    m = status.get("merge")
    if m is not None:
        if not m.get("applies"):
            parts.append("E4: not a multi-base release")
        else:
            e1, e5 = m["e4_1"], m["e4_5"]

            def st(x):
                return x["state"] + (f" [{x['reason']}]" if x.get("reason") else "")
            parts.append(f"E4: composition {st(e1)}; merge sources {st(e5)}")
    a = status.get("attribution")
    if a is not None:
        c = a.get("counts") or {}
        n = sum(c.get(s, 0) for s in ITEM_STATES)
        sig = sum(1 for s in a.get("signals") or [] if s.get("state") == "missing")
        if n == 0:
            parts.append(f"E2: no attribution condition in scope; {sig} signal(s), not counted")
        elif c.get("missing", 0) == 0 and c.get("undeterminable", 0) == 0 and c.get("not_checked", 0) == 0:
            parts.append(f"E2: no missing attribution within the checked scope ({n} condition(s), all "
                         f"determinable); {sig} signal(s), not counted")
        else:
            mb = a.get("missing_by_code") or {}
            ub = a.get("undeterminable_by_reason") or {}
            nb = a.get("not_checked_by_reason") or {}

            def br(d):
                return (" [" + ", ".join(f"{k} {v}" for k, v in d.items()) + "]") if d else ""
            parts.append(f"E2: {c.get('missing', 0)} missing{br(mb)}; {c.get('undeterminable', 0)} "
                         f"undeterminable{br(ub)}; {c.get('not_checked', 0)} not checked{br(nb)}; "
                         f"{c.get('consistent', 0)} consistent — of {n} condition(s); {sig} signal(s), not counted")
    return " | ".join(parts)
