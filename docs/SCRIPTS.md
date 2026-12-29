# Validation Scripts Guide

Reference guide for the CI validation scripts in `scripts/` (and their synchronized copies in `project-starter/scripts/`).

These scripts run in CI workflows across `tuna-os/.github` and downstream organization repositories to enforce security boundaries, dependency update safety, least-privilege workflow permissions, and supply chain integrity.

The established validation scripts below are dependency-free (written using Python standard library modules or Node standard library). The separate experimental [enrollment report](../organization/README.md) requires PyYAML and jsonschema; it is read-only and does not impose a fleet-wide gate.

---

## Table of Contents

- [Overview & Quick Reference](#overview--quick-reference)
- [Scripts](#scripts)
  - [1. `check-renovate-automerge-policy.py`](#1-check-renovate-automerge-policypy)
  - [2. `check-workflow-permissions.py`](#2-check-workflow-permissionspy)
  - [3. `check-workflow-action-pins.py`](#3-check-workflow-action-pinspy)
  - [`check-image-digest-pins.py`](#check-image-digest-pinspy)
  - [4. `arch-plan.py`](#4-arch-planpy)
  - [5. `auto-qa-tuner.mjs`](#5-auto-qa-tunermjs)
  - [6. `roadmap-index.py`](#6-roadmap-indexpy)
  - [7. `check-workflow-path-filters.py`](#7-check-workflow-path-filterspy)
  - [8. `check-closing-keywords.py`](#8-check-closing-keywordspy)
  - [9. `check-job-installs.py`](#9-check-job-installspy)
  - [10. `check-publishing-workflow-rulesets.py`](#10-check-publishing-workflow-rulesetspy)
  - [11. `fuzz-workflow-checkers.py`](#11-fuzz-workflow-checkerspy)
- [Synchronization with `project-starter`](#synchronization-with-project-starter)
- [Authoring & Updating Policy Scripts](#authoring--updating-policy-scripts)

---

## Overview & Quick Reference

| Script | Purpose | Canonical Location | CI Workflow |
|---|---|---|---|
| [`check-renovate-automerge-policy.py`](#1-check-renovate-automerge-policypy) | Enforces that a repo's own `renovate.json` never turns on major automerge (only the shared preset does) | `scripts/` (synced to `project-starter/scripts/`) | `renovate-policy-check.yml` |
| [`check-workflow-permissions.py`](#2-check-workflow-permissionspy) | Enforces top-level `permissions:` blocks in all workflow files | `scripts/` (synced to `project-starter/scripts/`) | `workflow-permissions-check.yml` |
| [`check-workflow-action-pins.py`](#3-check-workflow-action-pinspy) | Enforces that external `uses:` action references are pinned to full 40-character commit SHAs | `scripts/` (synced to `project-starter/scripts/`) | `workflow-action-pin-check.yml` |
| [`check-image-digest-pins.py`](#check-image-digest-pinspy) | Requires registry images in shared CI/build files to include a sha256 digest | `scripts/` | Downstream repositories invoke it from their own CI |
| [`arch-plan.py`](#4-arch-planpy) | Validates architecture input matrix (`x86_64`, `aarch64`) for Flatpak packaging | `scripts/` | `arch-plan-check.yml` |
| [`auto-qa-tuner.mjs`](#5-auto-qa-tunermjs) | Self-tunes QA gate threshold parameters based on workflow outcome observations | `scripts/` | None: run it by hand. `script-self-tests.yml` runs its tests |
| [`roadmap-index.py`](#6-roadmap-indexpy) | Verifies and regenerates `ROADMAP-INDEX.md` inventory against live GitHub API data | `scripts/` | `roadmap-index-automation.yml` |
| [`check-workflow-path-filters.py`](#7-check-workflow-path-filterspy) | Fails on a pull request `paths:` filter that has no listed reason | `scripts/` (synced to `project-starter/scripts/`) | `workflow-permissions-check.yml` (step `Check pull request path filters`). `script-self-tests.yml` runs its tests |
| [`check-job-installs.py`](#9-check-job-installspy) | Reports unsafe PyPI/npm installs in workflow `run:` steps, including installs in credentialed or write-enabled jobs | `scripts/` | `actions-security.yml` (report-only). `script-self-tests.yml` runs its tests |
| [`check-publishing-workflow-rulesets.py`](#10-check-publishing-workflow-rulesetspy) | Checks whether protected publishing workflow refs have a matching ruleset | `scripts/` | `publishing-workflow-ruleset-check.yml` |
| [`fuzz-workflow-checkers.py`](#11-fuzz-workflow-checkerspy) | Mutation-fuzzes the hand-written workflow readers for crashes and pinning-property failures | `scripts/` | None: run it by hand. `script-self-tests.yml` runs its baseline test |
| [`test-codecov-upload-check.py`](../scripts/test-codecov-upload-check.py) | Tests the reusable Codecov upload check in report-only and enforcing modes | `scripts/` | `script-self-tests.yml` runs it |
| [`test-declared-checks.py`](../scripts/test-declared-checks.py) | Tests suite discovery and baseline parsing in `declared-checks.yml`, and that its pinned tool-manifest `ref:` is an ancestor of both HEAD and the base branch, with a manifest that matches the PR base (skipped on shallow clones) | `scripts/` | `script-self-tests.yml` runs it |
| [`enrollment-report.py`](../organization/README.md) | Experimental read-only policy conformance report over local checkouts | `scripts/` | `enrollment-prototype-test.yml` (tests only) |

---

## Scripts

### 1. `check-renovate-automerge-policy.py`

#### Purpose & Policy Background
Enforces organization policy ([tuna-os/.github#12](https://github.com/tuna-os/.github/issues/12), changed Dec 17 2026): every update type, major included, automerges once all of a PR's checks pass, but **major automerge is switched on only in the shared preset (`default.json`)**, so it can be switched off for the whole org in one place. A repo's own `renovate.json` must not turn it on itself; it holds a risky package back with a scoped `enabled: false` rule instead.

A syntactically valid `renovate.json` can inadvertently automerge major updates when package rules are layered across presets and overrides (see incidents [tuna-os/tunaOS#1612](https://github.com/tuna-os/tunaOS/issues/1612) and [tuna-os/tunaOS#1636](https://github.com/tuna-os/tunaOS/issues/1636)). Standard JSON schema validators cannot detect this semantic configuration interaction.

This script acts as a conservative semantic analyzer:
- It tracks the running automerge state across top-level configurations and unscoped `packageRules`.
- Any unscoped rule that omits `matchUpdateTypes` or includes `"major"` and sets `"automerge": true` triggers a violation.
- Package-scoped rules (using scoping keys like `matchPackageNames`, `matchDatasources`, `matchDepNames`, etc.) setting `"automerge": true` for major updates are flagged independently. Narrow package rules setting `"automerge": false` are never allowed to clear broader unscoped violations.

#### CLI Usage & Examples
```bash
# Validate default Renovate configuration (defaults to renovate.json if no argument provided)
python3 scripts/check-renovate-automerge-policy.py renovate.json

# Validate project-starter configuration
python3 scripts/check-renovate-automerge-policy.py project-starter/renovate.json

# Run unit tests, the project-starter sync check, and the check that
# .github/CODEOWNERS names an owner for default.json
python3 scripts/test-renovate-automerge-policy.py
```

#### Exit Codes
- `0`: Compliant — no rule permits automerging major updates.
- `1`: Violation detected (or input file could not be read / parsed as JSON).

#### Common Failure Scenarios & Troubleshooting
- **Error:** `FAIL: renovate.json violates the org automerge policy: 'major' updates would automerge...`
  - *Cause:* A top-level `"automerge": true` was set without disabling automerge for major updates, or a `packageRules` entry enabled automerge without restricting `matchUpdateTypes` to non-major updates.
  - *Fix:* Ensure major updates are explicitly excluded or have automerge disabled:
    ```json
    {
      "packageRules": [
        {
          "matchUpdateTypes": ["minor", "patch", "pin", "digest"],
          "automerge": true
        }
      ]
    }
    ```
- **Error:** `ERROR: could not read/parse <file>: ...`
  - *Cause:* File path does not exist or JSON syntax is invalid.
  - *Fix:* Check file path and validate JSON syntax (e.g. `jq . renovate.json`).

---

### 2. `check-workflow-permissions.py`

#### Purpose & Policy Background
Enforces organization security baseline ([tuna-os/.github#155](https://github.com/tuna-os/.github/issues/155)): **every GitHub Actions workflow must declare an explicit top-level `permissions:` block**.

Workflows without an explicit top-level `permissions:` block inherit the repository's default token scope (`GITHUB_TOKEN`), which is typically configured as read-and-write across multiple scopes. Under the principle of least privilege, workflows should declare minimum required scopes (such as `contents: read`).

The script is dependency-free: it implements a lightweight YAML structural scanner that parses top-level mapping keys and indentation without requiring PyYAML. It checks every document in a YAML stream (handling multi-document files separated by `---`).

#### CLI Usage & Examples
```bash
# Scan a directory of workflow files (.yml and .yaml)
python3 scripts/check-workflow-permissions.py .github/workflows

# Output results in machine-readable JSON format
python3 scripts/check-workflow-permissions.py .github/workflows --json

# Quiet mode (suppress output, return exit code only)
python3 scripts/check-workflow-permissions.py .github/workflows --quiet

# Run unit tests
python3 scripts/test_check_workflow_permissions.py
```

#### Exit Codes
- `0`: Compliant — every workflow file declares an explicit top-level `permissions:` block. `permissions: {}` counts: it grants no scopes.
- `1`: Violation detected — one or more workflow files lack a top-level `permissions:` block.
- `2`: The specified directory does not exist (message on stderr).

#### Common Failure Scenarios & Troubleshooting
- **Error:** `❌ 1 workflow(s) missing an explicit top-level permissions block: .github/workflows/foo.yml: missing top-level permissions: block`
  - *Cause:* The workflow file either omits `permissions:`, declares a bare `permissions:` key with no scopes, or only declares permissions inside individual jobs rather than at the top level.
  - *Fix:* Add a top-level `permissions:` block near the top of the workflow file:
    ```yaml
    name: CI
    on: [push, pull_request]

    permissions:
      contents: read
    ```
- **Error:** `Commented-out permissions block flagged`
  - *Cause:* Lines beginning with `#` are comments and do not satisfy the required permission block.

---

### 3. `check-workflow-action-pins.py`

#### Purpose & Policy Background
Enforces supply-chain security standards ([tuna-os/.github#285](https://github.com/tuna-os/.github/issues/285)): **external GitHub Actions references (`uses:`) must be pinned to full 40-character commit SHAs, or locked in the workflow directory's `actions.lock`**.

A `uses:` reference targeting mutable tags (such as `@v4`, `@v7.0.1`) or branches (such as `@main`) executes whatever code exists at that ref when the workflow triggers. If an upstream repository is compromised or a tag is moved, malicious code can execute in CI. Pinning to an immutable 40-character commit SHA prevents this attack vector.

Special rules:
- **Local actions:** Relative path references (e.g. `uses: ./.github/actions/foo`) are exempt because they are already bound to the repository commit being checked out.
- **Self-repository references:** References into the repository being checked (passed via `--self-repo owner/repo`) are exempt from SHA pinning because they resolve to the same repository tree.
- **Lockfile:** If the directory holds an `actions.lock` written by [`gh actions-lock`](https://docs.github.com/en/actions/how-tos/secure-your-work/lock-workflow-dependencies), a tag or branch reference passes when the lockfile lists it for that workflow. The lockfile pins it to a commit SHA. Reusable workflow calls (`owner/repo/.github/workflows/x.yml@ref`) have no lockfile entry and still need a SHA. Run `gh actions-lock --verify` in CI to check that the lockfile is current; this script checks only coverage.
- **Unreadable spellings fail closed:** The script reads one line at a time, and remembers only whether it is inside a flow collection (`{ ... }`, `[ ... ]`) or a block scalar (`run: |`). A `uses` key it cannot follow is a violation, not a skip: an empty value (reference on the next line), a block scalar value (`|`, `>`), a YAML tag (`!!str`), an alias or anchor (`*a`, `&a`), a quoted value with no closing quote on the line, a double-quoted value with a backslash escape (`"actions/checkout\x40main"`, where YAML decodes `\x40` to `@`), a quoted or escaped key (`"uses":`, `"us\u0065s":`), a key with an anchor or tag (`&x uses:`, `!!str uses:`), an explicit `? uses` key or a bare `?` whose key is on a later line, a quoted key at key position that does not end on its line (`"u\` folded onto the next line, or an unclosed `'us`) or that holds an escape past U+10FFFF (`"\UFFFFFFFF"`), and a `uses` key inside a flow collection (`{ uses: ... }`, `{ ? uses : ... }`, `[{uses: ...}]`, or a `uses:` on a later line of a multi-line one). The `:` explicit-value marker (`? steps` then `  : [{uses: ...}]` or `  : uses: ...`) and a `---` document-start marker before a flow collection (`--- {uses: ...}`) are read like any other lead. Text that only mentions `uses:` (a comment, a quoted string, a `run: |` script) is ignored. Write the reference as `uses: owner/repo@<sha>` on one line.

#### CLI Usage & Examples
```bash
# Scan workflows directory for unpinned action references
python3 scripts/check-workflow-action-pins.py .github/workflows

# Scan with self-repository exemption (exempts references to tuna-os/.github)
python3 scripts/check-workflow-action-pins.py .github/workflows --self-repo "tuna-os/.github"

# Output in JSON format
python3 scripts/check-workflow-action-pins.py .github/workflows --json

# Run unit tests
python3 scripts/test_check_workflow_action_pins.py
```

#### Exit Codes
- `0`: Compliant — all external `uses:` action references are pinned to full 40-character hex commit SHAs or locked in `actions.lock`.
- `1`: Violation detected — one or more `uses:` lines reference mutable branches or version tags that no lockfile entry covers.
- `2`: Usage error (e.g. target directory does not exist).

#### Common Failure Scenarios & Troubleshooting
- **Error:** `❌ 1 GitHub Actions reference(s) not pinned to a commit SHA or locked: uses reference actions/checkout@v4 is pinned to mutable ref @v4 -- use a 40-character commit SHA or lock it with gh actions-lock`
  - *Cause:* An action is pinned to a release tag (`@v4`) or branch (`@main`) that `actions.lock` does not list for that workflow.
  - *Fix:* Run `gh actions-lock` to lock the reference, or resolve the full 40-character commit SHA of the tag or release and include an inline comment indicating the version:
    ```yaml
    - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
    ```

### `check-image-digest-pins.py`

#### Purpose & Policy Background
Requires registry image references to pin an immutable `@sha256:<64 hex>` digest. It scans workflow files under `.github/workflows/`, the root `Justfile`, `just/*.just`, and root `Containerfile*` files. Pass `--extra PATH` for repository-specific files such as a JSON image manifest. References under `ghcr.io/tuna-os/` are exempt.

The script is a dependency-free text scanner rather than a YAML or shell parser. It recognizes image/container fields, image-variable assignments, common container CLI commands (including backslash-continued commands), Docker container-action references (`uses: docker://...`), and `FROM` / `COPY --from` Containerfile instructions while excluding known local build stages.
Each container CLI invocation is checked separately, with shell separators delimiting commands; options before the image (and separate values for recognized value-taking options) are skipped. Variable and template references, localhost images, transport/path arguments, and named `COPY --from` contexts are ignored; unpinned external registry images remain violations.

#### CLI Usage & Examples
```bash
# Scan the current repository
python3 scripts/check-image-digest-pins.py

# Include an extra repository-specific image manifest
python3 scripts/check-image-digest-pins.py --extra shared/ci/frontends.json

# Run unit tests
python3 scripts/test_check_image_digest_pins.py
```

#### Exit Codes
- `0`: Compliant — scanned registry image references have valid sha256 digests or are exempt TunaOS images.
- `1`: Violation detected — a scanned reference has no digest or a malformed digest.
- `2`: Usage or I/O error — the root is missing or an extra file cannot be read.

---

### 4. `arch-plan.py`

#### Purpose & Policy Background
Serves as the single source of truth for architecture planning in the reusable `publish-flatpak.yml` workflow ([tuna-os/.github#90](https://github.com/tuna-os/.github/issues/90), [tuna-os/tunaOS#90](https://github.com/tuna-os/tunaOS/issues/90)).

Before this script existed, architecture inputs were parsed independently in multiple workflow steps, causing issues when unsupported or misspelled architectures entered the matrix without corresponding download or index steps.

`arch-plan.py`:
- Validates the input array against supported architectures (`x86_64`, `aarch64`).
- Rejects empty lists, duplicates, and unknown architectures.
- Assigns runner targets (`ubuntu-24.04` for `x86_64`, `ubuntu-24.04-arm` for `aarch64`).
- Designates a deterministic primary architecture (preferring `x86_64`) for the unsuffixed `:latest` tag.
- Emits `$GITHUB_OUTPUT` parameters (`matrix`, `primary`, `runners`) when executed in GitHub Actions.

#### CLI Usage & Examples
```bash
# Run with CLI argument (JSON array)
python3 scripts/arch-plan.py '["x86_64","aarch64"]'

# Run with environment variable ARCHS_INPUT
ARCHS_INPUT='["x86_64"]' python3 scripts/arch-plan.py

# Run unit tests
python3 scripts/test-arch-plan.py
```

#### Exit Codes
- `0`: Success — plan JSON generated and printed to stdout (and written to `$GITHUB_OUTPUT` if defined).
- `1`: Invalid input — invalid JSON, unsupported architecture, duplicate entry, or empty list.

#### Common Failure Scenarios & Troubleshooting
- **Error:** `ERROR: unsupported architecture 'arm64': supported values are x86_64, aarch64`
  - *Cause:* An invalid or shorthand architecture name was passed (e.g. `arm64` instead of `aarch64`).
  - *Fix:* Use the canonical names `x86_64` or `aarch64`.

---

### 5. `auto-qa-tuner.mjs`

#### Purpose & Policy Background
Implements self-tuning quality-gate thresholds ([tuna-os/.github#56](https://github.com/tuna-os/.github/issues/56)). It monitors QA gate failure rates across recent runs and dynamically adjusts `alert_threshold` within configured `[min_threshold, max_threshold]` bounds in `.github/auto-qa-tuning.json`:
- When failure rates are consistently low, it tightens thresholds by a configured step.
- When failure rates exceed thresholds, it holds thresholds and signals a breach (preventing premature loosening during active incidents).
- When samples are below `min_sample_runs`, it preserves current thresholds.

#### CLI Usage & Examples
```bash
# Analyze observations and report recommendations
node scripts/auto-qa-tuner.mjs \
  --config .github/auto-qa-tuning.json \
  --observations /tmp/observations.json \
  --report /tmp/tuning-report.md

# Apply recommendations in place to the configuration file
node scripts/auto-qa-tuner.mjs \
  --config .github/auto-qa-tuning.json \
  --observations /tmp/observations.json \
  --apply

# Run unit tests
node scripts/test-auto-qa-tuner.mjs
```

No workflow runs the tuner or collects its observations. CI runs only its
tests, in the `Node self-tests` job of `script-self-tests.yml`.

#### Exit Codes
- `0` (`EXIT_STEADY`): Steady state — all gates operating normally within bounds, no changes needed.
- `1` (`EXIT_ATTENTION`): Attention needed — a threshold breach was detected, or a threshold adjustment is proposed.
- `2` (`EXIT_ERROR`): Usage or input error (missing files, malformed JSON, invalid arguments).

---

### 6. `roadmap-index.py`

#### Purpose & Policy Background
Regenerates and verifies the organization-wide `ROADMAP-INDEX.md` repository table against the live GitHub API ([tuna-os/.github#110](https://github.com/tuna-os/.github/issues/110)). It checks each active repository in the `tuna-os` organization to determine its real default branch and whether a `ROADMAP.md` exists on that branch.

The same weekly pass also runs the report-only ROADMAP status check accepted on [tuna-os/remora#219](https://github.com/tuna-os/remora/issues/219) ([tuna-os/.github#421](https://github.com/tuna-os/.github/issues/421)). For every repository that has a roadmap on its default branch it reports:

1. A table row whose same-repository `#N` issue is closed while the row status is not complete, or open while the row is marked complete.
2. A `Current Quarter` heading that names a quarter that has ended.
3. A `Last updated` date more than 90 days old.

Findings are written to the GitHub Actions job summary (`$GITHUB_STEP_SUMMARY`) and to the generated `<!-- BEGIN GENERATED ROADMAP STATUS -->` section of `ROADMAP-INDEX.md`. They never change the exit code: a finding is not an error, and this is not a per-repository CI gate. Prose claims such as publisher paths or latest-release names remain outside the check.

#### CLI Usage & Examples
```bash
# Verify whether ROADMAP-INDEX.md matches current GitHub state (read-only)
python3 scripts/roadmap-index.py --check

# Regenerate ROADMAP-INDEX.md in place
python3 scripts/roadmap-index.py --write

# Run unit tests
python3 scripts/test-roadmap-index.py
```

#### Exit Codes
- `0`: Up to date (under `--check`), or successfully written (under `--write`). Status findings do not change this.
- `1`: Drift detected (table or generated status section in `ROADMAP-INDEX.md` does not match live GitHub data).
- `2`: Network or GitHub API error (including an empty repository list).

---

### 7. `check-workflow-path-filters.py`

#### Purpose & Policy Background
Enforces [tuna-os/.github#412](https://github.com/tuna-os/.github/issues/412): **a workflow runs on every pull request, unless an exceptions file gives the reason it may not**.

A `paths:` or `paths-ignore:` filter on a pull request trigger is a second list of the files that a check reads, kept by hand. When a test gains an input that the filter does not name, a pull request that changes only that input starts no check. The check then passes because it did not run (#189, #369, #412). `push:` filters are not checked, because a push to the default branch has already passed its pull request.

The script reads `on.pull_request` and `on.pull_request_target` in each workflow and reports:
- a `paths:` or `paths-ignore:` filter on a workflow that the exceptions file does not name;
- an exceptions entry for a workflow that does not exist or has no such filter (a stale exception);
- an exceptions entry with no reason, or a name listed twice;
- an `on:` block that it cannot read (#419).

The script has no YAML parser. It follows one spelling of `on:`: the key at column 0, and each trigger and each of its keys on a line of its own. It also reads a flow mapping that opens and closes on the line of `on:` or of the trigger. GitHub accepts other spellings, and a filter in one of them must not read as "no filter". The script therefore reports these as a violation, and an exceptions entry does not cover them:
- a trigger that takes its value from an anchor (`pull_request: *filtered`). An alias on the filter key alone (`paths: *shared`) is read as a filter;
- a flow mapping that starts on the line after its key, or that ends on a later line;
- a line at trigger level, or inside a pull request trigger, that is neither `key:` nor a list item (an explicit `? key`, a merge key);
- a workflow with no `on:` key at column 0 (top-level keys indented, or the whole file written as JSON).

To clear the violation, write the trigger in the plain spelling. Text under other triggers, such as a `workflow_call` input description, is not checked.

The exceptions file holds one `<workflow file name> <reason>` per line. Lines that start with `#` are comments. This repository keeps it at `.github/path-filter-exceptions.txt`, and `project-starter` ships its own at `project-starter/.github/path-filter-exceptions.txt`. List a workflow only when its filter names exactly the files that its jobs read.

#### CLI Usage & Examples
```bash
# Check this repository's workflows against its exceptions file
python3 scripts/check-workflow-path-filters.py .github/workflows \
  --exceptions .github/path-filter-exceptions.txt

# Output in JSON format
python3 scripts/check-workflow-path-filters.py .github/workflows --json

# Run unit tests, the stale-exception check and the project-starter sync check
python3 scripts/test_check_workflow_path_filters.py
```

#### Exit Codes
- `0`: Compliant. Every pull request path filter has a listed reason, and every listed reason has a filter.
- `1`: Violation detected.
- `2`: Usage error (the workflow directory or the exceptions file does not exist).

#### Common Failure Scenarios & Troubleshooting
- **Error:** `` .github/workflows/foo.yml: `on.pull_request.paths` skips pull requests that change other files ``
  - *Cause:* The workflow filters pull requests by path, and the exceptions file does not name it.
  - *Fix:* Remove the `paths:` key under `pull_request:`. If the job is slow and its filter names exactly the files it reads, add a line with the reason to the exceptions file.
- **Error:** `` exception for `foo.yml` is stale ``
  - *Cause:* The workflow was removed or renamed, or its filter was removed.
  - *Fix:* Delete the line from the exceptions file.

---

### 8. `check-closing-keywords.py`

#### Purpose & Policy Background
Option A of [tuna-os/.github#423](https://github.com/tuna-os/.github/issues/423): **a PR must not close an issue it resolves only in part**. A closing keyword (`Fixes #N`) closes the issue on merge, so the remaining half is never worked.

The script reads a PR body and fails each line that has a closing keyword (Close, Closes, Closed, Fix, Fixes, Fixed, Resolve, Resolves, Resolved; any case) followed by `#N` or `owner/repo#N` when:
- the same line contains `needs-human`; or
- issue N has the label `hive/workflows-lane` and no changed file is under `.github/workflows/`.

`Refs #N` and `Part of #N` lines never fail. For each failing line it prints a message that tells the author to write `Part of #N` or `Refs #N`.

#### Use by the hive-open-pr relay
The relay calls the script before it opens a PR. It writes the PR body to a file, the changed paths one per line to a second file, and a JSON map of issue number to label names (for each issue the body names) to a third. It refuses to open the PR on exit code `1` and shows the output to the author. This repository does not contain the relay: the owner still has to wire the script in.

#### CLI Usage & Examples
```bash
python3 scripts/check-closing-keywords.py \
  --body pr-body.md --changed-files changed.txt --issue-labels labels.json
# labels.json: {"412": ["hive/workflows-lane"], "tuna-os/docs#803": ["bug"]}

python3 scripts/test_check_closing_keywords.py
```

#### Exit Codes
- `0`: No line closes an issue it only resolves in part.
- `1`: At least one line fails.
- `2`: Usage error (an input file is missing or not valid).

---

### 9. `check-job-installs.py`

#### Purpose & Policy Background
Scans `pip install`, `npm install` / `npm i`, and `npx` invocations in GitHub Actions `run:` steps. It reports package installs without an exact version pin or hash, `pip install -r` commands without `--require-hashes`, and bare `npm install` commands that resolve dependencies from a manifest.

Jobs with write permissions (at the workflow or job level) or references to GitHub secrets or `github.token` use a stricter policy: pip installs must use `--require-hashes` and provide package hashes, and npm must use `npm ci` with a repository-root `package-lock.json` or `npm-shrinkwrap.json`. `npx` downloads are also rejected in these jobs; use a locked local executable instead. Job-level permissions override workflow-level permissions. The checker verifies the npm lockfile exists; `npm ci` enforces its consistency when run.

The check is report-only in this repository's `actions-security.yml` job. To use it in another repository, copy `scripts/check-job-installs.py` there and run it from an existing workflow:

```bash
python3 scripts/check-job-installs.py .github/workflows --report-only
```

To make the policy gating instead, omit `--report-only`. The checker uses only Python's standard library.

#### CLI Usage & Examples
```bash
# Report without failing the workflow
python3 scripts/check-job-installs.py .github/workflows --report-only

# Fail on findings
python3 scripts/check-job-installs.py .github/workflows

# Run unit tests
python3 scripts/test_check_job_installs.py
```

#### Exit Codes
- `0`: No findings, or `--report-only` was provided.
- `1`: Findings were detected in strict mode.
- `2`: Usage error (the workflow directory does not exist).

### 10. `check-publishing-workflow-rulesets.py`

#### Purpose
Scans the repositories listed in `.github/publishing-workflow-rulesets.json` for
workflows that grant `packages: write`, `contents: write`, or `id-token: write`.
For those workflows, branch refs compared with `github.ref` and `refs/heads/...`
must have an applicable branch ruleset; push triggers for `v*` tags must have
an active tag ruleset covering the tag pattern. The scheduled job is read-only
and uses only the workflow's `GITHUB_TOKEN` (exposed to `gh` as `GH_TOKEN`).

#### Validation
```bash
python3 scripts/check-publishing-workflow-rulesets.py
python3 scripts/test_check_publishing_workflow_rulesets.py
```

The test uses workflow and ruleset JSON fixtures and does not contact GitHub.
Exit code `1` reports uncovered refs; API/configuration errors exit `2`.

---

### 11. `fuzz-workflow-checkers.py`

#### Purpose & Policy Background
Mutation-fuzzes the hand-written workflow readers ([tuna-os/.github#521](https://github.com/tuna-os/.github/issues/521)): the permissions, action-pins and path-filter checkers and the job-installs scanner parse workflow text with regexes and indentation rules, not a YAML parser, and each gates pull requests. The fuzzer mutates the workflows in `.github/workflows/` and `project-starter/.github/workflows/` and feeds every mutant to `check_file`, `find_pr_path_filters`, `find_unreadable_triggers` and `scan_workflow_text`. Mutants are bytes. The edits are character insert, delete and duplicate, line duplicate, a cut after an `@` (an empty ref), NUL bytes, lone CR and CRLF, odd indentation, and invalid UTF-8.

It asserts two oracles:

- **(a) No crash.** A reader raises nothing except a documented exception. The only one is `UnicodeDecodeError`, which the file readers raise on invalid UTF-8 and which the fuzzer triggers with its invalid-byte mutation.
- **(b) Pinning never creates a violation.** Every readable single-line `uses:` ref in a UTF-8-readable mutant (outside block scalars, flow collections, comments, and fail-closed unreadable spellings) is replaced by a 40-hex SHA, and the result is checked in a scratch directory with no `actions.lock`. It must leave no pinning violation and neither introduce nor alter any fail-closed unreadable-spelling violation, so a checker that rejects a valid pin fails. The corpus workflows use tag refs that only their `actions.lock` allows; the rewrite turns those into SHAs, so the lockfile plays no part in the check. An unpinned `docker://` image is exempt because the rewrite leaves it alone, and pre-existing fail-closed unreadable-spelling violations (such as unclosed quoted keys, block scalars, flow mappings, or YAML tags) are preserved unchanged.

On success it prints how many times oracle (b) ran and how many of those rewrote a mutable ref. On failure it prints the seed, the iteration, the oracle and the failing input, as text and as exact bytes. Standard library only, like the checks themselves. `scripts/test_fuzz_workflow_checkers.py` also shows that the fuzzer can fail: it puts back the trailing-`@` crash in `check-workflow-action-pins.py`, and stubs a checker that rejects a valid pin, and expects a failure for each. It also runs `main()` against a stubbed reader and asserts exit code 1 with the seed, iteration, oracle and failing input in the report, and exit code 2 for `--iterations 0`, a negative count and an empty corpus.

#### CLI Usage & Examples
```bash
# Full baseline run (must exit 0)
python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1

# Short fixed-seed baseline, as run by script-self-tests.yml
python3 scripts/test_fuzz_workflow_checkers.py
```

#### Exit Codes
- `0`: No crashes and no property failures across all iterations.
- `1`: A reader crashed or oracle (b) failed; the output names the seed, iteration and input.
- `2`: Usage error (no corpus workflows found, or `--iterations` below 1).

---

## Synchronization with `project-starter`

Four validation scripts ship as byte-identical copies in `project-starter/scripts/` so that newly scaffolded repositories receive current policy enforcement gates:

1. `scripts/check-renovate-automerge-policy.py` ↔ `project-starter/scripts/check-renovate-automerge-policy.py`
2. `scripts/check-workflow-permissions.py` ↔ `project-starter/scripts/check-workflow-permissions.py`
3. `scripts/check-workflow-action-pins.py` ↔ `project-starter/scripts/check-workflow-action-pins.py`
4. `scripts/check-workflow-path-filters.py` ↔ `project-starter/scripts/check-workflow-path-filters.py`

### Why Synchronization Matters
`project-starter/` is copied verbatim into new repositories when they are created. If a bug fix or security policy update is made to `scripts/` without updating `project-starter/scripts/`, new repositories will inherit outdated or drifting checks.

### Verifying Synchronization
Each script's own test asserts that its two copies are byte-identical:

| Copy | Assertion | Runs on a starter-only edit |
|---|---|---|
| `check-renovate-automerge-policy.py` | `scripts/test-renovate-automerge-policy.py` | Yes — `renovate-policy-check.yml` lists both paths |
| `check-workflow-action-pins.py` | `scripts/test_check_workflow_action_pins.py` | Yes — `workflow-action-pin-check.yml` has no paths filter |
| `check-workflow-permissions.py` | `scripts/test_check_workflow_permissions.py` | Yes — `script-self-tests.yml` lists `project-starter/scripts/**` |
| `check-workflow-path-filters.py` | `scripts/test_check_workflow_path_filters.py` | Yes: `script-self-tests.yml` runs on every pull request |

- You can manually verify file synchronization at any time using `cmp` or `diff`:
  ```bash
  diff -u scripts/check-renovate-automerge-policy.py project-starter/scripts/check-renovate-automerge-policy.py
  diff -u scripts/check-workflow-permissions.py project-starter/scripts/check-workflow-permissions.py
  diff -u scripts/check-workflow-action-pins.py project-starter/scripts/check-workflow-action-pins.py
  diff -u scripts/check-workflow-path-filters.py project-starter/scripts/check-workflow-path-filters.py
  ```

---

## Authoring & Updating Policy Scripts

When modifying existing validation scripts or authoring new checks, adhere to the following principles:

1. **Zero External Dependencies:**
   - Keep scripts dependency-free using the standard library (`sys`, `os`, `json`, `re`, `argparse`, `pathlib`).
   - Scripts must execute directly on standard GitHub Actions runners (`ubuntu-latest`) without requiring `pip install` or package manager steps.

2. **Conservative Security Boundaries (Fail Closed):**
   - For security checks (like Renovate policies and workflow action pins), err on the side of reporting a violation rather than silently skipping unknown syntax or narrow rules.
   - Flag potential bypasses and let human reviewers confirm or adjust.

3. **Multi-Document & Quoting Safety:**
   - Parse YAML streams taking into account multi-document markers (`---`).
   - Avoid shell string interpolation (`${{ ... }}`) in workflow caller definitions; pass values via environment variables to avoid code injection vulnerabilities (see [`AGENTS.md`](../AGENTS.md)).

4. **Update Both Copies Simultaneously:**
   - Whenever editing one of the four synced `scripts/check-*.py` scripts, copy the updated script into `project-starter/scripts/` in the same commit.
   - Run that script's test before committing to ensure the byte-sync assertion passes.

5. **Provide Automated Unit Tests:**
   - Pair every new or modified validation script with a corresponding unit test in `scripts/` (e.g. `scripts/test_*.py`).
