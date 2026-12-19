# ReleaseSeal

**An offline, deterministic verifier for model-release documentation.** Given a
model release — a Hugging Face repo at a pinned revision, or a local directory —
ReleaseSeal checks whether the release's **documentation and declared metadata
agree with its artifacts and with each other** (config facts, file hashes,
license lineage), and emits a schema-versioned, **hash-chained evidence pack**
plus a human-readable report that anyone can re-verify offline.

> ReleaseSeal produces **evidence**, not a certificate. It reports consistency and
> completeness of a release's documentation; it does **not** certify legal
> compliance, "passing", or fitness for any purpose. A finding is a pointer to a
> place to check, not a verdict.

No servers, no paid APIs, no weight downloads (metadata + small files only), and
deterministic: the core is a pure function `snapshot JSON → findings JSON`.

**Links:** interactive demo (Static Space) —
<https://huggingface.co/spaces/NagaYu/releaseseal-demo> · bench dataset —
<https://huggingface.co/datasets/NagaYu/releaseseal-bench>

## 1. What it is

Eight verification classes over a versioned release **snapshot**:

- **V1 artifact–record mismatch** — files referenced but absent, undocumented
  weights, hash disagreements, safetensors-index size inconsistencies.
- **V2 architecture & scale** — card claims (parameters, context length,
  architecture, base-model relation) vs `config.json` facts and a derived
  parameter estimate.
- **V3 license lineage** — walks the `base_model` chain (recursively, depth-capped,
  cycle-guarded) and checks the declared license against every ancestor, plus
  attribution/NOTICE propagation; unknown ancestors are "undeterminable", never
  guessed compatible.
- **V4 mandatory documentation presence** — EU AI Act Annex XI / XII + GPAI Code
  of Practice items (a **screening signal** — see §6).
- **V5 staleness / revision drift** — card/model-index pointing at another
  revision, stale `as-of` dates, eval results naming another checkpoint.
- **V6 evaluation-claim inconsistency** — model-index vs result files, internal
  conflicts, prose claims contradicting structured values (scale-aware).
- **V7 release completeness** — tokenizer/chat-template/generation-config/weight-map
  internal consistency (can it be loaded as documented?).
- **V8 undeclared-derivation signal** — a heuristic config-fingerprint signal,
  **never** a gate input.

Regulatory and license logic lives in **versioned rule packs** (data), so a legal
amendment is a data release, not a code change.

## 2. Headline result — Part B (audit of 40 popular public models)

A pinned-revision audit of 40 widely-downloaded Hugging Face models, verified with
the frozen verifier (`gpai-eu-v3`), metadata-only. Authoritative figures are from
`reports/partb-v3.md`. Reported **per item**, as missing-documentation counts
(not a bare overall rate):

| Documentation item (EU AI Act) | models missing it |
|---|---|
| Copyright policy — Art. 53(1)(c) | **40 / 40** |
| Public training-content summary — Art. 53(1)(d) | **38 / 40** |
| Training compute — Annex XI 2(d) | **34 / 40** |
| Energy consumption — Annex XI 2(e) | **33 / 40** |
| Testing/validation process — Annex XI 1(e) | **30 / 40** |
| Distribution channels — CoP form | **26 / 40** |
| Acceptable-use policy — Annex XII 2 | **21 / 40** |
| Downstream-integration info — Annex XII 1 | **19 / 40** |
| Evaluation results — Annex XI 2(g) | 14 / 40 |
| Intended use — Annex XI 1(a) | 13 / 40 |
| Input/output modality — Annex XII 3 | 7 / 40 |
| Training-data summary — Annex XI 2(c) | 6 / 40 |

Every audited card is missing at least one item; the most pervasive real gaps are
a **copyright policy** and a **public training-content summary**. **Disclosure:**
2 of the 40 models (`google/gemma-2-2b`, `meta-llama/Llama-3.2-1B`) are gated, so
their `config.json` could not be fetched — their inspection surface was narrower
(card metadata only), not a clean bill. Full per-model detail, with evidence
pointers and v1→v2→v3 comparison, is in `reports/partb.md`, `partb-v2.md`,
`partb-v3.md`.

## 3. How to run

