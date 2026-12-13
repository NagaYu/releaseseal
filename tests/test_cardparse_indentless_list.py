"""Regression — indentless block sequences in card front matter.

The Hub (and PyYAML's default dumper) write a list under a key with no extra
indentation::

    base_model:
    - org/Base

Before the fix the minimal parser read the value as ``None`` *and* stopped the
enclosing map at the ``- `` line, silently dropping every key after it. The
``hf`` adapter is unaffected (it uses the API's parsed ``cardData``); the
``local`` model/dataset adapters parse README front matter with this parser.
"""
import json

from releaseseal.snapshot import cardparse
from releaseseal.snapshot.local_adapter import snapshot_from_dir


def _yaml(body):
    y, _ = cardparse.parse_front_matter("---\n" + body + "\n---\n# Card\n")
    return y


# --- the four declaration shapes named in the task ------------------------- #

def test_hub_form_indentless_base_model_list():
    y = _yaml("license: apache-2.0\nbase_model:\n- org/Base\n- org/Other\n"
              "base_model_relation: merge\npipeline_tag: text-generation")
    assert y == {"license": "apache-2.0", "base_model": ["org/Base", "org/Other"],
                 "base_model_relation": "merge", "pipeline_tag": "text-generation"}


def test_indented_form_unchanged():
    y = _yaml("license: apache-2.0\nbase_model:\n  - org/Base\n  - org/Other\n"
              "base_model_relation: merge")
    assert y == {"license": "apache-2.0", "base_model": ["org/Base", "org/Other"],
                 "base_model_relation": "merge"}


def test_hub_and_indented_forms_parse_identically():
    hub = "base_model:\n- org/Base\nlicense:\n- mit\ntags:\n- a\n- b\nlanguage: en"
    ind = "base_model:\n  - org/Base\nlicense:\n  - mit\ntags:\n  - a\n  - b\nlanguage: en"
    assert _yaml(hub) == _yaml(ind)


def test_single_value_scalar_unchanged():
    y = _yaml("license: mit\nbase_model: org/Base\nbase_model_relation: finetune")
    assert y == {"license": "mit", "base_model": "org/Base", "base_model_relation": "finetune"}


def test_license_as_indentless_list():
    y = _yaml("license:\n- apache-2.0\n- mit\nbase_model: org/Base")
    assert y == {"license": ["apache-2.0", "mit"], "base_model": "org/Base"}


def test_single_item_license_list():
    y = _yaml("license:\n- other\nlicense_name: acme-research\nlicense_link: LICENSE")
    assert y == {"license": ["other"], "license_name": "acme-research", "license_link": "LICENSE"}


# --- keys after the list are no longer dropped ----------------------------- #

def test_keys_after_indentless_list_survive():
    y = _yaml("base_model:\n- org/Base\nlicense: llama3.1\ntags:\n- x\ndatasets:\n- d/one")
    assert y["license"] == "llama3.1"
    assert y["tags"] == ["x"]
    assert y["datasets"] == ["d/one"]


def test_hub_style_model_index_nested_indentless():
    body = ("license: mit\nmodel-index:\n- name: m\n  results:\n  - task:\n"
            "      type: text-generation\n    dataset:\n      name: d\n      type: d\n"
            "    metrics:\n    - type: acc\n      value: 0.5\n    - type: f1\n      value: 0.25\n"
            "- name: m2\n  results: []\nbase_model:\n- org/Base")
    y = _yaml(body)
    assert y["license"] == "mit"
    assert y["base_model"] == ["org/Base"]
    mi = y["model-index"]
    assert [e["name"] for e in mi] == ["m", "m2"]
    r = mi[0]["results"][0]
    assert r["task"] == {"type": "text-generation"}
    assert r["metrics"] == [{"type": "acc", "value": 0.5}, {"type": "f1", "value": 0.25}]
    assert mi[1]["results"] == []


def test_indentless_list_in_nested_map():
    y = _yaml("a:\n  b:\n  - x\n  - y\n  c: 1\nd: 2")
    assert y == {"a": {"b": ["x", "y"], "c": 1}, "d": 2}


def test_indentless_list_with_anchor_and_alias():
    y = _yaml("base_model: &b\n- org/Base\nalso: *b\nlicense: mit")
    assert y == {"base_model": ["org/Base"], "also": ["org/Base"], "license": "mit"}


def test_indentless_list_with_comments():
    y = _yaml("base_model:  # bases\n- org/Base  # primary\n# full-line\nlicense: mit")
    assert y == {"base_model": ["org/Base"], "license": "mit"}


def test_empty_value_followed_by_key_still_none():
    y = _yaml("base_model:\nlicense: mit")
    assert y == {"base_model": None, "license": "mit"}


# --- claims + local adapter end to end ------------------------------------- #

def test_claims_from_hub_form():
    y, prose = cardparse.parse_front_matter(
        "---\nlicense:\n- apache-2.0\nbase_model:\n- org/Base\nbase_model_relation: finetune\n"
        "---\n# M\n")
    c = cardparse.extract_claims(y, prose)
    assert c["license"] == "apache-2.0"
    assert c["base_model"] == ["org/Base"]
    assert c["base_model_relation"] == "finetune"


def test_local_adapter_hub_form(tmp_path):
    (tmp_path / "README.md").write_text(
        "---\nbase_model:\n- org/Base\nlicense: mit\nlibrary_name: transformers\n---\n# Demo\n",
        encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"model_type": "llama"}), encoding="utf-8")
    snap = snapshot_from_dir(str(tmp_path))
    assert snap["card"]["yaml"]["base_model"] == ["org/Base"]
    assert snap["card"]["yaml"]["library_name"] == "transformers"
    assert snap["card"]["claims"]["base_model"] == ["org/Base"]
    assert snap["card"]["claims"]["license"] == "mit"
