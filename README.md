# Compliance Report Generator

Selects candidate regulatory frameworks from its configured mapping and produces a draft compliance overview for audit planning. An auditor reviews their applicability and confirms the scope.

## Prerequisites

- Python 3.12 or newer. CI runs the tests on Python 3.12 only (`.github/workflows/tests.yml`).
- An API key for the provider you use, from environment variables only: `ANTHROPIC_API_KEY` (default provider), `OPENAI_API_KEY`, or `SAAF_API_KEY` for the provider endpoint (see *Choosing a model or endpoint*). `--dry-run` needs no key, and neither does the `openai` provider with a custom endpoint (e.g. a local model). `.env` is git-ignored.

## How to run

```bash
pip install --require-hashes -r requirements.txt

# Interactive mode
python cli.py

# Non-interactive mode
python cli.py \
  --company "Example Bank N.V." \
  --industry "Financial Services" \
  --country Netherlands \
  --listed-status Public \
  --audit-topic Cybersecurity

# Dry-run (no API call — preview framework selection only)
python cli.py --company "..." --industry "Financial Services" \
  --country Netherlands --listed-status Public \
  --audit-topic Cybersecurity --dry-run

# JSON output
python cli.py ... --output json

# SAAF finding-schema export (critical gaps and framework key gaps as findings;
# Critical is mapped to High, see saaf/output/findings.py)
python cli.py ... --output findings
```

The findings-format export contains candidate planning gaps. Review their
applicability and substantiate each gap with independent evidence before using
it as a completed audit finding or in an executive conclusion.

For handoff of the full findings list, export it together with its planning
provenance. This preserves the existing finding-schema JSON list.

```bash
python cli.py ... --output findings --output-file findings.json --findings-provenance
```

Use a new filename in an existing directory. Share `findings.json` with
`findings.json.provenance.json`. The companion binds the exact list bytes by
SHA-256 and carries the standard report disclaimer, `pending_human_review` and
`not_assessed`. A receiver should verify the digest and treat a missing or
mismatched companion as incomplete planning evidence. The two paths are
published in order. If a process stops during publication, confirm both files
before sharing and use a new filename to retry an incomplete export. For an
individual finding and report pointers, use the verifier ZIP below.

This planning export was prepared with AI assistance for the SAAF symposium
on 8 December 2026.

### Prepare a saved report for the finding verifier

This handoff was prepared with AI assistance for the SAAF symposium on
8 December 2026. It converts a saved `--output json` report locally.

```bash
python -m saaf.output.finding_handoff report.json --output finding-handoff.zip
```

Use a new output path. The exporter checks the saved report structure and
framework coverage against this checkout's mapping. Use the matching generator
revision for an older report if its framework mapping has changed.

The private ZIP contains one `findings/F-xx.json` file per exported finding and
`provenance.json`. Open ZIP members by name and keep the manifest with the
findings. It records the report ID, report SHA-256, pointers to each gap
occurrence, original disclaimer and pending human review. A pointer is a path
in the saved report. One deduplicated finding can have several pointers.
Independent evidence references remain unspecified.

Each manifest entry includes `finding_sha256` for the exact bytes of its
finding JSON. Obtain the manifest or its own SHA-256 from the exporter through
your approved evidence channel. Use the resulting trusted manifest to check
the finding bytes before sending them to the verifier. If an older package
lacks this field, repeat the export from the original saved report with the
matching generator revision when you need the per-finding check.

Run the verifier separately on each extracted finding, following its data
handling and provider guidance. Preparation keeps verification marked as
`not_assessed`, including when the report yields zero findings.

The ZIP is for the finding verifier. [Executive Summary Writer][executive-summary]
uses a separate structured input from Finding-analysis. For board reporting,
use completed, reviewed audit findings.

[executive-summary]: https://github.com/SAAF-Project/Executive-Summary-Writer

### Choosing a model or endpoint

The agent is not tied to one model. Two providers are built in:

