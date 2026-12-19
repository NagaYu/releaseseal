"""V3 under the opt-in ``lineage-v2`` profile (V3 extension S1; design §2 E1 core + E3).

Active only when the ``license-terms-v2`` pack is loaded. The default profile
(``license-terms-v1``) never reaches this module, so its output is unchanged.

Discipline (design P1/P2):

* Declaration-level only: "declaration X is, under table v2, not consistent with
  ancestor A's declaration Y". Never a legal conclusion.
* Every release x ancestor pair gets exactly one of four states:
  ``consistent`` / ``conflict`` / ``undeterminable`` (with a reason code) /
  ``not_checked``. ``conflict`` carries the finding code (``license_conflict``
  or ``propagation_missing``).
* The summary can say "no conflict" only when there is no undeterminable and
  no not_checked pair (``render_summary``).
* Template origin (``card-templates-v1``) is attached to conflict findings as
  ``declaration_origin``. It never changes a severity and never removes a finding.
"""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from typing import Optional

from .findings import finding, make_evidence

LICENSE_V2 = "license-terms-v2"
TEMPLATES_V1 = "card-templates-v1"
STATES = ("consistent", "conflict", "undeterminable", "not_checked")

_COMMERCIAL_CLASSES = ("permissive", "attribution", "share_alike", "copyleft", "community", "openrail")
_FREE_CLASSES = ("permissive", "attribution")
_CARRY_CLASSES = ("community", "openrail")


def active(ctx) -> bool:
    return LICENSE_V2 in (ctx.packs or {})


# --- license resolution ------------------------------------------------------

def norm_name(val: str) -> str:
    """Normalise a license id / license_name: lower-case, runs of characters
    other than ``[a-z0-9.+]`` -> ``-``, trimmed."""
    return re.sub(r"[^a-z0-9.+]+", "-", val.strip().lower()).strip("-")


@lru_cache(maxsize=None)
def _alias_index(pack_key: tuple) -> dict:
    # pack_key = tuple of (entry_id, tuple(aliases)) so the cache is hashable
    idx = {}
    for eid, aliases in pack_key:
        for a in (eid,) + aliases:
            idx[norm_name(a)] = eid
    return idx


def alias_index(pack: dict) -> dict:
    lic = pack.get("licenses") or {}
    key = tuple(sorted((eid, tuple(e.get("aliases") or [])) for eid, e in lic.items()))
    return _alias_index(key)


def resolve(raw: Optional[dict], pack: dict) -> dict:
    """Resolve a raw declaration ``{license, license_name, license_link}``.

    Returns ``{"id": entry_id | "other:<name>" | None, "class": str | None,
    "group": str | None, "version": str | None, "problem": str | None}``.
    ``problem`` is one of ``undeclared``, ``multi_license``,
    ``other_unrecognized``, ``id_unrecognized`` (then ``id`` is None).
    """
    raw = raw or {}
    out = {"id": None, "class": None, "group": None, "version": None, "problem": None}
    val = raw.get("license")
    if isinstance(val, list):
        vals = [v for v in val if isinstance(v, str) and v.strip()]
        if len(vals) >= 2:
            out["problem"] = "multi_license"
            return out
        val = vals[0] if vals else None
    if not isinstance(val, str) or not val.strip():
        out["problem"] = "undeclared"
        return out
    idx = alias_index(pack)
    table = pack.get("licenses") or {}
    key = norm_name(val)
    if key == "other":
        name = raw.get("license_name")
        if isinstance(name, list):
            name = name[0] if len(name) == 1 and isinstance(name[0], str) else None
        if not isinstance(name, str) or not norm_name(name):
            out["problem"] = "other_unrecognized"
            return out
        nkey = norm_name(name)
        if nkey in idx:
            key = nkey
        else:
            out.update({"id": f"other:{nkey}", "class": "named", "group": f"other:{nkey}"})
            return out
    if key not in idx:
        out["problem"] = "id_unrecognized"
        return out
    eid = idx[key]
    e = table[eid]
    out.update({"id": eid, "class": e.get("class"), "group": e.get("group"), "version": e.get("version")})
    return out