```bash
python3 -m pytest -q                         # offline test suite
export PYTHONPATH=src

# build a snapshot (local directory, or a recorded HF API bundle — no network)
python3 -m releaseseal snapshot --local ./some-release -o snap.json
python3 -m releaseseal snapshot --hf org/model --hf-fixture fixtures/hf/real-tiny-gpt2.json -o snap.json

python3 -m releaseseal verify snap.json -o findings.json
python3 -m releaseseal pack   snap.json -o pack.json --report report.md
python3 -m releaseseal verify-pack pack.json --snapshot snap.json   # offline re-verify

# synthetic bench
python3 -m releaseseal bench generate --seed 0 --ext -o out/bench
python3 -m releaseseal bench score --manifest out/bench/manifest.json
```

A live metadata fetch (for the Part B audit) uses only the HF API and small files;
weights are never downloaded.

### 3.1 Opt-in profile: `lineage-v2` (license lineage under table v2)

The default profile is unchanged. `--profile lineage-v2` runs V3 (license lineage) against a second
license table, `license-terms-v2` 2.0.0, and adds a model-card template check, `card-templates-v1` 1.0.0.
All other checks run as in the default profile.

```bash
export PYTHONPATH=src

# snapshot: --lineage-detail records each ancestor's raw declaration (license list, license_name, license_link)
python3 -m releaseseal snapshot --hf org/model --lineage-detail -o snap.json   # live: HF API metadata only

python3 -m releaseseal verify snap.json --profile lineage-v2 -o findings.json
python3 -m releaseseal pack   snap.json --profile lineage-v2 -o pack.json --report report.md
python3 -m releaseseal verify-pack pack.json --snapshot snap.json

# CI
python3 -m releaseseal verify snap.json --profile lineage-v2 --ci -o findings.json                # exit 0 / 1 / 3, all checks
python3 -m releaseseal verify snap.json --profile lineage-v2 --ci --ci-scope v3 -o findings.json  # exit 0 / 1 / 3, V3 only
```

**What changes.**

- V3 judges each release–ancestor pair under `license-terms-v2` (42 entries, with the Hub's IDs as aliases,
  e.g. `llama3` and `llama-3-community`). Llama-family (Llama 2, 3, 3.1, 3.2, 3.3, 4) and Gemma ancestors are
  now assessed instead of coming out undeterminable:
  - a permissive or attribution-only declaration (e.g. MIT, Apache-2.0) over a Llama- or Gemma-licensed
    ancestor raises `propagation_missing` (medium) — the declaration alone does not carry the ancestor's terms;
  - the same license as the ancestor is consistent; another version of the same family (e.g. `llama3.1` over
    `llama3`) is undeterminable (`version_mismatch`);
  - a permissive ancestor is consistent with any declaration, so MIT over Apache-2.0 is no longer flagged;
  - a non-commercial ancestor under a commercial-permitting declaration, or a share-alike ancestor under a
    license outside its family, raises `license_conflict` (high).
- Every pair gets exactly one state: `consistent`, `conflict`, `undeterminable` (with a reason code such as
  `release_undeclared`, `ancestor_id_unrecognized`, `version_mismatch` or `other_terms`) or `not_checked`
  (`depth_cap`, `lineage_not_resolved`). Undeterminable pairs raise `license_undeterminable` (info). The
  findings document gains a `v3_status` block with the per-pair states and counts; the evidence pack records
  it and the Markdown report prints a "V3 lineage status" section.
- Template check: `card-templates-v1` recognises the model card that the Unsloth fine-tuning tool writes on
  upload, and labels the release's declaration `template_default` (the license is still the template's
  default), `template_edited`, `explicit` or `unknown`. The label is attached to conflict findings as
  `declaration_origin`. It never changes a severity and never removes a finding.

**Undeterminable is never reported as clean.** The status line says "no conflict within the checked scope"
only when every pair is determinable and checked. With `--ci`:

| Exit | `--ci` (scope `all`, the default) | `--ci --ci-scope v3` |
|---|---|---|
| 1 | a declaration conflict or missing propagation, or any other non-heuristic V1–V7 finding | a V3 `license_conflict` or `propagation_missing` |
| 3 | none of those, but at least one ancestor pair is undeterminable or not checked | the same, counting V3 only |
| 0 | neither | neither |