| Provider | Use for | Key |
|---|---|---|
| `anthropic` (default) | Anthropic Messages API (default model `claude-opus-4-6`, adaptive thinking) | `ANTHROPIC_API_KEY` |
| `openai` | Any OpenAI-compatible `/chat/completions` API: OpenAI, Azure-style gateways, vLLM, Ollama, LiteLLM, LM Studio | `OPENAI_API_KEY` (with `--base-url`, can be omitted using `--allow-no-api-key`) |

```bash
# Default: Anthropic, key from ANTHROPIC_API_KEY
python cli.py ...

# Local model via Ollama (keyless, so opt in explicitly)
python cli.py ... --provider openai --model llama3.1 --base-url http://localhost:11434/v1 --allow-no-api-key

# Hosted OpenAI-compatible gateway
export OPENAI_API_KEY=...
python cli.py ... --provider openai --model my-model --base-url https://llm.example.com/v1

# Anthropic through a proxy / gateway
python cli.py ... --base-url https://gateway.example.com/anthropic
```

Each setting can also come from the environment, with precedence **flag > environment > default**: `SAAF_PROVIDER`, `SAAF_MODEL`, `SAAF_BASE_URL`, `SAAF_API_KEY` (overrides the provider-specific key variable) and `SAAF_ALLOW_NO_API_KEY`. `--base-url` takes either a base URL (`.../v1`) or the full `.../chat/completions` URL; `--base-url ""` uses the provider's own endpoint and ignores `SAAF_BASE_URL`. An empty or whitespace-only provider, model or key counts as not set, so the next source is used.

Keys and custom endpoints:
- A custom endpoint needs a key unless you opt in. `--allow-no-api-key` or `SAAF_ALLOW_NO_API_KEY=1` (also accepts `true`, `yes`, `on`) permits a missing key, for the `openai` provider with a base URL only. Anywhere else it has no effect and the key is still required.
- For an authenticated custom endpoint, set `SAAF_BASE_URL` to that URL and `SAAF_ENDPOINT_API_KEY` to its dedicated key. A different `--base-url` selection requires its own configuration. Provider keys such as `SAAF_API_KEY` and `OPENAI_API_KEY` are reserved for the provider endpoint. Custom Anthropic URLs use `SAAF_BASE_URL` or `--base-url`. A legacy `ANTHROPIC_BASE_URL` on its own produces a configuration error. Use `--base-url ""` to choose Anthropic’s official endpoint explicitly. For a custom Anthropic endpoint, unset `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_CUSTOM_HEADERS` so SDK environment settings cannot add credentials to the request.

Notes:
- The company name and engagement details are sent to whatever endpoint you configure (see `--anonymise`). Plain `http://` to a non-local host logs a warning, since the key and data would travel unencrypted. Redirects are never followed, so the key cannot be forwarded to another host.
- Output quality, JSON compliance and clause accuracy vary by model. Every response is validated against the same schema and grounding checks regardless of provider; only `claude-opus-4-6` has been used so far.
- The openai provider sends `max_tokens` and no provider-specific options (no streaming, no thinking mode).

### Audit trail (opt-in)

`--audit-trail-dir DIR` writes `DIR/<report_id>.json` per successful run (inputs, framework keys, provider, model, endpoint host and sanitised URL, call settings, knowledge-base version, attempts, token usage, stop reason, SHA-256 of the prompts, timestamps, raw model response). The endpoint is stored without credentials, query string or fragment. Off by default. The company name is redacted unless `--audit-trail-include-company` is given; the raw response is stored verbatim and may still mention it.

## What it does

1. **Deterministic mapping** — resolves the entity's jurisdiction, industry, and listed status against a knowledge base of 30+ frameworks (DORA, NIS2, GDPR, ISO 27001, SOX, HIPAA, BIO2, and more) with no API call needed (`saaf/core/mapper.py`, `saaf/knowledge/`).
2. **Dynamic prompt construction** — builds a system prompt containing only the selected frameworks, reducing hallucination (`saaf/prompts/system_prompt.py`).
3. **LLM call** — sends the engagement details to the configured model (default Claude `claude-opus-4-6` with adaptive thinking; any OpenAI-compatible endpoint is supported) and retries on transient errors (`saaf/core/agent.py`, `saaf/core/llm/`, one module per provider).
4. **Validation and rendering** — validates the JSON response against Pydantic models and renders a rich terminal report with control objectives, gap analysis, and priority actions (`saaf/core/models.py`, `saaf/output/formatter.py`).

