#!/usr/bin/env python3
"""Pin the boundary enforced by check-renovate-automerge-policy.py.

The checker is a security gate, and its blocked set was narrowed from
{major, minor} to {major} when the fleet moved to automerged minor bumps.
That is exactly the kind of loosening that erodes further by accident, so the
line is pinned here: minor must pass, major must fail, and the scoping rules
that stop a narrow override from cancelling a broad bypass must still hold.

Plain python3, no test framework -- matches how scripts/ is already run in CI.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import pathlib
import re
import sys

_src = pathlib.Path(__file__).with_name("check-renovate-automerge-policy.py")
_spec = importlib.util.spec_from_file_location("policy", _src)
policy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(policy)

CASES: list[tuple[str, dict, bool]] = [
    # (name, config, expect_violation)
    (
        "minor+patch automerge is allowed (the whole point of the change)",
        {
            "packageRules": [
                {
                    "matchUpdateTypes": ["minor", "patch", "pin", "pinDigest", "digest"],
                    "automerge": True,
                }
            ]
        },
        False,
    ),
    (
        "explicit major automerge is still blocked",
        {"packageRules": [{"matchUpdateTypes": ["major"], "automerge": True}]},
        True,
    ),
    (
        "top-level automerge:true is still blocked (covers major)",
        {"automerge": True},
        True,
    ),
    (
        "a rule with no matchUpdateTypes applies to major, so it is blocked",
        {"packageRules": [{"automerge": True}]},
        True,
    ),
    (
        "explicit major:false alongside minor:true is compliant",
        {
            "packageRules": [
                {"matchUpdateTypes": ["minor", "patch"], "automerge": True},
                {"matchUpdateTypes": ["major"], "automerge": False},
            ]
        },
        False,
    ),
    (
        "a package-scoped major automerge is still caught",
        {
            "packageRules": [
                {
                    "matchPackageNames": ["left-pad"],
                    "matchUpdateTypes": ["major"],
                    "automerge": True,
                }
            ]
        },
        True,
    ),
    (
        "a narrow major:false must NOT cancel an earlier broad bypass (protota regression)",
        {
            "packageRules": [
                {"automerge": True},
                {"matchDatasources": ["docker"], "matchUpdateTypes": ["major"], "automerge": False},
            ]
        },
        True,
    ),
    (
        "minor automerge scoped to one package is allowed",
        {
            "packageRules": [
                {
                    "matchPackageNames": ["serde"],
                    "matchUpdateTypes": ["minor"],
                    "automerge": True,
                }
            ]
        },
        False,
    ),
]

# Public registries whose releases the shared preset must not take on the day
# of publication. Renovate reads a release timestamp from each of them.
COOLDOWN_DATASOURCES = ("npm", "pypi", "crate")


def root_file_owners(codeowners: str, name: str) -> list[str]:
    """Owners CODEOWNERS gives a file in the repository root.

    The last matching line wins, as on GitHub. A pattern with a slash after
    its first character names a directory or a deeper path, so it cannot match
    a root file and is skipped.
    """
    owners: list[str] = []
    for line in codeowners.splitlines():
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        pattern = fields[0].removeprefix("/")
        if "/" not in pattern and fnmatch.fnmatchcase(name, pattern):
            owners = fields[1:]
    return owners


OWNER_CASES: list[tuple[str, str, list[str]]] = [
    # (name, CODEOWNERS text, expected owners of default.json)
    ("a root-anchored line names the file", "/default.json @a\n", ["@a"]),
    ("a directory line does not match a root file", "/.github/ @a\npolkit*/ @a\n", []),
    ("other file patterns do not match", "Containerfile* @a\n*.rules @a\n", []),
    ("the last matching line wins", "* @a\n/default.json @b\n", ["@b"]),
    ("a later line with no owner removes the owner", "/default.json @a\ndefault.json\n", []),
    ("a comment is not an owner", "/default.json # @a\n", []),
]


def digest_policy(preset: dict, manager: str, package_file: str) -> tuple:
    """Return (automerge, groupName, groupSlug) for a docker digest update.

    Applies the preset's own packageRules in order, as Renovate does: a later
    matching rule wins. It knows only the matchers those rules use for images.
    """
    update = {
        "matchManagers": manager,
        "matchDatasources": "docker",
        "matchUpdateTypes": "digest",
    }
    result: dict = {}
    for rule in preset.get("packageRules", []):
        matchers = [key for key in rule if key.startswith("match")]
        if all(
            any(glob_match(glob, package_file) for glob in rule[key])
            if key == "matchFileNames"
            else update.get(key) in rule[key]
            for key in matchers
        ):
            result.update(rule)
    return tuple(result.get(key) for key in ("automerge", "groupName", "groupSlug"))


def glob_match(glob: str, path: str) -> bool:
    """Match a path as Renovate does for the globs the preset uses."""
    pattern = "".join(
        {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(part, re.escape(part))
        for part in re.split(r"(\*\*/|\*\*|\*)", glob)
    )
    return re.fullmatch(pattern, path) is not None


def main() -> int:
    failures = []

    repo_root = pathlib.Path(__file__).parents[1]
    starter_checker = repo_root / "project-starter/scripts/check-renovate-automerge-policy.py"
    if _src.read_bytes() != starter_checker.read_bytes():
        failures.append(
            "  - project-starter policy checker differs from the canonical "
            "scripts/check-renovate-automerge-policy.py"
        )

    for name, config, expect_violation in CASES:
        got = policy.check(config)
        if bool(got) != expect_violation:
            failures.append(
                f"  - {name}\n"
                f"      expected {'a violation' if expect_violation else 'no violation'}, "
                f"got {got or 'none'}"
            )

    # The shared preset is the one place major auto-merge is switched on
    # (Dec 17 2026). Pin that, so the switch is moved on purpose, not by a
    # rule reorder: the checker must see majors automerging in default.json.
    import json

    preset = json.loads((repo_root / "default.json").read_text(encoding="utf-8"))
    if not policy.check(preset):
        failures.append(
            "  - default.json (the shared preset) no longer automerges major updates; "
            "change this test if that is intended"
        )

    digest_managers = [
        manager
        for manager in preset.get("customManagers", [])
        if manager.get("customType") == "regex"
        and manager.get("datasourceTemplate") == "docker"
    ]
    if len(digest_managers) != 1:
        failures.append(
            "  - default.json must define one regex custom manager for Docker image digests"
        )
    elif not all(
        required in "\n".join(digest_managers[0].get("matchStrings", []))
        for required in ("depName", "currentDigest")
    ):
        failures.append(
            "  - default.json image digest manager must extract depName and currentDigest"
        )
    else:
        manager = digest_managers[0]
        short_name = "bst2"
        image_digest = "sha256:" + "a" * 64
        matching = []
        for match_string in manager.get("matchStrings", []):
            python_pattern = re.sub(
                r"\(\?<([A-Za-z][A-Za-z0-9_]*)>",
                r"(?P<\1>",
                match_string,
            )
            match = re.search(
                python_pattern,
                f"image: {short_name}@{image_digest}",
                flags=re.MULTILINE,
            )
            if match:
                matching.append(match.groupdict())
        expected_name = "dockerHubLibraryImage"
        if not any(
            captures.get(expected_name) == short_name
            and captures.get("currentDigest") == image_digest
            for captures in matching
        ):
            failures.append(
                "  - default.json image digest manager does not match and capture "
                "an unqualified Docker Hub image such as bst2@sha256:<64 hex>"
            )
        template = manager.get("depNameTemplate", "")
        if (
            f"docker.io/library/{{{{{{{expected_name}}}}}}}" not in template
            or "{{{depName}}}" not in template
        ):
            failures.append(
                "  - default.json image digest manager must normalize Docker Hub "
                "short names to docker.io/library/<name>"
            )

    digest_rules = [
        rule
        for rule in preset.get("packageRules", [])
        if rule.get("matchManagers") == ["custom.regex"]
        and rule.get("matchUpdateTypes") == ["digest"]
    ]
    if len(digest_rules) != 1:
        failures.append(
            "  - default.json must have one custom-regex digest rule that disables automerge"
        )
    else:
        rule = digest_rules[0]
        if rule.get("automerge") is not False:
            failures.append("  - custom-regex image digest updates must not automerge")
        if "minimumReleaseAge" not in rule or rule["minimumReleaseAge"] is not None:
            failures.append(
                "  - custom-regex image digest updates must set minimumReleaseAge to null"
            )
        # throttle.json groups every non-major update, and one held member
        # turns automerge off for the whole grouped PR.
        if rule.get("groupName") in (None, "", "all non-major dependencies"):
            failures.append(
                "  - custom-regex image digest updates must set their own groupName"
            )
        if not rule.get("groupSlug"):
            failures.append("  - custom-regex image digest updates must set a groupSlug")

        # The built-in managers read some of the same image references. Their
        # copy of a held digest must resolve to the same hold and group, or it
        # automerges on its own.
        held = (False, rule.get("groupName"), rule.get("groupSlug"))
        for manager_name, package_file in (
            ("dockerfile", "Containerfile"),
            ("dockerfile", "Containerfile.fedora"),
            ("github-actions", ".github/workflows/ci.yml"),
        ):
            got = digest_policy(preset, manager_name, package_file)
            if got != held:
                failures.append(
                    f"  - {manager_name} image digest updates in {package_file} must be "
                    f"held with the custom-regex copy\n      expected {held}, got {got}"
                )
        # The regex manager does not read a Dockerfile, so its digests stay routine.
        if digest_policy(preset, "dockerfile", "Dockerfile")[0] is not True:
            failures.append("  - Dockerfile image digest updates must still automerge")

    go_line_rule = {
        "description": (
            "Keep the go line of go.mod on the current patch release. "
            "setup-go installs exactly this version for release builds."
        ),
        "matchManagers": ["gomod"],
        "matchDepNames": ["go"],
        "matchDepTypes": ["golang"],
        "rangeStrategy": "bump",
    }
    if go_line_rule not in preset.get("packageRules", []):
        failures.append(
            "  - default.json has no package rule to bump the go.mod go line "
            "to the current patch release"
        )

    maintenance = preset.get("lockFileMaintenance", {})
    if (
        maintenance.get("enabled") is not True
        or maintenance.get("schedule") != ["before 5am on monday"]
        or maintenance.get("automerge") is not True
    ):
        failures.append(
            "  - default.json must enable weekly Monday lock-file maintenance with automerge"
        )

    # Minor and patch updates merge themselves, so the preset must hold a new
    # registry release back before Renovate raises it. Only a rule that
    # matches on the datasource alone counts: a rule with one more matcher
    # covers some of that registry's packages, not all of them.
    waited = {
        datasource
        for rule in preset.get("packageRules", [])
        if rule.get("minimumReleaseAge") not in (None, "", "0 days")
        and set(rule) <= {"description", "matchDatasources", "minimumReleaseAge"}
        for datasource in rule.get("matchDatasources", [])
    }
    for datasource in COOLDOWN_DATASOURCES:
        if datasource not in waited:
            failures.append(
                f"  - default.json has no minimumReleaseAge rule for the '{datasource}' "
                "datasource: its minor and patch updates would merge on the day of release"
            )

    # A merge to default.json changes the update policy of every repository
    # that extends it, with no pull request there, and the checker above looks
    # at automerge only. A person must be asked to review each change.
    for name, text, expected in OWNER_CASES:
        got = root_file_owners(text, "default.json")
        if got != expected:
            failures.append(f"  - CODEOWNERS parsing: {name}\n      expected {expected}, got {got}")
    codeowners = (repo_root / ".github/CODEOWNERS").read_text(encoding="utf-8")
    if not root_file_owners(codeowners, "default.json"):
        failures.append(
            "  - .github/CODEOWNERS names no owner for default.json: a change to "
            "the shared preset would merge without a human review"
        )

    if failures:
        print("FAIL: renovate automerge policy checker regressed:", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(
        f"OK: project-starter checker is synchronized; {len(CASES)} policy "
        "cases behave as pinned; default.json automerges majors; default.json waits before "
        f"taking {', '.join(COOLDOWN_DATASOURCES)} releases; default.json "
        "has a code owner."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