Under the default scope, findings from other checks (most often V4 documentation gaps) also give exit 1, so 3
appears only when they raise nothing. Use `--ci-scope v3` if your pipeline should fail only on lineage
conflicts, and decide separately whether to accept 3. The scope changes only the exit code; the findings
document is the same. A release with no declared `base_model` has no pair to check: it exits 0 under
`--ci-scope v3`, and its status line says "no declared lineage; nothing checked". `--ci-scope` without
`--ci`, `v3` without `--profile lineage-v2`, and `v3` on a dataset snapshot are usage errors (exit 2,
nothing written). The default profile keeps 0 / 1.

**Limits.**

- Findings are statements about declared licenses under a versioned table — ReleaseSeal's own
  declaration-level rules — not legal conclusions.
- In 2.0.0 the license texts behind the table are not pinned in the pack (`source.retrieved` and
  `source.text_sha256` are null).
- Without `--lineage-detail`, V3 sees only each ancestor's normalised license string, so an ancestor that
  declares a list of licenses or `license: other` with a `license_name` cannot be read fully.
- `snapshot --local` does not walk ancestors: each declared base is `not_checked` (`lineage_not_resolved`), so
  a release that declares a base never exits 0 with `--ci`. Use `snapshot --hf` (live) to walk the lineage.
- The real-data measurement in §6.1 used the default table (`license-terms-v1`), not this profile. For the
  status of the lineage-v2 evaluation (GATE L1) see §11: its overall result is INCONCLUSIVE, and inter-rater
  agreement was not measured.

### 3.2 Opt-in profile: `lineage-v2e` (merge composition and attribution)

The default and `lineage-v2` profiles are unchanged. `--profile lineage-v2e` runs everything in `lineage-v2`
and adds two groups of V3 checks, driven by a new versioned pack, `attribution-terms-v1` 1.1.0: merge
composition (releases that declare more than one `base_model`, or that ship a `mergekit_config.yml`) and
attribution (conditions that an ancestor's license attaches to redistribution).

```bash
export PYTHONPATH=src

# --release-detail also records the model sources in a root mergekit_config.yml and the root LICENSE-type texts
python3 -m releaseseal snapshot --hf org/model --lineage-detail --release-detail -o snap.json   # live: HF API metadata and small files only

python3 -m releaseseal verify snap.json --profile lineage-v2e -o findings.json
python3 -m releaseseal pack   snap.json --profile lineage-v2e -o pack.json --report report.md

# CI: the same exit codes as lineage-v2 (0 / 1 / 3); --ci-scope v3 also works with this profile
python3 -m releaseseal verify snap.json --profile lineage-v2e --ci --ci-scope v3 -o findings.json
```

**What it adds.**

- Merge composition:
  - `no_consistent_declaration` (high), when the card declares two or more `base_model`s: every entry of
    `license-terms-v2` conflicts with at least one ancestor's declaration under the v2 pair rule, so no declaration
    in the table fits all ancestors;
  - `merge_sources_mismatch` (medium), when the card declares two or more `base_model`s, or declares one and the
    repository ships a root `mergekit_config.yml`: the model sources in that file are not the same set as the
    declared `base_model`s (revision suffixes and LoRA parts are set aside, a difference in letter case alone is not
    a mismatch, and a local path makes the comparison undeterminable). Which of the two is the intended description
    is not decided.
- Attribution (per ancestor license, from `attribution-terms-v1`):
  - `notice_missing` (medium): an Apache-2.0 ancestor ships a NOTICE file, or a Llama (2, 3, 3.1, 3.2, 3.3, 4),
    Gemma or Qwen-family ancestor's terms ask for a "Notice" text file, and the release has no NOTICE-type file
    (file names only; the wording is not compared);
  - `terms_copy_missing` (medium): a Llama, Gemma or Qwen-family ancestor's terms ask for a copy of the
    agreement, and none of the release's root LICENSE-type files contains that agreement's title;
  - signals that are never counted in the status line or the exit code (info, heuristic):
    `name_prefix_missing` (the Llama 3-and-later naming rule), `attribution_display_signal` ("Built with …"),
    `use_policy_signal` (use restrictions carried forward).
- `propagation_missing` and every other `lineage-v2` finding are unchanged; the new findings and the
  `v3_status.merge` / `v3_status.attribution` blocks are added on top. The Markdown report adds "Merge (E4)"
  and "Attribution (E2)" lines.

**Undeterminable is never reported as clean.** An item that cannot be decided raises `license_undeterminable`
(info) with a reason such as `release_license_text_absent` or `merge_source_local_path`, and the status line does
not say "no conflict" or "nothing missing" while any item is undeterminable or not checked. With `--ci`, the new
non-heuristic findings give exit 1, and undeterminable or unchecked merge and attribution items give 3, as for
ancestor pairs in §3.1.

**Limits.**

- Findings are statements about declared licenses, file names and short texts under versioned packs — not legal
  conclusions, and not a statement that a release complies with any license.
- Each condition in `attribution-terms-v1` cites the license text it was taken from (URL, SHA-256, clause).
  Three OpenRAIL entries (`bigscience-openrail-m`, `bigcode-openrail-m`, `openrail`) have no pinned text and come
  out undeterminable.
- The declaration-compatibility check needs two or more declared `base_model`s. The merge-source comparison
  runs for a single declared base only when a `mergekit_config.yml` was captured; a release that declares no
  `base_model` is not compared.
- Without `--release-detail`, the merge-source comparison is not checked and the agreement-copy check is
  undeterminable. A LICENSE-type file that cannot be fetched (for example in a gated repository) is recorded
  without text. `snapshot --local --release-detail` reads the files from the directory but, as in §3.1, does not
  walk ancestors.
- The naming-rule signal compares the repository name after `/` with the license's prefix ("Llama 3" or
  "Llama"), treating spaces, `-` and `_` alike and accepting "Llama3" for "Llama 3".