def release_raw(snap: dict) -> dict:
    yaml = (snap.get("card") or {}).get("yaml") or {}
    if not isinstance(yaml, dict):
        yaml = {}
    return {"license": yaml.get("license"), "license_name": yaml.get("license_name"),
            "license_link": yaml.get("license_link")}


def ancestor_raw(node: dict) -> tuple:
    """(raw declaration, problem-override). Uses ``license_raw`` when the
    snapshot was built with lineage detail; otherwise falls back to the
    normalised ``license`` string (cannot see lists or license_name)."""
    if node.get("resolved") is False:
        return None, "unreachable"
    lr = node.get("license_raw")
    if isinstance(lr, dict):
        return lr, None
    lic = node.get("license")
    if lic is None:
        return None, ("undeclared" if node.get("resolved") is True else "unresolved")
    return {"license": lic, "license_name": None, "license_link": None}, None


# --- pair rule (S1-PREREG §2) ------------------------------------------------

def pair_state(rel: dict, anc: dict) -> tuple:
    """Return (state, code_or_reason). For ``conflict`` the second element is the
    finding code; for ``undeterminable`` it is the reason code."""
    if rel["problem"]:
        return "undeterminable", f"release_{rel['problem']}"
    if anc["problem"]:
        return "undeterminable", f"ancestor_{anc['problem']}"
    if rel["id"] == anc["id"]:
        return "consistent", None
    ac, rc = anc["class"], rel["class"]
    same_group = anc["group"] is not None and anc["group"] == rel["group"]
    if ac in _FREE_CLASSES:
        return "consistent", None
    if ac == "no_derivatives":
        return "undeterminable", "ambiguous_terms"
    if ac == "share_alike":
        if same_group:
            return "undeterminable", "version_mismatch"
        return "conflict", "license_conflict"
    if ac == "non_commercial":
        if rc in ("non_commercial", "no_derivatives"):
            return "consistent", None
        if rc in _COMMERCIAL_CLASSES:
            return "conflict", "license_conflict"
        return "undeterminable", "cross_family_terms"
    if ac in _CARRY_CLASSES:
        if same_group:
            return "undeterminable", "version_mismatch"
        if rc in _FREE_CLASSES:
            return "conflict", "propagation_missing"
        return "undeterminable", "cross_family_terms"
    # copyleft, named (different entry), anything else
    return "undeterminable", "other_terms"


# --- template origin (E3) ----------------------------------------------------

def classify_origin(snap: dict, tpack: Optional[dict], rel: dict) -> dict:
    if not tpack:
        return {"origin": None, "template_id": None, "anchors_matched": None}
    prose = (snap.get("card") or {}).get("prose") or ""
    if not isinstance(prose, str) or not prose.strip():
        return {"origin": "unknown", "template_id": None, "anchors_matched": None}
    th = tpack.get("thresholds") or {}
    strong = th.get("template_default_min_anchors", 5)
    detect = th.get("detected_min_anchors", 3)
    text = prose.lower()
    best = None
    for t in tpack.get("templates") or []:
        fp = t.get("fingerprint") or {}
        hits = [a["id"] for a in fp.get("anchors") or [] if re.search(a["pattern"], text, re.M)]
        line_val = None
        lp = fp.get("license_line_pattern")
        if lp:
            m = re.search(lp, text, re.M)
            if m:
                line_val = m.group(1).strip().strip("*`.,;:")
        cand = {"template": t, "n": len(hits), "anchors": hits, "line": line_val}
        if best is None or cand["n"] > best["n"]:
            best = cand
    if best is None or best["n"] < detect:
        return {"origin": "explicit", "template_id": None,
                "anchors_matched": best["n"] if best else 0}
    t = best["template"]
    default = norm_name((t.get("defaults") or {}).get("license") or "")
    yaml_lic = norm_name(rel["id"]) if rel.get("id") else None
    line_ok = best["line"] is None or norm_name(best["line"]) == default
    origin = ("template_default" if best["n"] >= strong and yaml_lic == default and line_ok
              else "template_edited")
    return {"origin": origin, "template_id": t.get("template_id"), "anchors_matched": best["n"],
            "anchors": best["anchors"], "template_license_line": best["line"]}