### Dutch government (BIO2)

For country `Netherlands` (also `NL`, `The Netherlands`, `Nederland`) with industry `Government`, the mapping adds the **Baseline Informatiebeveiliging Overheid 2 (BIO2)** on security-related topics (Cybersecurity, IT General Controls, Vendor Management, Business Continuity), alongside the EU frameworks that already apply. The entry cites BIO2 v1.3 (Staatscourant 2026, 7416) and its ISO 27001/27002 structure only; it does not enumerate BIO2's government-specific measures, so clause-level references to them are not grounded. See `AUDIT-CRITERIA.md` for the open questions (notably the status for municipalities).

### EU AI Act and its harmonised standards

With audit topic `AI Governance`, the mapping adds the **EU AI Act (Regulation (EU) 2024/1689)** for any jurisdiction, because the Act reaches providers and deployers outside the EU whose AI output is used in the EU. Each high-risk requirement (Arts. 9–15 and 17) is listed with the CEN-CENELEC JTC 21 standards that support it, their stage and whether they are cited in the Official Journal. Only a cited standard (as of 2026-11-17 only EN 18286, quality management system) gives a presumption of conformity; the others are drafts. The mapping follows the [AI Act standards map](https://ai-act-standards.com/) and lives in `AI_ACT_STANDARDS` / `AI_ACT_STANDARDS_MAPPING` in `saaf/knowledge/frameworks.py`, with its review date in `AI_ACT_STANDARDS_REVIEWED`. Standards move through stages quickly, so re-check it before relying on a stage. The mapping does not decide whether a system is high-risk (Art. 6); that needs a separate assessment.

### ISO/IEC AI standards (SC 42)

With audit topic `AI Governance`, the mapping also adds the catalogue of **ISO/IEC JTC 1/SC 42 (Artificial intelligence)** for any jurisdiction and industry. That includes ISO/IEC 42001 (AI management system), 23894 (AI risk management), 42005 (AI system impact assessment) and the 5259 data quality series. Every published standard and every project under development is passed to the prompt with its ISO stage, so the agent can tell a published standard from a draft. As retrieved on 2026-11-17 there were 102 items: 44 published and 58 under development. The catalogue lives in `saaf/knowledge/standards_data/ISO_IEC_SC42.json` and holds only references, titles and stages, not the content of the standards. Regenerate it from ISO Open Data with `python -I tools/standards_sources/iso_sc42.py` and review the diff in a pull request. The standards themselves are paywalled, so clause references to them are not checked.

## Input / output

- **Input**: company name, industry (e.g. `Financial Services`, `Healthcare`), country/jurisdiction, listed status (`Public` / `Private` / `Government`), audit topic (e.g. `Cybersecurity`, `Data Privacy`, `Financial Reporting`, `AI Governance`)
- **Output**: rich terminal report or JSON listing applicable regulatory frameworks, control objectives, key gaps, and priority remediation actions

## Data flow

The application assigns the report ID and timestamp, binds the submitted audit input, and computes warnings and reference checks. The model supplies assessment content. This AI-assisted update for the SAAF symposium on 8 December 2026 follows up on Rohan Sobha's [input-boundary work in #63](https://github.com/SAAF-Project/Compliance-Report-Generator/pull/63).

Only the five engagement fields (company name, industry, country, listed status, audit topic) are sent to the configured model endpoint (Anthropic's API by default), together with a system prompt built from the mapped frameworks. The company name and country are sent as a single JSON block that the system prompt marks as untrusted data, which lowers the chance of prompt injection but does not rule it out. `--dry-run` sends nothing.

- `company_name` is sent **verbatim**. A real (non-dry-run) call prints a warning on stderr; it does not prompt or block. Suppress it with `--yes` (alias `--no-warn`) in non-interactive use.
- `--anonymise` (or `--alias NAME`, which implies it) sends a placeholder (default `Entity A`) instead. The real name stays on your machine, and logs show only the alias. The `audit_input` in the report shown or saved locally has the real name restored, so treat that output as sensitive. Industry, country, listed status and audit topic are still sent.
- Prefer synthetic or anonymised names for testing.

## Supported jurisdictions

The knowledge base targets **US, EU (incl. EEA member countries), UK, Australia and Singapore**. Canada, India and Japan have minimal partial coverage. Any other country resolves to a generic global framework set, so output may be thin. In that case the CLI prints a warning to stderr (also with `--dry-run`), a warning is logged, and the report carries a visible warning (`warnings` field in JSON).

## Clause references

`requirement_source` and `applicable_sections` are written by the model. Where a framework has an official clause list (`saaf/knowledge/clause_data/<KEY>.json`), the agent checks that each cited article, paragraph, section or control **exists**, and records one entry per reference in `reference_checks` (JSON output; summarised in the terminal report). `reference_checks` is computed by the agent and is never requested from the model.

Every entry has `status: "unverified"` and a `confidence` score. Existence is not meaning: even a clause that exists can be cited for the wrong reason, so no reference is ever marked verified and no score reaches 1.0. The score is a fixed heuristic per outcome, not a probability (`CONFIDENCE` in `saaf/core/reference_check.py`):

| `check` | meaning | confidence |
|---|---|---|
| `identifier_found` | cited clause exists in the official list | 0.70 |
| `parent_identifier_found` | cited more finely than the list (e.g. point (b)); the parent exists | 0.60 |
| `framework_not_covered` | mapped framework without a clause list; not checked | 0.30 |
| `no_locator` | framework named but no checkable clause cited | 0.25 |
| `identifier_not_found` | framework covered, clause not in its official list | 0.10 |
| `unmapped_framework` | names no framework in the mapped set | 0.05 |

A mismatch only warns and labels; the report is not rejected. Sub-paragraphs are accepted when the parent exists, but rejected at a level where the list enumerates the siblings (the list holds `art:32(1)`..`(4)`, so `Art. 32(7)` is not found, while `Art. 32(1)(b)` is accepted).

Granularity is the most specific level an auditor can test against without losing the purpose of the legislation, set per framework (`GRANULARITY` in `saaf/knowledge/clauses.py`; the reasoning is in each data file's `granularity_rationale`):

| Framework | Instruments | Validated down to |
|---|---|---|
| GDPR, DORA, NIS2 | Regulation/Directive text | article + numbered paragraph, recitals (NIS2 also Annexes I-II) |
| UK_GDPR | UK GDPR, Data Protection Act 2018 | article/paragraph, recitals; section/subsection, schedule/paragraph |
| MiFID_II | Directive 2014/65/EU (consolidated), MiFIR (consolidated) | article + numbered paragraph, recitals, Directive annexes |
| HIPAA | 45 CFR Parts 160, 164 | standard / implementation specification (CFR paragraph) |
| GLBA | 15 U.S.C. 6801-6809, 6821-6827; 16 CFR 314; 12 CFR 1016 | statute subsection; CFR paragraph. "Section 501(b)" is read as 15 U.S.C. 6801(b) |
| NIST_CSF | CSF 2.0 | subcategory (CSF 1.1 ids such as PR.AC-1 are not valid) |
| NIST_800_53 | SP 800-53 Rev 5 | control and enhancement; withdrawn controls excluded |
| CCPA_CPRA | Cal. Civ. Code 1798.100-1798.199.100 | section (CPPA regulations out of scope) |

Not covered yet (references are labelled `framework_not_covered`, not checked): ISO 27001, COBIT, ISO 22301, ISO 31000, PDPA (SG), SOX, COSO, HITRUST CSF, PCI DSS, SOC 2, CSA CCM, NERC CIP, CMMC, APRA CPS 234, AU Privacy Act, FATF AML, CSRD/ESRS, GRI, TCFD, the ISO/IEC SC 42 AI standards. Several are paywalled (ISO, PCI DSS, HITRUST, COBIT).

Updating the lists: an agent may refresh the data from the official sources, but only through a pull request that cites them. Run the scripts in `tools/clause_sources/` (stdlib only; see `common.py` for the data format), then `python3 -I tools/clause_sources/provenance_table.py` and put its table (`source`, `last_reviewed`) in the PR for a maintainer to check. `last_reviewed` in the data files is the retrieval date, not a maintainer's sign-off.

## Limitations & human-review gate

The report is **decision support for audit planning**, not an audit conclusion. An auditor must review it before using it in an engagement. Every terminal and JSON report carries a disclaimer that the model cannot omit or rewrite (`DISCLAIMER` in `saaf/core/models.py`). The `--output findings` export does not include it.

- It maps frameworks to a profile. It does not assess the entity's actual compliance.
- Clause references are written by the model and only checked for existence, never for meaning (see *Clause references*).
- The knowledge base is hand-maintained; coverage outside the listed jurisdictions is thin (see *Supported jurisdictions*).
- No test or logged run uses a real model. Model calls in the tests are mocked or served by a local server, so output quality is not evaluated for any provider.
- Real entity names are sent to the model endpoint, a third-party API by default. A warning and an opt-in alias exist, but anonymisation is not the default.
- The full list of known gaps is in `AUDIT-CRITERIA.md` section 5.

## Guardrails

The agent (`cli.py`, `config.py`, `saaf/`) runs no shell commands. No command prohibited by SAAF's `regulatory/guardrails/allowed-commands.md` (`rm`, `sudo`, `curl`, `wget`, `ssh`, `scp`, `chmod`, `chown`, `cron`, runtime `pip install`) appears there. Its only outbound call is to the configured model endpoint. The maintenance scripts in `tools/clause_sources/` are not part of this agent at runtime. A maintainer or a coding agent runs them to prepare a clause-list update (see *Clause references*), and the `Clause sources e2e` workflow runs them weekly and on relevant PRs.

**Known limitation:** those scripts do not use an approved API connector, so they do not yet meet the rule in `allowed-commands.md` that scripts make no outbound connections except through one. All their fetching now goes through one module, `tools/clause_sources/egress.py`, which allows HTTPS only, to a fixed list of official hosts. A redirect outside that list is refused. The sole HTTP compatibility exception is a 303 from HTTPS `publications.europa.eu` to the same host's credential-free HTTP URL on its default port (implicit or 80): the destination is normalized to HTTPS before any request. All other HTTP redirects are refused. Refusal messages omit raw URLs, which could contain credentials. Existing callers send only public download headers (`User-Agent`, `Accept`, `Accept-Language`, `Range`, `Accept-Encoding`); this is not a general credential-bearing connector. That module has not been approved as a connector. Tracked in #49.

## Audit criteria

See [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md) for control objectives, acceptance criteria, known gaps and observability.

## Related plan

[Compliance Report Generator — Rohan Sobha](https://github.com/SAAF-Project/SAAF-Project/blob/main/plans/hackathon-2/rohan-sobha-compliance-report-generator.md) (in SAAF-Project; previously linked from a fork: [Iodine98/SAAF-Project](https://github.com/Iodine98/SAAF-Project/blob/main/plans/hackathon-2/rohan-sobha-compliance-report-generator.md))

## Maintainer and licence

- **Maintainer:** Rohan Sobha (see `AUDIT-CRITERIA.md`). Contact through: rohan@vital-dev.com
- **Licence:** MIT, see `LICENSE`. The copyright line (`SAAF-Project contributors`) is the SAAF default; the maintainer confirms it.

## Part of SAAF Project

[saaf-portal.vercel.app](https://saaf-portal.vercel.app)

## Tests

```bash
python -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests
```

CI (`.github/workflows/tests.yml`) runs the same suite on every pull request and push to `main`, with read-only repository permissions. Results appear in the job log and the `test-results` artifact; no write token or PR comment is needed. Model responses are mocked; HTTP tests use only a local loopback server. External clause-source e2e tests remain separate and opt-in locally.

The `Offline adapter contract` workflow replaces an invalid `sentinel.yml` that contained Python source. Run its real parse/render/mapping paths locally with:

```bash
.venv/bin/python -m unittest tests.test_sentinel_adapter -v
```

These tests use synthetic model responses, the real validation/grounding and Rich renderer, and all 2,400 built-in mapping profiles. They ensure the existing regulatory matrix's selected keys survive the framework limit. The eight topic-prioritised matches are retained **plus** any otherwise omitted matrix keys; profiles may now exceed eight frameworks. Prompt size can grow, so live cost/output-quality evaluation is still needed. The matrix's legal applicability and extraterritorial rules are unchanged and not independently validated by these tests.

The full Sentinel kit is absent and **not assessed**. The adapter test does not certify model safety, terminal markup safety (existing PR #54), or semantic report completeness. `sentinel.toml` is retained for future integration; it is not an active scan configuration in this workflow.

## Dependencies

`requirements.txt` and `requirements-dev.txt` are generated lockfiles: every package, including the transitive ones, is pinned with `==` and its SHA-256 hashes. `pip` then refuses any file that does not match, so a tampered or swapped package fails the install. Do not edit them by hand. Edit the direct dependencies in `requirements.in` / `requirements-dev.in` and regenerate (the lockfiles cover Python 3.12 and later on all platforms). Each lockfile opens with a comment for reviewers that explains why a package has several hashes and what the hashes do and do not prove; the script writes it, so it survives regeneration:

```bash
pip install uv   # in a throwaway venv; not needed to run the agent
scripts/compile-requirements.sh
```

Review the diff of the regenerated files in the pull request. Dependabot proposes updates to the `.in` files; regenerate the lockfiles in the same pull request.


## Complete-response follow-up (29 November 2026)

The agent accepts a final provider response only after its normal termination
(`end_turn` for Anthropic; `stop` for the OpenAI-compatible adapter). All final
text blocks participate in the answer; tool requests, refusals, malformed content
and truncated responses fail without another model attempt. Anthropic thinking
and redacted-thinking metadata remain supported. The compatible adapter retains
its documented leading `<think>` envelope without stripping tags inside JSON data.

The report must be one complete JSON object, optionally enclosed by one complete
Markdown fence. Surrounding prose, duplicate fields, non-finite numbers and
non-object roots are rejected; no inner object is salvaged. Every requested mapped
framework must have exactly one assessment after alias resolution. Missing,
duplicate, ambiguous or unmapped assessments fail before returning a report or
writing its optional audit record. Each assessment also requires a nonblank
applicability rationale and at least one control with nonblank identifier,
description, requirement source and testing approach. A legitimate empty
`key_gaps` list remains allowed; the check does not impose a control-count quota.
This checks the requested list and rejects contentless controls, not whether
the underlying legal mapping or assessment content is correct. Mandatory regulation
names remain grounded; this repair does not add new jurisdiction or applicability rules.

Original PR #82's historical evaluation evidence was adopted through #85 before
this follow-up. Those four author-reported runs are historical evidence for their
stated version/provider; no new provider evaluation was performed here. All earlier
test cases remain, with complete synthetic fixtures and corrections to earlier
expectations that accepted prose salvage, duplicate aliases or empty answers.
`tests/test_response_completeness.py` adds independent two-framework contract tests,
actual SDK object checks, fake provider envelopes and preservation of prior audit
evidence on rejected input. Success fixtures contain explicitly synthetic review
controls and source labels; they do not prove real control quality or citation
accuracy. Live source tests remain separate.

Model-supplied IDs/timestamps, valid-run audit-file collisions, legal applicability,
Rich markup (original draft #54), semantic accuracy and production authorization
remain separate issues in #74 and the existing contributor PRs. The opt-in
`e2e-clauses.yml` workflow still uses floating Action tags; pinning those remains
a separate follow-up. The changed PR workflows do not establish that every
repository workflow is pinned.