- `lineage-v2e` has not been evaluated against labels, and no gate covers it. GATE L1 (§11) evaluated
  `lineage-v2` only; its overall result is INCONCLUSIVE, and inter-rater agreement was not measured.

## 4. Bench results

- **dev split** (120 synthetic cases): per-class recall **1.000** (V1–V7), clean
  false-positive rate **0.000**.
- **dev_ext** (multi-level lineage): V3 recall **1.000**, lineage-walk accuracy
  **1.000**.
- **Sealed holdouts** (three independently-authored sets, each scored once with
  the frozen verifier): recall rose across the rounds as the verifier was aligned,
  reaching **per-class recall V1–V7 = 1.000 on the final set (v3)**. Earlier sets
  (scored against earlier verifier states): v1 — V5 0.750, V6 0.500, V7 0.875
  (V1–V4 1.000); v2 — V6 0.750 (V1–V5, V7 1.000). The cross-artifact checks and the
  recursive-lineage machinery generalise cleanly to independent data. (Holdout
  cases are never published; only aggregates.)

## 5. Gate history (honest)

| gate | set | result | why |
|---|---|---|---|
| GATE 1 | dev synthetic (120) | **PASS** | recall ≥0.90 all V1–V7, clean FP ≤5% |
| GATE 2 | holdout v1 (sealed) | **FAIL** | V4 fixed-phrase matching too brittle → 100% clean FP |
| re-gate | holdout v2 (sealed) | **FAIL** | V4 item-set mismatch + phrasing misses → 100% clean FP |
| final re-gate | holdout v3 (sealed) | **FAIL** | V4 phrasing only (item-set fixed): clean FP **82%**; **recall V1–V7 all 1.000** |

Under a pre-recorded stop rule, after three GATE 2 FAILs there is **no further fix
round and no fourth holdout** — the result is **published as-is**. Every FAIL was
on V4 clean false positives; recall was strong throughout and perfect on the final
set. See `reports/phase2.md`, `phase2-fix.md`, `phase2-align.md`.

## 6. Known limitation — V4 is a screening signal

V4 (documentation presence) is a **pattern-based screening signal**, not a decided
gap. On the large real-card audit it catches genuine missing items at high recall
(§2), but on **fully-documented** cards written in independent natural wording it
still **over-fires**: on the final sealed holdout, clean false-positive rate was
**82%**, decomposed as `xi.energy` 13, `xii.downstream_integration` 8,
`xi.testing_process` 7, `xi.training_process` 7, `xi.compute` 5 (of 28 clean
cards). A finite pattern set cannot anticipate the open space of natural phrasing
(e.g. energy stated as "… MWh of electricity … tCO2e").

**Read a V4 finding as "a place to check", not "a confirmed omission."** By
contrast, **V1–V3 and V5–V7 are artifact checks** (hashes, config facts, license
lineage, loadability) with a different, far lower false-positive character — their
findings point at concrete, verifiable inconsistencies.