# --- evaluation ----------------------------------------------------------------

def _decl_str(r: dict) -> Optional[str]:
    return r["id"] if r["id"] else None


def evaluate(snap: dict, ctx) -> dict:
    """Return {"findings": [...], "status": {...}} for the lineage-v2 profile."""
    pack = ctx.packs[LICENSE_V2]
    tpack = ctx.packs.get(TEMPLATES_V1)
    claims = (snap.get("card") or {}).get("claims") or {}
    bases = [str(b) for b in (claims.get("base_model") or [])]
    lineage = snap.get("lineage") or {}
    rel_raw = release_raw(snap)
    rel = resolve(rel_raw, pack)
    origin = classify_origin(snap, tpack, rel)

    pairs = []
    anc_resolved = {}  # ancestor id -> resolved declaration (used by lineage-v2e only)
    beyond = {}
    for anc, node in lineage.items():
        for b in (node or {}).get("bases_beyond_cap") or []:
            if b not in lineage:
                beyond.setdefault(b, anc)
    ids = sorted(set(bases) | set(lineage) | set(beyond))
    for anc in ids:
        node = lineage.get(anc)
        if node is None:
            reason = "depth_cap" if anc in beyond else "lineage_not_resolved"
            pairs.append({"ancestor": anc, "depth": None, "state": "not_checked", "code": None,
                          "reason": reason, "ancestor_license": None})
            continue
        raw, override = ancestor_raw(node)
        a = resolve(raw, pack) if override is None else {
            "id": None, "class": None, "group": None, "version": None, "problem": override}
        anc_resolved[anc] = a
        state, x = pair_state(rel, a)
        pairs.append({"ancestor": anc, "depth": node.get("depth"), "state": state,
                      "code": x if state == "conflict" else None,
                      "reason": x if state == "undeterminable" else None,
                      "ancestor_license": _decl_str(a) or (f"({a['problem']})" if a["problem"] else None)})

    findings = []
    rel_decl = _decl_str(rel) or rel_raw.get("license")
    if pairs and rel["problem"]:
        findings.append(_with(finding(
            "V3", "license_undeterminable", "info",
            f"Release license declaration is undeterminable under {LICENSE_V2} "
            f"(reason: release_{rel['problem']}); compatibility with ancestors is not assessed.",
            evidence=make_evidence(file="README.md", field="license",
                                   expected=f"a license resolvable in {LICENSE_V2}", actual=rel_raw.get("license")),
        ), reason=f"release_{rel['problem']}"))
    for p in pairs:
        anc, where = p["ancestor"], (f" (depth {p['depth']})" if p["depth"] else "")
        if p["state"] == "conflict" and p["code"] == "license_conflict":
            findings.append(_with(finding(
                "V3", "license_conflict", "high",
                f"Declaration '{rel_decl}' is, under {LICENSE_V2}, not consistent with the declaration "
                f"'{p['ancestor_license']}' of ancestor '{anc}'{where}.",
                evidence=make_evidence(file="README.md", field="license",
                                       expected=f"consistent with {p['ancestor_license']}", actual=rel_decl),
                subject=anc), declaration_origin=origin["origin"]))
        elif p["state"] == "conflict" and p["code"] == "propagation_missing":
            findings.append(_with(finding(
                "V3", "propagation_missing", "medium",
                f"Declaration '{rel_decl}' alone does not carry the terms of ancestor '{anc}'{where} "
                f"('{p['ancestor_license']}') under {LICENSE_V2}.",
                evidence=make_evidence(file="README.md", field="license",
                                       expected=f"terms of {p['ancestor_license']} carried", actual=rel_decl),
                subject=anc), declaration_origin=origin["origin"]))
        elif p["state"] == "undeterminable" and not p["reason"].startswith("release_"):
            findings.append(_with(finding(
                "V3", "license_undeterminable", "info",
                f"Pair with ancestor '{anc}'{where} ('{p['ancestor_license']}') is undeterminable under "
                f"{LICENSE_V2} (reason: {p['reason']}); never treated as consistent.",
                evidence=make_evidence(field="base_model", expected="a determinable pair",
                                       actual=p["ancestor_license"]),
                subject=anc), reason=p["reason"]))

    counts = Counter(p["state"] for p in pairs)
    status = {
        "table": {"pack_id": LICENSE_V2, "version": pack.get("version")},
        "templates": ({"pack_id": TEMPLATES_V1, "version": tpack.get("version")} if tpack else None),
        "release_license": {"declared": rel_raw.get("license"), "license_name": rel_raw.get("license_name"),
                            "resolved": rel["id"], "problem": rel["problem"]},
        "declaration_origin": origin,
        "pairs": pairs,
        "counts": {s: counts.get(s, 0) for s in STATES},
        "conflict_by_code": dict(sorted(Counter(p["code"] for p in pairs if p["state"] == "conflict").items())),
        "undeterminable_by_reason": dict(sorted(Counter(p["reason"] for p in pairs
                                                        if p["state"] == "undeterminable").items())),
        "not_checked_by_reason": dict(sorted(Counter(p["reason"] for p in pairs
                                                     if p["state"] == "not_checked").items())),
    }
    # Opt-in lineage-v2e only (E2/E4, E2E4-PREREG): extra findings appended
    # after the pair findings and two extra status blocks. Absent pack ->
    # nothing here runs, so lineage-v2 output is unchanged.
    from . import lineage_v2e as _v2e
    if _v2e.active(ctx):
        extra = _v2e.evaluate_extra(snap, ctx, pairs, anc_resolved, bases)
        findings.extend(extra["findings"])
        status["merge"] = extra["merge"]
        status["attribution"] = extra["attribution"]
    status["summary"] = render_summary(status)
    return {"findings": findings, "status": status}


