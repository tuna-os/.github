# AGENTS.md — agent guide for tuna-os/.github

The **org defaults repo**. Nothing here builds a product; everything here
applies to other repositories.

## How changes propagate

Four different mechanisms, with different blast radii:

| Path | Reaches |
|---|---|
| `.github/ISSUE_TEMPLATE/`, `PULL_REQUEST_TEMPLATE.md`, `DISCUSSION_TEMPLATE/`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md` | Every org repo that does not ship its own copy — immediately, with no merge in that repo |
| `profile/README.md` | The organisation's public landing page |
| `.github/workflows/*.yml` with `on: workflow_call`, and `.github/actions/*` | Cross-repository callers pin a complete commit SHA and adopt changes through reviewed pin updates; legacy `@main` callers still receive merges immediately |
| `project-starter/` | A template **copied** into new repos; not used by this repo |

Cross-repository workflow and action references must use complete commit SHAs
(#285/#288/#335; migration tracker #152), with Renovate keeping pins current.
The existing `--self-repo` checker exception applies only to references into
the repository being checked, not to every first-party repository. It remains
unchanged. A pinned workflow can still contain mutable nested references;
pinning its caller alone does not make the entire execution graph immutable.

Some existing callers still track `@main` until migrated, so a merge can affect
them immediately. SHA-pinned callers receive the workflow revision when their
pin update lands and can roll it back by restoring a reviewed prior SHA.
`publish-flatpak.yml`'s inputs and each action's `inputs:` block remain public
APIs: check callers before renaming an input or changing what a default means.

## Don't put an input back into a script body

For developer guidance and examples, see
[`docs/ACTION_SECURITY.md`](docs/ACTION_SECURITY.md).

`update-flatpak-index/action.yml` routes every input through `env:` rather
than `${{ }}` interpolation, and that is load-bearing. **Actions substitutes
expressions into the script TEXT before bash parses it**, so an interpolated
value is parsed as shell. Quoting narrows it and does not close it — a value
containing a double quote ends the quoted region — and `--tags` was unquoted
outright, deliberately, so word-splitting would spread a multi-tag list into
argparse's `nargs="+"`.

Demonstrated against the rendered script: `tags: latest; touch /tmp/PWNED` ran
the `touch`, created the file, and still **exited 0**, so the step looked
clean. As an env var the value is data, and `read -ra` does the splitting the
multi-tag case actually needs. No caller was exploitable — the only one passes
a literal `latest` — but this action is the migration target for eight repos
whose jobs hold `packages: write` and `FLATPAK_INDEX_TOKEN`.

## The drift check, and what it does not cover

[`flatpak-tooling-drift-check.yml`](.github/workflows/flatpak-tooling-drift-check.yml)
is an interim guard for
[tuna-os/tunaOS#1183](https://github.com/tuna-os/tunaOS/issues/1183). Its canonical
source is `tuna-os/flatpak-index/scripts/update-index.py`. The action copy here,
`.github/actions/update-flatpak-index/update-index.py`, belongs to a retired
action. It is a frozen older copy: the workflow does not compare it with
canonical, and it stays unchanged when canonical changes (#503).

### Current status

As verified on 2026-11-13, the workflow is **manually disabled**
(`disabled_manually`); the Monday 06:00 UTC schedule in YAML is not running.
The [last scheduled run, 2026-10-12](https://github.com/tuna-os/.github/actions/runs/38267777559),
failed with two drifted repos: `blueshell` and `docs`. The other configured
repos were migrated. `blueshell` has since migrated
([tuna-os/blueshell#85](https://github.com/tuna-os/blueshell/issues/85)), and
the retired `finupdate` was removed from the list.

Re-enable the workflow once the last remaining migration lands:
[tuna-os/docs#448](https://github.com/tuna-os/docs/issues/448). Track migration
progress in [#271](https://github.com/tuna-os/.github/issues/271); this dated
snapshot documents the status requested in
[#292](https://github.com/tuna-os/.github/issues/292).

### Coverage and limits

The configured repo list is `Tavern bootc-installer blueshell docs
gtk-office-suite mandelbrot`. For each repo's default branch, the
workflow compares `.github/scripts/update-index.py` with canonical. Without a
local copy, it looks for a workflow using the shared `publish-flatpak.yml`,
`publish-flatpak-index`, or `update-flatpak-index` tooling before calling the
repo migrated. A missing copy alone is an error, as is a divergent copy.

`flatpak-index/scripts/update-index.py` is checked as the canonical source,
and `docs` and `Tavern` are in the application list. Coverage is limited to
that explicit list and the `.github/scripts/update-index.py` path; the check
does not discover copies elsewhere (for example `scripts/update-index.py`
in an app repo) or new publishers automatically. Add new flatpak publishers
to `REPOS` when they adopt the remote.

### Remediation

Migrate app repos to the reusable `publish-flatpak.yml` workflow or the shared
`publish-flatpak-index` / `update-flatpak-index` composite actions, then delete
their vendored script. Manually copying the canonical script into each app
leaves the duplication in place. If a local change is needed, port it to
`tuna-os/flatpak-index/scripts/update-index.py`; do not sync it into the frozen
action copy here.

## Default branches are not all `main`

`ROADMAP-INDEX.md` is the org-wide inventory, and it exists because the
TunaOS ROADMAP drifted against a guess. The lesson is written into it:
**`bootc-installer`, `fisherman`, `changelog-action`, `kde-build-meta` and
`mariner` default to something other than `main`.** Hardcoding `main` is how a
roadmap got stranded on the wrong branch while `dev` stayed unplanned. Resolve
the default branch per repo rather than assuming.

The same weekly script runs the report-only ROADMAP status check accepted on
remora#219 (tuna-os/.github#421): same-repo `#N` state against a table row's
status, an ended "Current Quarter" heading, and a "Last updated" date over 90
days old. Findings go to the job summary and a generated `ROADMAP-INDEX.md`
section; they never fail a workflow. Do not turn them into a per-repo gate.

## Checks

```bash
python3 scripts/check-renovate-automerge-policy.py renovate.json
```

`renovate-policy-check.yml` enforces [#12](https://github.com/tuna-os/.github/issues/12)
against repo-level `renovate.json` files. Since Dec 17 2026 majors automerge once
checks pass, but only `default.json` switches that on; a repo config must not add
it through layered `packageRules` (tuna-os/tunaOS#1612, tuna-os/tunaOS#1636).
The self-test pins that `default.json` does automerge majors.

`scripts/check-renovate-automerge-policy.py` and
`project-starter/scripts/check-renovate-automerge-policy.py` are byte-identical
copies. `scripts/test-renovate-automerge-policy.py` asserts that, so a
divergence fails the `Policy checker self-test` step rather than going
unnoticed.

`renovate-policy-check.yml` lists both copies in its `paths:` filter (#189),
so editing either one runs that assertion. The same contract covers all three
`project-starter/scripts/` checkers; `docs/SCRIPTS.md` lists where each copy's
sync assertion runs.

For the reusable workflows these checks operate on — what each input does, its
defaults, and how a repo calls one — see [`docs/WORKFLOWS.md`](docs/WORKFLOWS.md).
For the reusable composite actions hosted in `.github/actions/`, see
[`.github/actions/ACTIONS.md`](.github/actions/ACTIONS.md).
For the validation scripts enforcing these policies — purpose, usage, exit codes, and project-starter sync — see [`docs/SCRIPTS.md`](docs/SCRIPTS.md).

## Workflow permissions check

```bash
python3 scripts/check-workflow-permissions.py .github/workflows
```

`workflow-permissions-check.yml` enforces [tuna-os/.github#155](https://github.com/tuna-os/.github/issues/155): every workflow must declare a top-level `permissions:` block. A workflow with none inherits the repository's configured default token scope, which is almost always broader than the jobs actually need. The check is dependency-free — it parses only top-level mapping keys and their indentation, so it runs on the ubuntu runner without a `pip install`.

`scripts/check-workflow-permissions.py` and `project-starter/scripts/check-workflow-permissions.py` are byte-identical copies. `scripts/test_check_workflow_permissions.py` asserts that. Its runner, `script-self-tests.yml`, lists both `scripts/**` and `project-starter/scripts/**`, so an edit to either copy runs it.

`publish-flatpak.yml` was a workflow that lacked the block; it takes `contents: write` (checkout + `gh release upload`) and `packages: write` (GHCR push + index update).

## Pull request path filters

```bash
python3 scripts/check-workflow-path-filters.py .github/workflows --exceptions .github/path-filter-exceptions.txt
```

[#412](https://github.com/tuna-os/.github/issues/412): a check runs on every pull request. A `paths:` filter under `pull_request:` is a hand-kept list of the check's inputs, and a pull request that changes an input it misses passes the check by not running it. A workflow may keep such a filter only when `.github/path-filter-exceptions.txt` names it with a reason. The checker also fails on a stale entry. It has no YAML parser, so it fails on an `on:` block it cannot read (a trigger aliased to an anchor, a flow mapping split over lines, indented top-level keys) and does not count that block as "no filter" ([#419](https://github.com/tuna-os/.github/issues/419)). `project-starter/scripts/` holds a byte-identical copy, and `project-starter/.github/path-filter-exceptions.txt` is the starter's list.

## `.claude/skills/hive-contribute/`

A skill that works the hive's ready-work queue **without registering a relay**,
because every route under `/api/contribute` is an unconditional public path in
the hive's own `isPublicPath`. It holds no task lease, so it does soft
deconfliction only — treat a race as possible on every run. It lives here so
any agent with this org checked out picks it up.

## Working alongside Hive

This section is the canonical copy for tuna-os. AGENTS.md does not
propagate from this org-defaults repo into other repositories, so each
Hive-connected repo carries a short copy of these rules in its own
AGENTS.md, referencing this section. Edit here first, then update the
per-repo copies.

This repository is worked by Hive, an automated agent fleet. Hive claims
issues labelled `stage/010-actionable` + `approved-direction`, implements
them, and lands PRs through its own pipeline (stage labels track progress:
020 claimed → 030 PR in progress → 040 covered by PR → … → merge queue).
If you are an agent that is not Hive — a Claude Code / Codex / Copilot
session, or a human directing one — your job is to feed and unblock that
pipeline, not to run a parallel one. Parallel PR waves claim the issues
Hive would have worked, flood the shared CI queue Hive needs, and leave
Hive with nothing available to take.

- **Don't claim Hive's pool.** Do not implement an issue carrying
  `stage/010-actionable` + `approved-direction`, and do not open a PR that
  covers one, unless James explicitly directs you to. Skip anything with a
  live `hive:claim` comment, `stage/020-claimed`, or
  `stage/030-pr-in-progress` — Hive is already on it.
- **Shape issues instead of writing PRs.** The highest-value work for a
  non-Hive agent is a Hive-ready issue: problem, evidence (file paths,
  logs, links), scope boundaries, and an acceptance checklist an agent can
  verify without asking questions. Record decisions in the issue body —
  an unrecorded decision is a stalled issue.
- **Never approve your own work.** `approved-direction` is a human signal;
  it releases Hive to implement. Do not add it (or `stage/010-actionable`
  as a promotion) to issues you filed. File the issue well-shaped and let
  a human promote it, unless James has told you to promote it.
- **A PR that covers an issue locks Hive out of it.** While your PR is
  open, the issue sits at `stage/040-covered-by-pr` and Hive cannot take
  it — even if your PR is red, conflicting, or abandoned. If you open a
  PR, you own landing it promptly. If you can't, close it and release the
  issue back to the pool; a closed PR with a pointer comment costs Hive
  nothing, a stale open PR costs it the whole issue.
- **Resolve review threads promptly.** Required conversation resolution
  blocks merges — including Hive's green PRs. If you opened a thread,
  resolve it when addressed; if you are reviewing, don't leave threads
  dangling on work you are not actively shepherding.
- **Be CI-light.** CI capacity is shared and is the fleet's bottleneck.
  Never re-run a full suite to check whether it is green — read job
  conclusions first; a cancelled job is not a failed job. Don't update
  branches or push no-op commits that fan out duplicate workflow runs.
  Batch related changes so one CI run covers them; consolidate rather
  than opening many small PRs against the same code.
- **Label honestly.** Epics and decision gates are not implementable work:
  keep them out of the actionable pool (`epic` is never-claim;
  `stage/045-needs-decision` parks an issue for a maintainer ruling).
  Don't strip Hive's `stage/*`, `agent/*`, or `hive/*` labels to make
  room for your own work.
- **Security-sensitive work stays human-gated.** Auth, crypto,
  canonicalisation, account-recovery, and sec-check findings: shape the
  issue, flag the risk, and stop. No auto-merge, no implementation PR
  without explicit human direction.

### Feeding hive-lite (reef / school spokes)

hive-lite is the single-binary factory now working tuna-os (full protocol:
tuna-os/hive#381). Its governor feeds on **`hive-lite/actionable`**;
intake triage promotes to `stage/010-actionable`. Until that seam is
unified, a promoted issue carries **both** labels, plus
`approved-direction` (human-only, as above) and `hive-pause/reef` or
`hive-pause/school` for its spoke. Claims and stages live in hive-lite's
SQLite, not on the forge — absence of claim labels does not mean unclaimed;
check for an open `hive-lite/*` PR before touching an issue.

- **Shape the unit hive-lite can incorporate:** one bounded repo-local
  change, checkable evidence (file:line / commit / PR / check links —
  host or service claims escalate), a "Done when" a reviewer can verify
  naming the test or command, scope/out-of-scope, dependencies. No
  workflow-file edits (deny path), secrets, hardware, or publish steps in
  an actionable unit; split those out. Slice big work: partial PRs
  (`Refs #N`) auto-start the next part.
- **Pace the funnel:** admission is capped (3 open PRs, 5 queued per
  repo). Keep at most 5 unstarted actionable issues per repo; hold the
  rest shaped-but-unpromoted. Dedupe open and closed before filing;
  automated filers use a body marker, comment on repeat, auto-close on
  success.
- **Red CI is hive-lite's.** Fix rounds, conflicts, and decider rulings
  are its pipeline. Do not rerun, dig into, or push to its PR branches;
  add evidence as an issue comment if you have it, and report outcomes.
  `hive-lite/needs-human` means frozen for a person: a maintainer comment
  is the answer, removing the label is the retry signal — do neither
  without new evidence or James's word.