### 6.1 V3 on real derivative models — first measurement (2026-12-13)

The V3 figures in §4 come from synthetic cases, and the "independent data" in §4 is the sealed synthetic
holdout. We have since run the published V3 (with `license-terms-v1` 1.0.0, unchanged) on a first sample
of real Hub models that declare a `base_model`: 165 releases at pinned revisions, metadata only, in three
strata of 55 — by downloads, uniformly at random from a public index of such models, and a substitute
stratum of Unsloth-tagged models (the stratum originally planned could not be reproduced). The labels were
fixed before the verifier ran, under a pre-registered protocol, by a **single AI labeller** (no human
rater; inter-rater agreement was not measured). They apply our own declaration-level rules, not legal
readings of the licenses.

- **Undeterminable is common.** V3 returned `license_unknown` (compatibility undeterminable) on 72 of 165
  releases (44%; 95% CI 36–51%). Main causes: the release declares no license or declares
  `license: other`, and Hub license IDs that `license-terms-v1` does not key (`llama3` vs
  `llama-3-community`; no entries for Llama 3.1 / 3.2).
- **No Llama-derived pair was assessed.** All 50 release–ancestor pairs with a Llama-family ancestor came
  out undeterminable: V3 raised no compatibility finding on any of them, including 36 pairs that our
  labelling rules flag (a permissive license declared over a Llama-licensed ancestor). Over
  Gemma-licensed ancestors, by contrast, V3 flagged all 16 pairs with a permissive declaration.
- **About 3 in 10 high findings came from the table being too strict.** V3 raised `license_incompatible`
  (high) on 10 releases. In 3 of them (30%; 95% CI 11–60%) the declaration is MIT over an Apache-2.0
  ancestor, which our labelling rules treat as consistent and `license-terms-v1` models too strictly.
  Of the other 7, 6 declare a permissive license over Gemma-licensed ancestors and 1 declares a
  commercial-permitting license over a non-commercial ancestor.
- **No false "clean".** Of the 84 releases on which V3 raised no compatibility finding, none was
  labelled as having an issue (0 of 84; 95% CI 0–4.4%). Undeterminable ancestors were never treated as
  compatible.

So, for V3, the "far lower false-positive character" stated in §6 is established on synthetic data only.
On real releases, expect `license_unknown` often, expect Llama-licensed lineages not to be assessed, and
treat a `license_incompatible` between two permissive licenses as a likely table artefact. These are
findings about declared licenses, not legal conclusions. The sample is small (10 high findings) and
deliberately stratified — one stratum is skewed towards Unsloth-tagged models — so the percentages
describe this sample only and are **not estimates for the Hub as a whole**. The figures in §4 and the
gate history in §5 are unchanged.

## 7. Rule packs & the EU AI Act

Regulatory content is versioned data:

- `hub-metadata-v1` — Hub card-field conventions.
- `gpai-eu-v1` → `v2` → `v3` — EU AI Act **Annex XI / Annex XII** + GPAI Code of
  Practice items, each citing its article/annex; v3 uses content-word matching.
  The 16-item set is single-sourced (`docs/authoring-item-set.md`).
- `license-terms-v1` — a license-compatibility data model (not legal advice).
- `fingerprints-v1` — V8 signal data.

Why now: EU AI Act Chapter V (GPAI) duties apply since 2025-08-02; **enforcement
began 2026-08-02** (fines up to 3% of turnover or €15M); models placed on the
market before 2025-08-02 must comply by **2027-08-02**. Findings always cite the
rule-pack version, so legal drift degrades gracefully.

## 8. License / contact

**All Rights Reserved**, transfer / license-available — see `LICENSE`. The only
contact route is the portfolio: <https://nagayu-portfolio.nagayu.workers.dev/en>.
Sealed holdout content is never published; this repository ships the code, the
synthetic dev/dev_ext bench, the rule packs, the real-model audit reports, and the
full gate history.

## 9. Dataset releases (Module D)

The same claims-vs-artifacts engine, widened to **dataset releases** (a Hugging
Face dataset repo at a pinned revision, or a local dataset directory). W1–W7 are
deterministic checks; W8 is a signal. **Every W-check binds only to structured
declarations** (card YAML fields, Croissant metadata, LICENSE files, structured
tags) — never to prose, which is where the model side's V4 over-fired. Where a
claim exists only in prose, the module measures the underlying fact and reports it
as an audit fact, never as a claim violation.