def _with(f: dict, **extra) -> dict:
    f.update(extra)
    return f


def render_summary(status: dict) -> str:
    """One-line V3 summary that cannot say "no conflict" while anything is
    undeterminable or not checked (design P2, enforced here)."""
    c = status.get("counts") or {}
    n = sum(c.get(s, 0) for s in STATES)
    table = status.get("table") or {}
    tv = f"{table.get('pack_id')} {table.get('version')}"
    if n == 0:
        return f"V3 ({tv}): no declared lineage; nothing checked." + _extra_summary(status)
    if c.get("conflict", 0) == 0 and c.get("undeterminable", 0) == 0 and c.get("not_checked", 0) == 0:
        return (f"V3 ({tv}): no conflict within the checked scope ({n} pair(s), all determinable)."
                + _extra_summary(status))
    parts = [f"{c.get('conflict', 0)} conflict(s)"]
    byc = status.get("conflict_by_code") or {}
    if byc:
        parts[0] += " [" + ", ".join(f"{k} {v}" for k, v in byc.items()) + "]"
    und = status.get("undeterminable_by_reason") or {}
    parts.append(f"{c.get('undeterminable', 0)} undeterminable"
                 + (" [" + ", ".join(f"{k} {v}" for k, v in und.items()) + "]" if und else ""))
    nc = status.get("not_checked_by_reason") or {}
    parts.append(f"{c.get('not_checked', 0)} not checked"
                 + (" [" + ", ".join(f"{k} {v}" for k, v in nc.items()) + "]" if nc else ""))
    parts.append(f"{c.get('consistent', 0)} consistent")
    return f"V3 ({tv}): " + "; ".join(parts) + f" — of {n} pair(s)." + _extra_summary(status)


def _extra_summary(status: dict) -> str:
    """lineage-v2e tail (E4/E2). Empty for lineage-v2 (no merge/attribution block)."""
    if "merge" not in status and "attribution" not in status:
        return ""
    from .lineage_v2e import render_extra
    tail = render_extra(status)
    return f" | {tail}" if tail else ""
