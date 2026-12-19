# Org-wide ROADMAP inventory

**Last verified**: 2026-11-30 · **Source**: `gh api repos/tuna-os/<repo>/contents/ROADMAP.md?ref=<default_branch>` against every active (non-archived) repository returned by `gh repo list tuna-os --limit 200`, which is currently **40** repositories.

tuna-os/tunaOS#1295 and tuna-os/tunaOS#1361 both found the same problem from different
angles: nobody — human or agent — could see at a glance which repos in the
org actually have a per-repo roadmap, so the canonical `tuna-os/tunaOS/ROADMAP.md`
Community section kept drifting out of sync with reality (most recently:
claiming 9/42 when the real count was 15/37). This file is the
single-source-of-truth inventory that section should be checked against.

**Scope note**: `ubuntu` and `letters` are excluded — both archived
2026-08-12, confirmed via the GitHub API (`archived: true`). Archived repos
take no further planning by definition.

**Scope correction (2026-09-02)**: every table below this line through
2026-08-30 reported a denominator of 37. The real active count was larger:
`spindle`, `blueshell` and `hive` are active, non-archived `tuna-os`
repositories that had no row at all — they were not the `❌`, they were
absent. `spindle` in particular was created 2026-08-26, four days before the
last verification pass, and is now the highest-velocity repository in the org
(266 commits and 227 merged PRs in its first seven days). The denominator is a
scope problem, not a coverage problem: a table that only re-checks the repos it
already lists cannot notice a repository being created. See
`tuna-os/.github#52`.

## Coverage: 36 / 48 active repos

Roadmap coverage grew from 16/37 on August 14 to 36/37 on August 30 against the
scope known at the time; re-measured against the full active set on September 2
it is **36 / 40**. The four repositories without a roadmap:

- `kde-build-meta` — documented as superseded by `tromso`; its open retirement
  tracker (`tuna-os/kde-build-meta#19`) is the appropriate lifecycle decision
  instead of creating a roadmap for inactive work.
- `spindle` — a Matrix homeserver, and the first network-facing multi-tenant
  server software in the org. A roadmap is proposed in
  `tuna-os/spindle` (branch `strategy/spindle-roadmap`); this row flips once it
  merges.
- `blueshell` — active, default branch `ptyxis-port`, not `main`.
- `hive` — active, default branch `v4`, not `main`.

| Repo | Default branch | ROADMAP.md? |
|---|---|---|
| .github | main | ✅ |
| Tavern | main | ✅ |
| athens | bst | ❌ |
| bluefin-cli | main | ✅ |
| blueshell | ptyxis-port | ✅ |
| bootc-migrate | main | ✅ |
| bootsahi | main | ✅ |
| branding | main | ✅ |
| brussels | main | ✅ |
| bst-ci | main | ✅ |
| ccleft | main | ❌ |
| changelog-action | master | ✅ |
| compass | main | ✅ |
| corral | main | ✅ |
| docs | main | ✅ |
| dualcut | main | ✅ |
| flatpak-index | main | ✅ |
| flatpark | main | ❌ |
| gnome-hive-monitor | main | ✅ |
| gtk-office-suite | main | ✅ |
| hive | v4 | ✅ |
| hive-operator | main | ❌ |
| homebrew-tap | main | ✅ |
| iced | master | ✅ |
| installer | dev | ✅ |
| iso-builder | main | ✅ |
| libcosmic | master | ❌ |
| lifafa | main | ❌ |
| mandelbrot | main | ✅ |
| mariner | master | ✅ |
| media-writer | main | ❌ |
| proton-unofficial-sdk | main | ❌ |
| protota | main | ✅ |
| quickcast | main | ✅ |
| rdocx | main | ❌ |
| remora | main | ✅ |
| rust-atomicwrites | master | ❌ |
| scoop-bucket | main | ✅ |
| spindle | main | ✅ |
| tacklebox | main | ✅ |
| tromso | main | ✅ |
| tuna-desktop | main | ✅ |
| tuna-mail | main | ❌ |
| tuna-system | main | ✅ |
| tunaOS | main | ✅ |
| tunaos-packages | main | ✅ |
| tuta-unofficial-sdk | main | ❌ |
| wootc | main | ✅ |

## A note on "ROADMAP.md exists" vs. reachable

