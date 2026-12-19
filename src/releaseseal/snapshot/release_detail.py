"""Opt-in release detail for the ``lineage-v2e`` profile (E2/E4, E2E4-PREREG §2.2).

Two optional top-level snapshot keys, written ONLY when a snapshot is built with
``release_detail=True``; without the flag no key is added and snapshots are
byte-identical to the previous builder (the D-37 pattern):

* ``merge_config`` -- the repository-root ``mergekit_config.yml`` as
  ``{path, sha256, sources, problems}``, or ``None`` if the release has none.
  ``sources`` are the model references *as written*; normalisation (``@rev``,
  ``+lora``, local paths) is the verifier's job, so it stays a versioned rule.
* ``license_files`` -- repository-root ``LICENSE*`` / ``LICENCE*`` /
  ``USE_POLICY*`` / ``*AGREEMENT*`` texts as ``[{path, text}]`` (path order;
  ``text`` None when over the size cap or unreadable).

Only small text files are read; weights never are.
"""
from __future__ import annotations

import hashlib
import re
from typing import Callable, Optional

MERGE_CONFIG_PATH = "mergekit_config.yml"
TEXT_MAX = 64 * 1024
_LICENSE_PREFIXES = ("LICENSE", "LICENCE", "USE_POLICY")
_LICENSE_CONTAINS = ("AGREEMENT",)

# `model:` key at any depth, not preceded by a word character (so `base_model:`
# does not match). Value: quoted string or a bare token up to , } ] # or space.
_MODEL_KEY = re.compile(r"(?<![\w])model\s*:\s*(\"[^\"]*\"|'[^']*'|[^\s,}\]#]*)")
_TOP_BASE = re.compile(r"^base_model\s*:\s*(\"[^\"]*\"|'[^']*'|[^\s#]*)")


def is_license_file(path: str) -> bool:
    if "/" in path:
        return False
    up = path.upper()
    return up.startswith(_LICENSE_PREFIXES) or any(c in up for c in _LICENSE_CONTAINS)


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v.strip()


def extract_merge_sources(text: str) -> tuple:
    """(sources, problems) from a mergekit config text (E2E4-PREREG §3.5).

    Line-based on purpose (no YAML library in the stdlib, D-48): the top-level
    ``base_model:`` scalar and every ``model:`` key's scalar value. An empty
    value (a nested ``model:`` mapping) is recorded as ``structured_model_ref``.
    """
    sources, problems = [], []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0] if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        m = _TOP_BASE.match(line)
        if m:
            v = _unquote(m.group(1))
            if v:
                sources.append(v)
            elif "structured_model_ref" not in problems:
                problems.append("structured_model_ref")
            continue
        for m in _MODEL_KEY.finditer(line):
            v = _unquote(m.group(1))
            if v:
                sources.append(v)
            elif "structured_model_ref" not in problems:
                problems.append("structured_model_ref")
    out = []
    for s in sources:
        if s not in out:
            out.append(s)
    if not out and "no_model_refs" not in problems:
        problems.append("no_model_refs")
    return out, problems


def capture(entries: list, read_text: Callable[[str], Optional[str]]) -> dict:
    """Build the two optional keys.

    ``entries``: ``[(path, size_or_None)]`` of the release's files.
    ``read_text(path)``: the file's text, or None when it cannot be read.
    """
    sizes = {p: s for p, s in entries}
    merge = None
    if MERGE_CONFIG_PATH in sizes:
        size = sizes[MERGE_CONFIG_PATH]
        if size is not None and size > TEXT_MAX:
            merge = {"path": MERGE_CONFIG_PATH, "sha256": None, "sources": [], "problems": ["too_large"]}
        else:
            text = read_text(MERGE_CONFIG_PATH)
            if text is None:
                merge = {"path": MERGE_CONFIG_PATH, "sha256": None, "sources": [], "problems": ["fetch_failed"]}
            elif len(text.encode("utf-8")) > TEXT_MAX:
                merge = {"path": MERGE_CONFIG_PATH, "sha256": None, "sources": [], "problems": ["too_large"]}
            else:
                sources, problems = extract_merge_sources(text)
                merge = {"path": MERGE_CONFIG_PATH,
                         "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                         "sources": sources, "problems": problems}
    lic = []
    for p in sorted(sizes):
        if not is_license_file(p):
            continue
        size = sizes[p]
        text = None
        if size is None or size <= TEXT_MAX:
            text = read_text(p)
            if text is not None and len(text.encode("utf-8")) > TEXT_MAX:
                text = None
        lic.append({"path": p, "text": text})
    return {"merge_config": merge, "license_files": lic}