- **W1 license consistency** — declared license vs Croissant vs LICENSE file vs the
  versioned license-terms table; an out-of-table license is reported
  *undeterminable*, never guessed.
- **W2 source-license rollup** · **W3 inventory truth** (files/splits/row counts) ·
  **W4 PII** (high-precision detectors; values masked; falsification/measurement
  only, never certifies absence) · **W5 benchmark contamination** (pinned n-gram
  overlap vs versioned suites) · **W6 dedup** (MinHash at pinned parameters) ·
  **W7 composition drift** (pinned language-ID over the sample vs declared shares).
- **W8 dataset-card completeness** — a heuristic signal only, excluded from gates
  and headlines (the V4 lesson).

Content checks run on a **pinned deterministic sample** (`dsample/1`), and every
content finding cites its coverage — the pack never implies full-corpus
certification.

### Gate results (dataset side)

| gate | set | result | bars |
|---|---|---|---|
| GATE E1 | dev synthetic (120, seed 20261111) | **PASS** | recall ≥0.90 all W1–W7, clean FP ≤5% |
| GATE E2 | sealed holdout (120, seed 20261112) | **PASS** | recall ≥0.85 all W1–W7, clean FP ≤5% |

GATE E2 measured per-class recall **1.000** for all of W1–W7 and clean FP **0.000**,
beating every preregistered prediction (0.85–0.97). **Read with its caveat:** the
holdout is *synthetic and co-designed* with the same W-check vocabulary that scores
it — a perfect synthetic recall is **not** a real-world recall estimate. The honest
real-data statement is the Part B-D audit below. (Holdout cases are never published;
only aggregates. See `reports/phase-e1.md`, `phase-e2.md`.)

### Headline — Part B-D real dataset audit (36 datasets)

A live, pinned-revision audit of **36** popular public HF datasets (metadata +
`dsample/1`-capped sample; **36/36 ran, 0 errors, $0**; no weight downloads). Full
results, per-dataset and with no cherry-picking, are in `hf-audit/partbd-results.md`
and `hf-dataset/partbd-summary.json`.

The real-data result is a **measurement** result, not a falsification result:
real dataset cards carry almost none of the machine-readable declarations the
W-checks grade, so there is almost nothing to violate.

- **W8 completeness gaps: 100%** — every one of the 36 cards is missing ≥1
  declaration field (the headline figure; W8 is signal-only).
- **Claim violations ≈ 0.** `license_inconsistent` 0/36; `license_unknown`
  (undeterminable) 10/36; the only `declared_language_absent` findings (321) are all
  from one dataset (`wikimedia/wikipedia`) and trace to **single-config sampling** —
  a coverage limitation of the audit, **not** a falsification, and not counted as a
  violation.
- **W4 PII detectors** — format hits only, all values masked (email 29, card_luhn 9,
  ipv4 2) across 7 web-crawl corpora; the 9 `card_luhn` hits are
  Luhn-valid-by-chance strings, **not** confirmed card numbers.
- **Coverage:** 19/36 datasets yielded a content sample; 17/36 are binary / not
  row-served. **13/36** had ≥1 counted finding.
- **Preregistered predictions: 2 HIT / 4 MISS** (disclosed) — optimistic in the same
  direction the model-side GATE 2 history warned about.

### How to run (dataset side)

```bash
export PYTHONPATH=src
# build a dataset snapshot (local dir, or a recorded HF dataset bundle — no network)
python3 -m releaseseal dsnapshot --local ./some-dataset -o dsnap.json
python3 -m releaseseal dsnapshot --hf-dataset org/name \
  --hf-dataset-fixture fixtures/hf/dataset-tiny-clean.json -o dsnap.json
python3 -m releaseseal verify dsnap.json -o findings.json      # dispatches on schema
python3 -m releaseseal pack   dsnap.json -o pack.json --report report.md

# synthetic dataset bench (Part A-D)
python3 -m releaseseal bench-d generate --seed 20261111 -o out/bench_d
python3 -m releaseseal bench-d score --manifest out/bench_d/manifest.json
```

## 10. AIBOM import/export (Module B)

CycloneDX ML-BOM and SPDX 3.0 AI documents are first-class inputs and outputs, so a
BOM arriving inside an enterprise release bundle can be graded by the same engine.

