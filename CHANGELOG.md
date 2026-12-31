# Changelog

All notable changes to CDR are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Local models**: set `OPENAI_BASE_URL` to run CDR on any OpenAI-compatible server (Ollama, vLLM, LM Studio) with no API key.
- **Case Files**: known-answer clinical questions in `eval/cases/` (settled, uncertain, retrodiction), with a JSON schema, CI validation and `make eval-cases`. Seeded with four cases, including Swanson's fish oil → Raynaud's and magnesium → migraine.
- **Docs**: `docs/vision.md`, `docs/glossary.md`, `docs/providers.md`, `docs/case-files.md`, `docs/history/hardening-log.md`; rewritten README, CONTRIBUTING and ROADMAP; `GOVERNANCE.md`, `CITATION.cff`.
- **Community tooling**: issue forms (including "Evidence problem" for clinicians and "Case File proposal"), label definitions synced from `.github/labels.yml`, welcome workflow, CODEOWNERS, devcontainer, pre-commit config.
- **`--format` flag for evaluation runner**: `eval_runner.py` now accepts `--format json|markdown|all` to control output file generation. Default is `all` (backward-compatible). Closes [#3](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/issues/3). ([#24](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/24))
- **Dependabot configuration**: Automated dependency update monitoring for pip, npm, and GitHub Actions on a weekly Monday schedule. Closes [#5](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/issues/5).
- **Pull Request template**: Standardized PR template (`.github/PULL_REQUEST_TEMPLATE.md`) with checklist for description, tests, docs, and breaking changes.
- **Code of Conduct**: Contributor Covenant v2.1 (`CODE_OF_CONDUCT.md`).
- **Branch protection on `main`**: Require 1 PR review, CDR CI status check, dismiss stale reviews, no force pushes or deletions.

### Changed

- Deep docs moved into `docs/`; internal release checklists and the Spanish audit ADRs retired (condensed into the English hardening log).
- `.env.example` covers all eight providers and no longer claims Hugging Face is required.
- CI: new lint job, mypy explicitly advisory, OpenAPI spec drift check, duplicate integration job removed.
- Dependabot uses the `uv` ecosystem and groups updates.
- **Anthropic SDK 1.15 → 2.22 (API version `2026-10-21`).** The new API version rejects `temperature`, `top_p` and `top_k` on every Claude model, so CDR no longer sends them to Anthropic. Models older than Claude 4.7 (for example `claude-sonnet-4-6` set through `ANTHROPIC_MODEL`) lose `temperature=0` and sample at the API default (temperature 1.0), so their output is less repeatable between runs; Claude 4.7 and later, including the default `claude-sonnet-5-5`, already ignored non-default values. A non-default value now logs one warning per parameter instead of being sent. The SDK also sends the API key as `Authorization: Bearer` instead of `X-Api-Key`: if you point CDR at a proxy or gateway that reads `X-Api-Key`, update it. The SDK is now licensed under Apache 2.0 (MIT before).
- Node 22 for the UI everywhere (CI, `ui/Dockerfile`, devcontainer, docs). Node 20 is end-of-life and newer UI tooling (`@testing-library/jest-dom` 8) needs Node 22 or later.
- Code comments no longer reference internal audit documents that were never published.
- **Figures are built from measured data only.** The per-stage latency chart was drawn from hardcoded numbers (implying ~28 s runs; real runs take 7–27 minutes) and has been replaced by `fig_runs.png`, generated from the real runs' own metadata. `baseline_v0_1` is now labeled unverified. See `docs/evaluation.md`.
- New README hero (a real claim traced to its snippets and source, from `run_06`) and a redrawn, correct pipeline diagram.
- **Comprehensive type annotations in `eval_runner.py`**: Added 7 type aliases (`EvalMode`, `OutputFormat`, `QuestionDict`, `MetricsDict`, `EvalResult`, `EvalSummary`, `ComparisonResult`), explicit variable annotations, and full `typing` imports. Passes `mypy --strict` with 0 errors. Closes [#1](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/issues/1). ([#25](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/25))

### Fixed

- **PubMed search order.** CDR sent no `sort` to PubMed, which then returns the newest records first, so a run read the latest papers that matched the query, not the most relevant ones. Normal runs now ask for Best Match (`sort=relevance`). Literature-cutoff runs don't use Best Match, because it ranks with usage signals from after the cutoff; they fetch the pre-cutoff pool newest first (up to `PUBMED_CUTOFF_POOL_MAX`, default 2,000) and rank it locally by BM25 on title and abstract against the PICO. The executed-search notes record the order used, the pool size and any cap.
- **Study design detection in the evidence gates.** The two study-type gates (`StudyTypeConsistencyGate`, `StudyTypeEnforcementGate`) each had a copy of a substring matcher that made "non-randomized" and "quasi-randomized" trials count as RCTs, read "inf**arct**ion" as "RCT", turned any abstract containing "comment" or "letter" into a letter, treated PubMed's generic "Clinical Trial" tag as an RCT, and classified a systematic review of RCTs as an RCT. Both now use one classifier (`cdr.core.study_design`) that matches on word boundaries, ignores negated randomization, needs the record to describe its own random allocation (not just cite other trials), and checks the title for systematic reviews and meta-analyses first. When the PICO requires RCTs, a non-randomized trial now fails the gate.
- **Every question was treated as a treatment question.** The question parser's prompt hardcoded `"study_types": ["RCT"]`, so the evidence gates failed every cohort, case-control and cross-sectional study, even for questions about harm, prognosis or diagnosis, and for open-ended discovery questions like the retrodiction Case Files. The parser now classifies the question (`therapy`, `harm`, `prognosis`, `diagnosis`, `prevalence`, `exploratory`) and sets the designs from that: RCTs for therapy, RCTs plus cohort and case-control studies for harm, cohorts for prognosis, cross-sectional and cohort studies for diagnosis and prevalence, and no restriction for exploratory questions. Designs the question names itself ("in randomized trials") still win, and an unknown type keeps the old RCT-only behavior. The gates now check a record against the allowed designs instead of "RCT or nothing" (an RCT also counts wherever cohort studies are allowed; other observational designs don't stand in for each other), closing [#73](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/issues/73), and the direct-RCT rules (P0-03, P0-05) apply only when RCTs are the only primary design allowed. Systematic reviews and meta-analyses are still never a claim's primary evidence. Case Files gain a `question_type` field.
- **Docker**: the API container crashed on start (`router` served as a factory) and compose waited forever on a healthcheck at the wrong path. The UI image couldn't reach the API. All three fixed; UI now served by nginx with an `/api` proxy.
- **`make setup`** installed neither pytest nor ruff (`.[dev]` is a dependency group, not an extra). Setup now uses `uv sync`.
- **Lint was never enforced**: `make lint` reported 657 ruff errors and ESLint had no config. Both now pass and CI enforces them.
- **`examples/run_query.py`** imported functions that no longer exist.
- **README** `curl` example used the wrong request field (`question` instead of `research_question`).

- **Canary provider fallback**: `pick_provider()` in `online_canary.py` now sends a health-check completion before committing to a provider. Detects 402 (payment), 401/403 (auth), and quota errors at selection time, automatically falling back to the next provider. Prevents a single provider's credit exhaustion from failing the entire canary run. Refs: Canary #7 (2026-03-02, OpenRouter 402). ([#33](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/33))
- **Canary provider order**: `PROVIDER_ORDER` reordered to `groq → cerebras → gemini → openrouter` (free-tier providers first). ([#33](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/33))
- **Canary timeouts and CI observability**: Added `PYTHONUNBUFFERED=1`, `python -u`, per-query timeout (8 min via `asyncio.wait_for`), and health-check timeout (30s). Ensures real-time log output in CI and prevents indefinite hangs. ([#34](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/34))

### Suspended

- **Online Canary cron schedule temporarily disabled** (2026-03-05). All free-tier LLM providers have exhausted their available quota: Groq hits daily token limit (TPD) after 1 query, OpenRouter has insufficient credits (HTTP 402), Cerebras deprecated model `llama-3.3-70b` (HTTP 404). The canary infrastructure itself is healthy — health-check fallback (#33), timeouts (#34), and unbuffered CI output are all in place. Manual dispatch remains available via `gh workflow run "CDR Online Canary"`. Schedule will be re-enabled once provider quota is restored.

### Dependencies

- **GitHub Actions** (CI):
  - `actions/checkout` 4 → 6 ([#13](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/13))
  - `actions/upload-artifact` 4 → 6 → 7 ([#14](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/14), [#27](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/27))
  - `actions/setup-python` 5 → 6 ([#15](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/15))
  - `actions/cache` 4 → 5 ([#16](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/16))
  - `actions/setup-node` 4 → 6 ([#17](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/17))
- **npm** (`/ui`):
  - Minor-and-patch group: 7 updates including vite, vitest, eslint plugins ([#18](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/18))
  - `jsdom` 25.0.1 → 28.1.0 ([#23](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/23))
  - `autoprefixer` 10.4.24 → 10.4.27 ([#28](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/28))
  - `eslint-plugin-react-hooks` 5.2.0 → 7.0.1 ([#31](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/31))
  - `@vitejs/plugin-react` 4.7.0 → 5.1.4 ([#32](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/32))
  - `react-router-dom` 6.30.3 → 7.13.1 ([#30](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/30))

### Removed

- Closed Dependabot PRs for incompatible major bumps: tailwindcss 3→4 ([#19](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/19)), eslint 9→10 ([#20](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/20)), react-dom ([#22](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/22)), react 18→19 ([#29](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/pull/29)). These require migration work and may be addressed in v0.2.0.
- **The `local-llm` dependency group** (`vllm`, `llama-cpp-python`). CDR never imported either: it talks to local servers over HTTP through the `openai` provider. Installing them into CDR's environment held 70 known vllm vulnerabilities and an old torch in the lock, and vllm caps fastapi below what CDR needs, so it could never be updated. [docs/providers.md](docs/providers.md) now shows how to run vLLM or `llama.cpp` in their own environment.

### Security

- **Known vulnerabilities in the lock cleared.** Dependabot's grouped updates only move direct dependencies, so 28 transitive packages in `uv.lock` had published advisories with fixes available (pypdf, pillow, cryptography, urllib3, requests, python-multipart, pyjwt, mcp, anyio and others). They're upgraded to fixed versions, and with the `local-llm` group gone `pip-audit` over every group reports one advisory, down from 28 packages: pillow's CVE-2026-137940, a crash in `ImageMath` that has no fixed release yet and that CDR doesn't call.

### Community

- Community Profile score raised to 8/8.
- Welcome Discussion created for new contributors.
- Detailed code review posted on [#2](https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/issues/2) for Tianlin0725's environment validation implementation.

## [0.1.0] - 2026-02-16

### 🎉 Initial Open Alpha Release

First public release of Clinical Deep Research (CDR).

### Added

- **13-node LangGraph pipeline**: parse_question → plan_search → retrieve → deduplicate → screen → parse_docs → extract_data → assess_rob2 → synthesize → critique → verify → compose → publish
- **Multi-source retrieval**: PubMed E-utilities + ClinicalTrials.gov v2 API
- **Hybrid ranking**: BM25 sparse + sentence-transformer dense + cross-encoder reranking
- **PMC Open Access fulltext**: JATS XML parsing with structured section extraction
- **Screening**: LLM-based inclusion/exclusion with PICO matching and reason codes
- **Structured extraction**: StudyCards via DSPy-based extraction
- **RoB2 assessment**: All 5 Cochrane domains with Methods section prioritization
- **ROBINS-I assessment**: For non-randomized studies
- **Compositional inference**: A+B⇒C hypothesis generation from cross-study evidence
- **Adversarial critique**: Skeptic agent with 8 critique dimensions
- **Verification**: Citation coverage + entailment checking with quality gates
- **Multi-format output**: Markdown, JSON, HTML reports with PRISMA flowchart
- **8 LLM providers**: Gemini, OpenAI, Anthropic, HuggingFace, Groq, Cerebras, OpenRouter, Cloudflare
- **FastAPI server**: 18 endpoints including run management, export, and metrics
- **React frontend**: Basic UI for run management and report viewing
- **SQLite persistence**: RunStore with checkpoints, records, screening decisions
- **Observability**: Structured tracing (request_id + stage) and metrics collection
- **Test suite**: 635 backend + 81 frontend tests, 0 failures
- **Evaluation framework**: 5-query golden set with 7 quality metrics
- **CI/CD**: GitHub Actions with lint, test, coverage, OpenAPI validation

### Security

- Apache 2.0 license
- Clinical disclaimer on all outputs
- No secrets in repository
- Pinned dependencies (`requirements.lock`)

### Known Issues

- ~45% of runs produce publishable reports; ~48% are marked unpublishable (honest reporting)
- Retrieval limited to PubMed + CT.gov (no Embase/Cochrane)
- No authentication in API
- Fulltext available only for PMC Open Access subset
- RoB2 quality depends on fulltext availability

[Unreleased]: https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/BlueRingsLabs/Clinical-Deep-Research_CDR/releases/tag/v0.1.0