Presence alone isn't enough — `tuna-os/bootc-installer` had a `ROADMAP.md`
for two days that this exact inventory method would have missed, because it
was merged to `main` while the repo's actual default branch is `dev` (82
commits ahead). This table checks `ref=<default_branch>` explicitly, not a
hardcoded `main`, specifically to avoid repeating that miss — several repos
above (`bootc-installer`, `fisherman`, `changelog-action`, `kde-build-meta`,
`mariner`, `blueshell`, `hive`) don't default to `main`.

## A note on "every repo is listed" vs. every repo

There is a second failure mode above the first, and the September 2 pass hit
it: a row can be wrong, but a *missing row* is silent. Three active repos were
outside this table for as long as they had existed, so nothing in the inventory
— not the count, not the `❌` list, not the `tuna-os/tunaOS/ROADMAP.md` Community
section that checks against it — could report them. Re-running the block below
starts from `gh repo list`, not from the rows already here, precisely so that
repository creation is picked up rather than only roadmap absence. Refresh the
scope, not just the answers.

## Regenerating this table

This table is kept fresh by an automated workflow, not a manual pass. The
`roadmap-index-automation` workflow in `.github/workflows/` runs
`scripts/roadmap-index.py --write` on a weekly schedule and opens a pull
request whenever the regenerated table differs from this file. It is the
implementation of the "proposed next step" from the September 2 pass
(tuna-os/tunaOS#1295).

To run it by hand:

```bash
# Verify the committed table matches live data (exit 1 if stale):
python3 scripts/roadmap-index.py --check

# Or rewrite this file in place with the current live state:
python3 scripts/roadmap-index.py --write
```

The script derives its scope from `gh repo list tuna-os --limit 200` (every
active, non-archived repo — so a newly created repository is noticed, not just
a roadmap missing from an existing one), then for each repo reads
`gh api repos/tuna-os/<repo>/contents/ROADMAP.md?ref=<default_branch>` against
the repo's *default* branch (never a hardcoded `main`). It replaces the
`## Coverage:` heading, the "Last verified" date, the table body, and the
generated status section, leaving the surrounding prose untouched.

## Status findings

The same weekly pass runs the report-only status check accepted on
tuna-os/remora#219. It reads each available roadmap and reports three kinds of
drift: a table row whose same-repository `#N` issue state contradicts the row
status (a closed issue on a row that is not complete, or an open issue on a row
marked complete), a `Current Quarter` heading that names a quarter that has
ended, and a `Last updated` date more than 90 days old. Findings are written to
the job summary and to the generated section below; they never fail a workflow.
Prose claims such as publisher paths or latest-release names are out of scope.
The checks live in `scripts/roadmap-index.py` and are pinned by
`scripts/test-roadmap-index.py`.

The roadmap check keys off `gh api`'s exit status rather than parsing its
stdout — on a 404 `gh api` prints the raw JSON error body to stdout *past* a
`--jq` filter, so testing the captured string yields false "has a roadmap"
positives. `has_roadmap()` in the script checks the exit code instead.

<!-- BEGIN GENERATED ROADMAP STATUS -->
## Status findings (report-only)

Report-only checks accepted on tuna-os/remora#219 (tuna-os/.github#421). Findings never fail a workflow.

- **.github** (issue-state): `Complete adoption of the canonical Flatpak index action and retire the interi...` cites #128 but the issue is closed while the row status is not complete: In progress — `Tavern`, `dualcut`, `mandelbrot`, `gtk-office-suite`, `bootc-installer`, and `mariner` are on shared t...
- **.github** (issue-state): `Complete adoption of the canonical Flatpak index action and retire the interi...` cites #37 but the issue is closed while the row status is not complete: In progress — `Tavern`, `dualcut`, `mandelbrot`, `gtk-office-suite`, `bootc-installer`, and `mariner` are on shared t...
- **.github** (issue-state): `Give inherited planning artifacts a named human owner: remove automation byli...` cites #54 but the issue is closed while the row status is not complete: In progress — starter template and this repo's `ROADMAP.md` fixed (merged #55); cross-repo sweep across the remaining...
- **bootc-migrate** (issue-state): `Package-host rollback artifacts (`package_rollback`, `bootc-rebase undo`)` cites #374 but the issue is open while the row is marked complete: implemented as a reusable snapshot/stage/undo core; rollback wiring into `Strategy::PackageInstall` remains separate
- **bootc-migrate** (issue-state): `package → ostree (`Strategy::PackageInstall`)` cites #374 but the issue is open while the row is marked complete: implemented on the shared alongside-install engine: `/` is bound at `/target` with `rslave`, root-mount kargs are ret...
- **bootc-migrate** (issue-state): `package → ostree (`Strategy::PackageInstall`)` cites #378 but the issue is open while the row is marked complete: implemented on the shared alongside-install engine: `/` is bound at `/target` with `rslave`, root-mount kargs are ret...
- **branding** (issue-state): `First tagged release + consumer contract doc` cites #7 but the issue is closed while the row status is not complete: ⏸ Carried forward — no tag, release, or consumer pin
- **brussels** (issue-state): `Install validation` cites #135 but the issue is closed while the row status is not complete: In progress — manually dispatched plain and LUKS checks passed on 2026-11-13 (8a8c8b1); latest scheduled checks faile...
- **changelog-action** (current-quarter): `Current Quarter (2026 Q3)` names a quarter that ended on 2026-09-30
- **changelog-action** (last-updated): `Last updated` is 2026-08-29, 106 days before 2026-12-13 (more than 90 days)
- **docs** (issue-state): `Historical banners & lifecycle tagging for archived repos` cites #270 but the issue is closed while the row status is not complete: 🟡 In progress
- **docs** (issue-state): `Historical banners & lifecycle tagging for archived repos` cites #406 but the issue is closed while the row status is not complete: 🟡 In progress
- **docs** (issue-state): `Historical banners and lifecycle status markers on archived repo pages` cites #270 but the issue is closed while the row status is not complete: 🟡 In progress
- **docs** (issue-state): `Historical banners and lifecycle status markers on archived repo pages` cites #406 but the issue is closed while the row status is not complete: 🟡 In progress
- **docs** (issue-state): `Variant pages track ROADMAP status (tunaos.org/wiki ↔ TunaOS ROADMAP)` cites #417 but the issue is closed while the row status is not complete: ⬜ Unowned (see #417)
- **installer** (issue-state): `Per-frontend `ROADMAP.md` files under `frontends/` still describe standalone ...` cites #112 but the issue is closed while the row status is not complete: ⬜ Not started
- **installer** (issue-state): `Publish KDE, COSMIC, Niri and XFCE under `tuna-os/bootc-installer` and retire...` cites #158 but the issue is closed while the row status is not complete: 🔴 Open
- **mandelbrot** (current-quarter): `Current Quarter (2026 Q3)` names a quarter that ended on 2026-09-30
- **mandelbrot** (issue-state): `First GitHub Release with binaries + checksums; decide release cadence` cites #73 but the issue is closed while the row status is not complete: ⬜ Not started
- **mandelbrot** (issue-state): `First Releases-page artifact (tag + binaries + checksums)` cites #73 but the issue is closed while the row status is not complete: ⬜ Not started
- **mandelbrot** (issue-state): `Fork identity decision (rename vs. upstream-following)` cites #60 but the issue is closed while the row status is not complete: ⬜ Not started
- **mandelbrot** (issue-state): `Green MatrixRTC e2e nightly` cites #66 but the issue is closed while the row status is not complete: ⬜ Not started
- **mandelbrot** (issue-state): `Release cadence aligned with org (weekly/monthly tagged builds)` cites #73 but the issue is closed while the row status is not complete: ⬜ Not started
- **mandelbrot** (issue-state): `Resolve fork identity — crate still `fractal` 14.1.0 upstream authors` cites #60 but the issue is closed while the row status is not complete: 🟡 Open
- **mandelbrot** (last-updated): `Last updated` is 2026-08-29, 106 days before 2026-12-13 (more than 90 days)
- **protota** (issue-state): `Broadway Reference Capture — red on scheduled runs (10 of 11 native apps)` cites #255 but the issue is closed while the row status is not complete: 🔴 Open — CI blocker (continues in #568)
- **protota** (issue-state): `Broadway Reference Capture — red on scheduled runs (10 of 11 native apps)` cites #472 but the issue is closed while the row status is not complete: 🔴 Open — CI blocker (continues in #568)
- **remora** (issue-state): `Build-verified support for a second package-manager family (APT focus), resol...` cites #56 but the issue is closed while the row status is not complete: ⬜ Not started
- **remora** (issue-state): `Implement Phase 1 provider decoupling & sysext output generation` cites #91 but the issue is closed while the row status is not complete: ⬜ Not started — #91 tracked only the roadmap entry
- **remora** (issue-state): `Second package-manager family carried to full support (resolver + build-verif...` cites #56 but the issue is closed while the row status is not complete: ⬜ Not started — needs maintainer sequencing
- **scoop-bucket** (issue-state): `Make release drift visible` cites #14 but the issue is closed while the row status is not complete: Open: the publish run fails when `main` lags a release by more than 24 hours (#116); runs 47422011915 and 47495147511...
- **scoop-bucket** (issue-state): `Publish the first `bluefin-cli` manifest` cites #14 but the issue is closed while the row status is not complete: Open: the newest `publish/bluefin-cli-<version>` PR waits for review; #127 and #132 were superseded before a merge
- **scoop-bucket** (issue-state): `Verify the user journey` cites #14 but the issue is closed while the row status is not complete: Open
- **tunaOS** (issue-state): `**Apple Silicon (Asahi Linux) support**` cites #776 but the issue is closed while the row status is not complete: 🟡 In progress (Bonito & Grouper 36/36 verified #776; D0–D4 installer track active)
- **tunaOS** (issue-state): `**Apple Silicon (Asahi Linux) support**` cites #781 but the issue is closed while the row status is not complete: 🟡 In progress (Bonito & Grouper 36/36 verified #776; D0–D4 installer track active)
- **tunaOS** (issue-state): `**External contributor onboarding / Hacktoberfest 2026**` cites #1331 but the issue is closed while the row status is not complete: 🟡 In progress — **09-02 live census: 6 contributable GFI org-wide (tunaos 3, docs 2, spindle 1), below the threshold ...
- **tunaOS** (issue-state): `**External contributor onboarding / Hacktoberfest 2026**` cites #1531 but the issue is closed while the row status is not complete: 🟡 In progress — **09-02 live census: 6 contributable GFI org-wide (tunaos 3, docs 2, spindle 1), below the threshold ...
- **tunaOS** (issue-state): `**External contributor onboarding / Hacktoberfest 2026**` cites #1537 but the issue is closed while the row status is not complete: 🟡 In progress — **09-02 live census: 6 contributable GFI org-wide (tunaos 3, docs 2, spindle 1), below the threshold ...
- **tunaOS** (issue-state): `**External contributor onboarding / Hacktoberfest 2026**` cites #1780 but the issue is closed while the row status is not complete: 🟡 In progress — **09-02 live census: 6 contributable GFI org-wide (tunaos 3, docs 2, spindle 1), below the threshold ...
- **tunaOS** (issue-state): `**External contributor onboarding / Hacktoberfest 2026**` cites #2304 but the issue is closed while the row status is not complete: 🟡 In progress — **09-02 live census: 6 contributable GFI org-wide (tunaos 3, docs 2, spindle 1), below the threshold ...
- **tunaOS** (issue-state): `**User-proven ISO installs roadmap**` cites #577 but the issue is closed while the row status is not complete: 🟡 In progress (Phase 1 baseline dispatched #761; GUI gate #577)
- **tunaOS** (issue-state): `**User-proven ISO installs roadmap**` cites #763 but the issue is closed while the row status is not complete: 🟡 In progress (Phase 1 baseline dispatched #761; GUI gate #577)
- **tunaOS** (issue-state): `Weekly boot report as build gate` cites #989 but the issue is closed while the row status is not complete: 🟡 In progress
- **tunaos-packages** (current-quarter): `Current Quarter (2026 Q3) — "Expand"` names a quarter that ended on 2026-09-30
- **tunaos-packages** (issue-state): `Desktop parity: successor tracker for the confirmed `marlin:kde` defect, and ...` cites #133 but the issue is closed while the row status is not complete: 🔴 Open — #133 closed COMPLETED with the ask unmet
- **tunaos-packages** (issue-state): `Desktop parity: successor tracker for the confirmed `marlin:kde` defect, and ...` cites #507 but the issue is closed while the row status is not complete: 🔴 Open — #133 closed COMPLETED with the ask unmet
- **tunaos-packages** (issue-state): `Desktop-completeness parity floor for every published edition` cites #507 but the issue is closed while the row status is not complete: 🔴 Open — measurement retired without a replacement
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #418 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #426 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #483 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #484 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #485 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #486 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #487 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Finish the #430 transition in #488's order — step 3 and step 6's operational ...` cites #488 but the issue is closed while the row status is not complete: 🟡 In progress — steps 1 (#483), 2 (#484), 4 (#487), and 5 (#485) are implemented
- **tunaos-packages** (issue-state): `Hummingbird desktops complete a full run — 6-hour cell ceiling` cites #401 but the issue is closed while the row status is not complete: 🔴 Broken — #406 closed *not planned*, root cause already fixed in #407; the ceiling is the live defect
- **tunaos-packages** (issue-state): `Hummingbird desktops complete a full run — 6-hour cell ceiling` cites #406 but the issue is closed while the row status is not complete: 🔴 Broken — #406 closed *not planned*, root cause already fixed in #407; the ceiling is the live defect
- **tunaos-packages** (issue-state): `Hummingbird desktops complete a full run — 6-hour cell ceiling` cites #412 but the issue is closed while the row status is not complete: 🔴 Broken — #406 closed *not planned*, root cause already fixed in #407; the ceiling is the live defect
- **tunaos-packages** (issue-state): `Hummingbird desktops complete a full run — 6-hour cell ceiling` cites #629 but the issue is closed while the row status is not complete: 🔴 Broken — #406 closed *not planned*, root cause already fixed in #407; the ceiling is the live defect
- **tunaos-packages** (issue-state): `Native queue packages → first-class per-package recipe actions` cites #418 but the issue is closed while the row status is not complete: 🟡 In progress — ledger row 1 done, row 2 still needs version-aware satisfaction, rows 3–5 unstarted
- **tunaos-packages** (issue-state): `Native queue packages → first-class per-package recipe actions` cites #426 but the issue is closed while the row status is not complete: 🟡 In progress — ledger row 1 done, row 2 still needs version-aware satisfaction, rows 3–5 unstarted
- **tunaos-packages** (issue-state): `RFC 011 conversion ledger rows 3–5` cites #418 but the issue is closed while the row status is not complete: ⬜ Not started
- **tunaos-packages** (issue-state): `Retire COPR in favour of GitHub/R2` cites #391 but the issue is closed while the row status is not complete: 🔴 Open — Mock CI still consumes a personal unpinned COPR
- **tunaos-packages** (issue-state): `Retire COPR in favour of GitHub/R2` cites #439 but the issue is closed while the row status is not complete: 🔴 Open — Mock CI still consumes a personal unpinned COPR
- **tunaos-packages** (issue-state): `Retire COPR, including the personal unpinned COPR that Mock CI still depends on` cites #391 but the issue is closed while the row status is not complete: 🔴 Open
- **tunaos-packages** (issue-state): `Retire COPR, including the personal unpinned COPR that Mock CI still depends on` cites #439 but the issue is closed while the row status is not complete: 🔴 Open
- **tunaos-packages** (issue-state): `Served-index correctness on repo.tunaos.org` cites #456 but the issue is closed while the row status is not complete: 🔴 Open — #458 (path decoding) closed 09-02; stale metadata and the ~160 lost package names remain
- **tunaos-packages** (issue-state): `Served-index correctness on repo.tunaos.org` cites #458 but the issue is closed while the row status is not complete: 🔴 Open — #458 (path decoding) closed 09-02; stale metadata and the ~160 lost package names remain
- **tunaos-packages** (issue-state): `Served-index correctness on repo.tunaos.org` cites #519 but the issue is closed while the row status is not complete: 🔴 Open — #458 (path decoding) closed 09-02; stale metadata and the ~160 lost package names remain
- **tunaos-packages** (issue-state): `aarch64 parity: resolve the two packaging decisions behind the red gnome cells` cites #480 but the issue is closed while the row status is not complete: 🟡 In progress
- **tunaos-packages** (last-updated): `Last updated` is 2026-09-02, 102 days before 2026-12-13 (more than 90 days)
<!-- END GENERATED ROADMAP STATUS -->

## Related

- tuna-os/tunaOS#1295 — original coverage-gap finding (5/38 at filing)
- tuna-os/tunaOS#1361 — inventory-drift finding + bootc-installer stranded-branch bug
- tuna-os/.github#52 — scope gap: `spindle`, `blueshell` and `hive` absent from
  the table entirely (37 → 40 denominator correction, 2026-09-02)
- `tuna-os/tunaOS/ROADMAP.md` Community section — should track this table's count