- **Import:** CycloneDX **1.5 / 1.6 / 1.7** and **SPDX 3.0 AI** (JSON-LD) →
  components, licenses, hashes, dependency edges (hashes normalized across formats).
- **Four decidable checks** (`check="B1"`), each tested positive and negative:
  `bom_hash_mismatch` (high), `bom_license_mismatch` (medium), `bom_dangling_ref`
  (medium, pure document), `bom_undeclared_artifact` (medium).
- **`unverifiable` is a first-class, counted outcome** — a BOM whose described
  artifacts are not in hand is *measured as unverifiable* (with a reason), never
  silently passed and never a finding. No semantic judgement is ever made.
- **Export:** emit a CycloneDX 1.6 ML-BOM from any evidence pack (model or dataset);
  export → import round-trips the component set; output is byte-deterministic.
- **Mini-bench:** 24 planted-defect cases, exact-match **24/24** — a regression
  check, **not** a gate (no holdout; the decidable class set is small and fully
  decidable).

```bash
export PYTHONPATH=src
python3 -m releaseseal bom import fixtures/bom/cyclonedx-1.6-model.json \
  --artifacts fixtures/bom/artifacts-model-clean.snap.json -o bom-result.json
python3 -m releaseseal bom export pack.json --snapshot snap.json -o mlbom.json
```

Full test suite (model + dataset + BOM): **183 passed**, offline. See
`reports/phase-e2-bom.md`.

## 11. Changelog

**Opt-in `lineage-v2e` profile (2026-12-19)**

- New `--profile lineage-v2e` = `lineage-v2` + `attribution-terms-v1` 1.1.0: merge-composition checks
  (`no_consistent_declaration`, `merge_sources_mismatch`) and attribution checks (`notice_missing`,
  `terms_copy_missing`, plus three heuristic signals that are never counted). See §3.2.
- New `snapshot --release-detail` records the model sources in a root `mergekit_config.yml` and the root
  LICENSE-type texts. Without the flag, snapshots are byte-identical to before.
- The default and `lineage-v2` profiles are unchanged: their findings, evidence packs, reports and exit codes
  are byte-identical on every stored input we compared, and this repository's pinned default-profile test
  passes unchanged.
- `lineage-v2e` has not been evaluated against labels, and no gate covers it. The status of GATE L1, which
  covers `lineage-v2` only, is unchanged: INCONCLUSIVE, with inter-rater agreement not measured.

**Fixes and CI behaviour (2026-12-13)**

- **`local` adapter: Hub-style lists in card front matter.** The built-in YAML subset now reads a list written
  without extra indentation under its key (`base_model:\n- org/Base`), the form the Hugging Face Hub writes.
  Before this fix such a list was read as empty and every key after it was dropped, so `snapshot --local` on a
  card copied from the Hub could lose its `license` and `base_model` declarations. On the cards captured for our
  real-data samples, the five declaration fields now match the Hub API's parsed `cardData` on every card. The `hf`
  adapter was never affected (it uses the API's parsed metadata), and no published gate result was computed
  through this parser, so no published number changes. If you built snapshots with `--local`, rebuild them.
- **`verify --ci` under `--profile lineage-v2`: exit code 3.** Exit 1 still means a finding (a declaration
  conflict, a missing propagation, or any other non-heuristic V1–V7 finding). The new exit 3 means there is no
  such finding, but at least one ancestor pair could not be determined or was not checked; it is never reported
  as clean. Exit 0 means neither. The default profile is unchanged (0 / 1).
- **`--ci-scope v3`** (with `--ci --profile lineage-v2`) decides the exit code from the license-lineage check
  alone: 1 = a declaration conflict or missing propagation, 3 = only undeterminable or unchecked ancestor pairs,
  0 = neither. Other checks' findings still appear in the output; they just do not set the exit code. Use it if
  your pipeline should fail only on lineage conflicts and decide separately whether to accept 3.

**Status of the lineage-v2 evaluation (GATE L1).** GATE L1 was scored once and its overall result is
**INCONCLUSIVE**: every Part L and synthetic-holdout criterion met its threshold, but the labels come from a single
AI rater and **inter-rater agreement was not measured** (the planned human second rating was cancelled), so the
No-Go condition on agreement is unmeasured and is not counted as passed. Findings are statements about
declarations under the v2 license table, not legal conclusions.
