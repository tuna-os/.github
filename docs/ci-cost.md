# CI cost: what reduces jobs, and what only moves them

All tuna-os repositories share one pool of GitHub-hosted runner concurrency.
When one repository queues 71 runs (tuna-desktop, 2026-12-09), every other
repository waits. This page records what the org spends and which changes
actually reduce runs and jobs. It also gives the rules that new workflows
follow.

Measured: the 7 days to 2026-12-09, all 59 repositories pushed in the last 30
days, from the Actions API. Each workflow and event pair was sampled at 3 to 5
runs (40 for tuna-desktop's `ci` on pull requests). "Runner-minutes" means
job wall time, summed and rounded up per job. Public repositories do not pay
for hosted minutes, but each minute holds one slot of the shared pool.
tuna-os/hive is not included.

## Where it goes

Org total: **30,500 runs, 64,500 jobs and 444,000 runner-minutes a week.**
By event: pull_request 264,000 (60%), push 71,000, workflow_dispatch 58,000,
schedule 34,000, merge_group 8,000, and workflow_run 8,000.

| Repository | Runs | Jobs | Runner-min | PR | Push | Merge group | Schedule | Dispatch |
|---|---|---|---|---|---|---|---|---|
| tunaOS | 10,076 | 18,200 | 127,500 | 89,100 | 16,100 | 5,400 | 60 | 10,000 |
| tuna-desktop | 3,286 | 10,300 | 102,900 | 88,800 | 7,000 | 2,900 | 3,500 | 800 |
| gtk-office-suite | 3,747 | 8,100 | 48,900 | 27,200 | 10,900 | — | 3,800 | 7,100 |
| tunaos-packages | 1,286 | 3,500 | 46,000 | 11,600 | 15,600 | — | 12,200 | 6,600 |
| media-writer | 2,321 | 5,200 | 24,300 | 9,000 | 5,100 | — | 4,300 | 5,600 |
| ohio | 381 | 1,200 | 20,100 | 2,000 | 400 | — | 1,700 | 15,300 |
| compass | 1,170 | 3,000 | 14,200 | 11,300 | 1,600 | — | 700 | 600 |
| brussels | 536 | 1,500 | 13,500 | 3,500 | 400 | — | 3,400 | 6,000 |
| spindle | 848 | 1,900 | 13,200 | 7,200 | 4,700 | — | 1,300 | 0 |
| tromso | 411 | 1,000 | 8,700 | 2,400 | 400 | — | 1,000 | 4,900 |

Only tunaOS and tuna-desktop have a merge queue. Every pull request workflow
in these ten repositories has `concurrency` with `cancel-in-progress`, except
`actions-security.yml` (compass, brussels), `validate.yml` and `codeql.yml`
(ohio), `catalog.yml` (media-writer), `proto-installer-upstream.yml` (tromso)
and `alma-candidate-resume-ci.yml` (tunaos-packages).

## Four facts that decide every estimate

1. **The merge queue builds once per entry, not once per group.** Each queued
   pull request gets its own `merge_group` ref (main + the entries ahead of it)
   and its own CI run. The merge limits ("maximum/minimum pull requests to merge")
   only decide how many green entries merge in one push to main. GitHub's own
   docs: "Merge limits do not combine `merge_group` builds." If an entry fails,
   the entries behind it build again.
2. **Stacked pull requests run CI on every layer.** Each layer gets
   `pull_request` events as if it targets the stack base. A push to a lower
   layer rebases every layer above it, and each of those layers runs again. In
   the merge queue, each layer is a separate entry and gets its own build.
3. **A job skipped by its `if:` reports Skipped, and Skipped satisfies a
   required check.** A skipped *matrix* job reports under its unexpanded name, so
   require one aggregate gate job instead of the jobs themselves.
4. **No `paths:` filter on pull request triggers** unless it is listed in
   `.github/path-filter-exceptions.txt` (#412). A filtered workflow does not
   report on the heads that it skips. Make the skip decision inside the
   workflow instead. Push triggers can use `paths-ignore`.

## The levers, ranked

"Reduces" means fewer jobs or minutes for the same changes. "Moves" means the
same work runs at a different time or on a different event.

| # | Lever | Effect | Measured / estimated saving |
|---|---|---|---|
| a | Fast lane on `pull_request`, heavy lanes once in `merge_group` | **Reduces** when PRs are pushed more than once. tuna-desktop PRs are pushed ~4 times, and half of the PR `ci` runs are cancelled after ~95 runner-min | tuna-desktop: **~40,000 runner-min and ~2,000 jobs/week** (tuna-os/tuna-desktop#1714, opt-in). tunaOS: the PR image builds (`tuna-pr-images` 38,700 + `build-icefish` 37,100 runner-min, ~2.5 runs per branch) could save ~45,000, but a 2–3 h image build in the queue is an owner decision |
| — | Stop voluntary base refreshes ("Merge main into …") on merge-queue repos | **Reduces.** Strict "up to date" is off and the queue re-tests against main | tuna-desktop: 44% of PR `ci` runs (51% of wall time) are on refresh heads. Of the 93 clean refreshes, 48 cancelled a run that was in progress |
| — | Refresh-only head skip (hive's `ci-refresh-only-heads.md`) | Reduces, but only a little: the previous head must have passed, and it seldom had (48 cancelled, 28 failed of 93) | tuna-desktop `ci`: 12 of 673 runs (~1,400 runner-min). tunaOS required workflows: ~5% of runs, which are already cheap. Not worth a 180-line detector yet |
| d | `cancel-in-progress` for superseded runs on main | Reduces, partly: a cancelled run has already used part of its time | Upper bound ~8,000 runner-min/week org-wide. gtk-office-suite render-parity: ~1,400 (tuna-os/gtk-office-suite#2818). Never use it on publish, deploy or schedule groups |
| f | `paths-ignore` on push for bot commits that change only generated data | Reduces | docs: 99 of 152 main pushes only update `static/flatpak/index/`. **~1,200 jobs/week** (tuna-os/docs#929) |
| — | Label events: skip the job unless the label matters | Reduces jobs (minutes are small) | Ratchet runs ~140 more times a week than `ci` in tuna-desktop and in gtk-office-suite. compass, corral and spindle have the same gap |
| g | Fewer schedules | Reduces | Schedules are 34,000 runner-min (8%). The largest is tunaos-packages' nightly factory (7 × 1,710 runner-min). Hourly jobs are all small (≤1 min) |
| b | Merge-queue batching (raise the minimum group size, add a wait time) | **Does not reduce queue builds.** Reduces only pushes to main, and only helps when the push to main runs CI | tuna-desktop: 120 entries → 87 pushes now. With a minimum of 3 and a 30 min wait, ~40 pushes, so ~3,000 runner-min and ~230 jobs/week fewer full main runs. A larger build concurrency adds rebuilds when an entry fails |
| c | Native stacks, heavy jobs on the top layer only | Reduces only when work that would otherwise be N separate PRs is stacked. **By default, stacks add CI** (fact 2) | ~0 today: 9 stacked PRs in a week across the org. tuna-desktop's lower layers already skip proof lanes but still run `check` (~13 min) |
| e | Drop push-to-branch double triggers | Reduces | ~110 jobs/week (compass `nix-support.yml` runs on every branch push; blueshell `nix.yml`/`test.yml`). Every large repository already uses `push: branches: [main]` |
| h | Carrier / aggregate PRs | Moves work. Use them only to repair a red main with several dependent fixes | — |

Workflow-dispatch fan-out (58,000 runner-min) is not a trigger problem. It
comes from agents and humans: ohio `build-ohio.yml` 38 × 383 min,
brussels/tromso multirunner builds 26 runs, tunaOS `live-overlay.yml` 396
dispatches. Agents must not re-dispatch a build that is still running.

## Rules for workflows

1. Every `pull_request` workflow has a `concurrency` group keyed on the pull
   request number, with `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`.
2. A workflow that triggers on `labeled`/`unlabeled` skips its job unless the
   label matters, and gives other-label runs their own group (see
   tunaOS `ratchet.yml`).
3. A heavy job (more than ~15 runner-min) runs once per change, not once per
   push. On a repository with a merge queue, it runs in `merge_group` (or on
   the top layer of a stack), and the PR runs a fast lane. The push to main
   is the backstop.
4. Decide skips inside the workflow (a plan job and an aggregate gate), never with PR
   `paths:` filters. Push triggers may use `paths-ignore` for generated data.
5. Main-push groups cancel superseded runs, except for publish, deploy and
   baseline workflows. Schedules and dispatches get their own groups.
6. A schedule runs at most daily unless the job takes under a minute.
7. On merge-queue repositories, agents do not merge main into a pull request
   unless the pull request conflicts or needs a fix that has landed on main.
8. Jobs that do not need to run on a draft skip it with
   `if: github.event_name != 'pull_request' || !github.event.pull_request.draft`,
   and the `pull_request` trigger lists `ready_for_review`.
9. When several workflows run on every pull request, use one entry workflow
   (`pr.yml`) that runs the shared
   [`reusable-pr-changes.yml`](WORKFLOWS.md#reusable-pr-changesyml) once and
   calls the others as `workflow_call` jobs. Keep required check contexts as
   jobs in the entry workflow.

## Snippet: heavy jobs only on the top of a stack or in the merge group

Copy this into a repository's CI workflow. Make `gate` the only required
check. Set the repository variable `CI_HEAVY_AT` to `merge_group` to move heavy
jobs into the queue. Use this setting only on a repository with a merge queue,
because the push to main is then the only run before release.

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
  merge_group:
  push:
    branches: [main]

concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

permissions:
  contents: read

jobs:
  plan:
    runs-on: ubuntu-slim
    timeout-minutes: 5
    outputs:
      heavy: ${{ steps.plan.outputs.heavy }}
    steps:
      - id: plan
        env:
          EVENT: ${{ github.event_name }}
          # The event's draft flag is from when the event fired; tuna-desktop
          # re-reads it with `gh api` when it says true.
          DRAFT: ${{ github.event.pull_request.draft }}
          # Set only for a pull request in a GitHub stack.
          STACK_POSITION: ${{ github.event.pull_request.stack.position }}
          STACK_SIZE: ${{ github.event.pull_request.stack.size }}
          HEAVY_AT: ${{ vars.CI_HEAVY_AT }}
        run: |
          heavy=true why="$EVENT: heavy jobs run"
          if [ "$EVENT" = pull_request ]; then
            if [ "$DRAFT" = true ]; then
              heavy=false why="draft pull request"
            elif [ -n "$STACK_SIZE" ] && [ "$STACK_POSITION" -lt "$STACK_SIZE" ]; then
              heavy=false why="stack layer $STACK_POSITION of $STACK_SIZE: the top layer runs them"
            elif [ "$HEAVY_AT" = merge_group ]; then
              heavy=false why="heavy jobs run in the merge group"
            fi
          fi
          echo "heavy=$heavy" >> "$GITHUB_OUTPUT"
          echo "plan: $why" >> "$GITHUB_STEP_SUMMARY"

  fast:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@<sha>
        with:
          persist-credentials: false
      - run: just check  # lint + unit tests

  heavy:
    needs: plan
    if: needs.plan.outputs.heavy == 'true'
    runs-on: ubuntu-24.04
    timeout-minutes: 90
    steps:
      - uses: actions/checkout@<sha>
        with:
          persist-credentials: false
      - run: just e2e

  # The one required check. Skipped jobs count as passed; a failed or
  # cancelled one fails the gate.
  gate:
    if: ${{ !cancelled() }}
    needs: [plan, fast, heavy]
    runs-on: ubuntu-slim
    timeout-minutes: 5
    steps:
      - env:
          RESULTS: ${{ toJSON(needs) }}
        run: jq -e 'all(.[]; .result == "success" or .result == "skipped")' <<<"$RESULTS"
```

Why the top layer: it contains every change below it, and its required checks
are evaluated against the stack base. A lower layer that skips heavy jobs
still reports `gate`. When it merges, it gets a full merge group of its own.

## Merge-queue settings in use

| Repository | Build concurrency | Merge min / max | Wait | Strategy |
|---|---|---|---|---|
| tuna-desktop | 4 | 1 / 10 | 5 min | HEADGREEN, MERGE |
| tunaOS | 5 | 1 / 5 | 5 min | ALLGREEN, MERGE |

Neither ruleset requires branches to be up to date (`strict: false`), so a
base refresh is never needed to merge.
