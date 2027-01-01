# 0001: Audit of Renovate PRs held for hand review

Date: 2027-01-01. This is a snapshot of the public PRs and repo configs on that
day, for the "review by hand" list in
[#558](https://github.com/tuna-os/.github/issues/558). It is not kept current.

## Findings

| PR | Update | Why it was held |
|---|---|---|
| [fisherman#558](https://github.com/tuna-os/fisherman/pull/558) | Grouped non-major: debian-bootc digest, golangci-lint minor, goreleaser patch, zizmor-action minor | "Disabled by config". Repo-local, see below. |
| [fisherman#582](https://github.com/tuna-os/fisherman/pull/582) | golangci-lint-action v9 to v10 (major) | "Disabled by config". Repo-local, see below. |
| [proton-unofficial-sdk#93](https://github.com/tuna-os/proton-unofficial-sdk/pull/93) | Grouped non-major, including a ProtonMail/gluon digest | "Disabled by config". The hold on `github.com/ProtonMail/**` is intentional; grouping the held member with the rest is the repo-local blocker. |
| [bst-ci#194](https://github.com/tuna-os/bst-ci/pull/194) | Ubuntu runner 24.04 to 26.04 (major) | "Disabled because a matching PR was automerged previously". Renovate's own guard, not a config rule. |
| [corral#972](https://github.com/tuna-os/corral/pull/972) | The same runner major, on the VDI job in `ci.yml` | Same message as bst-ci#194. **Must stay held**: a comment on the changed line says not to use 26.04, because `bootc install` fails there for some images. |
| [tunaOS#6147](https://github.com/tuna-os/tunaOS/pull/6147) | rustup 1.29.3 to 1.29.4 | "Disabled by config". Intentional: the download is paired with a hand-pinned sha256, and a person merges it after checking the checksum proof. |

- fisherman's `renovate.json` does not extend the shared preset (only
  `config:recommended` and the throttle preset). It sets `automerge: false` at
  the top level and re-enables only patch, pin, pinDigest and digest.
- proton-unofficial-sdk extends the shared preset and adds its own hold.
- bst-ci only extends the shared preset.
- tunaOS already gives its held packages separate groups, so that a held member
  does not hold a whole grouped PR.

## Decision

Make one shared change: the registry image digest rule in `default.json`, which
is held for hand review, gets its own group (`registry image digests`). Before,
`throttle.json` put these digests in `all non-major dependencies`, and one held
member turned automerge off for the whole grouped PR.

The hold and the group also cover the `dockerfile` and `github-actions` copies
of those references (`Containerfile*` base images, and workflow `container:` and
service images). Renovate's built-in managers read them as well as the custom
regex manager. Without the hold, the built-in copy would stay in the non-major
group and automerge the digest that is held for review, and a second PR would
edit the same line. Digests in files the custom manager does not read, such as a
`Dockerfile`, are not newly held.

- This does **not** unblock any of the six PRs. It removes the same failure mode
  for the shared preset's own held rule.
- Other updates that were grouped with a held registry digest now automerge once
  checks pass.
- A repo rule that sets its own `groupName` or `automerge` still takes
  precedence.
- No shared automerge is widened for majors or for intentional holds.

## Left out

A shared hold on runner-image majors was considered and left out of this change
(tunaOS already disables them locally). The failing checks, merge conflicts and
setup PRs listed in #558 are out of scope. The issue is a live list and stays
open.
