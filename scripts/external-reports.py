#!/usr/bin/env python3
"""Collect reports from people outside the org into one org-level GitHub Project.

An "external report" is an issue (and, with --include-prs, a pull request) whose
author is not a bot, not an org member, and whose author_association on that
repository is not OWNER, MEMBER or COLLABORATOR.

  # first run, with your own gh login (needs the `project` scope):
  gh auth refresh -h github.com -s project,read:org
  python3 scripts/external-reports.py --dry-run        # list, change nothing
  python3 scripts/external-reports.py --create         # create the project and fill it

  # later runs (what the scheduled workflow does): add what is new
  python3 scripts/external-reports.py

A new project is private; this script never changes a project's visibility and
never writes to an issue or pull request. Only --dry-run prints repository names
or titles, so that the public workflow log cannot leak a private repository.
"""

import argparse
import json
import os
import subprocess
import sys
import time

ORG = "tuna-os"
TITLE = "External reports"
# Organisation people and agents that the API may not mark as members.
ALWAYS_INTERNAL = ("hanthor", "thatguywob", "repires", "castrojo")
BOT_APPS = (
    "hanthor-hive-agent",
    "tuna-reef-hive",
    "github-actions",
    "renovate",
    "dependabot",
)
INSIDER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
SEARCH_LIMIT = 1000  # GitHub returns at most this many search results.


class GhError(RuntimeError):
    pass


def gh(args, payload=None):
    """Run `gh api` and return the decoded JSON reply."""
    cmd = ["gh", "api", *args]
    if payload is not None:
        cmd += ["--input", "-"]
    result = subprocess.run(
        cmd,
        input=None if payload is None else json.dumps(payload),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise GhError(result.stderr.strip() or f"gh api exited {result.returncode}")
    return json.loads(result.stdout)


def graphql(query, **variables):
    reply = gh(["graphql"], {"query": query, "variables": variables})
    if reply.get("errors"):
        raise GhError("; ".join(e.get("message", "?") for e in reply["errors"]))
    return reply["data"]


def org_members(org):
    logins = set()
    page = 1
    while True:
        batch = gh([f"orgs/{org}/members?per_page=100&page={page}"])
        logins.update(m["login"].lower() for m in batch)
        if len(batch) < 100:
            return logins
        page += 1


def is_external(item, internal):
    user = item.get("user") or {}
    login = user.get("login", "")
    if not login or user.get("type") != "User" or login.lower() in internal:
        return False
    return item.get("author_association") not in INSIDER_ASSOCIATIONS


def search(org, kind, internal):
    """All items of one kind (`issue` or `pull-request`) by external authors."""
    query = " ".join(
        [f"org:{org}", f"is:{kind}"]
        + [f"-author:{login}" for login in ALWAYS_INTERNAL]
        + [f"-author:app/{app}" for app in BOT_APPS]
    )
    found, page = [], 1
    while (page - 1) * 100 < SEARCH_LIMIT:
        reply = gh(
            [
                "-X", "GET", "search/issues",
                "-f", f"q={query}",
                "-f", "sort=created",
                "-f", "order=desc",
                "-f", "per_page=100",
                "-f", f"page={page}",
            ]
        )
        if page == 1 and reply.get("total_count", 0) > SEARCH_LIMIT:
            print(
                f"warning: {reply['total_count']} {kind} matches; only the newest "
                f"{SEARCH_LIMIT} are read",
                file=sys.stderr,
            )
        items = reply.get("items", [])
        found.extend(i for i in items if is_external(i, internal))
        if len(items) < 100:
            break
        page += 1
    return found


PROJECTS = """
query($org: String!, $cursor: String) {
  organization(login: $org) {
    id
    projectsV2(first: 100, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { id number title url closed }
    }
  }
}
"""


def list_projects(org):
    projects, cursor = [], None
    while True:
        owner = graphql(PROJECTS, org=org, cursor=cursor)["organization"]
        page = owner["projectsV2"]
        projects.extend(p for p in page["nodes"] if p)
        if not page["pageInfo"]["hasNextPage"]:
            return owner["id"], projects
        cursor = page["pageInfo"]["endCursor"]


CREATE = """
mutation($owner: ID!, $title: String!) {
  createProjectV2(input: {ownerId: $owner, title: $title}) {
    projectV2 { id number title url closed }
  }
}
"""

ITEMS = """
query($project: ID!, $cursor: String) {
  node(id: $project) {
    ... on ProjectV2 {
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { id options { id name } }
      }
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { name }
          }
          content {
            ... on Issue { id }
            ... on PullRequest { id }
          }
        }
      }
    }
  }
}
"""


def project_items(project_id):
    """Return (Status field or None, {content id: item})."""
    field, items, cursor = None, {}, None
    while True:
        node = graphql(ITEMS, project=project_id, cursor=cursor)["node"]
        field = node.get("field") or field
        page = node["items"]
        for item in page["nodes"]:
            content = item.get("content") or {}
            if content.get("id"):
                items[content["id"]] = item
        if not page["pageInfo"]["hasNextPage"]:
            return field, items
        cursor = page["pageInfo"]["endCursor"]


ADD = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) {
    item { id }
  }
}
"""

SET_STATUS = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}
  }) {
    projectV2Item { id }
  }
}
"""


def sync(project_id, reports, pause=1.0):
    """Add missing reports and mark closed ones Done. Returns (added, done, failed)."""
    field, items = project_items(project_id)
    options = {o["name"]: o["id"] for o in (field or {}).get("options", [])}
    added = done = failed = 0

    def set_status(item_id, name):
        if name in options:
            graphql(SET_STATUS, project=project_id, item=item_id,
                    field=field["id"], option=options[name])
            time.sleep(pause)
            return True
        return False

    for report in reports:
        closed = report["state"] == "closed"
        item = items.get(report["node_id"])
        try:
            if item is None:
                reply = graphql(ADD, project=project_id, content=report["node_id"])
                item_id = reply["addProjectV2ItemById"]["item"]["id"]
                added += 1
                time.sleep(pause)  # stay under the secondary rate limit
                if set_status(item_id, "Done" if closed else "Todo") and closed:
                    done += 1
            elif closed:
                # Leave any status a person chose other than the two defaults.
                current = (item.get("fieldValueByName") or {}).get("name")
                if current in (None, "Todo") and set_status(item["id"], "Done"):
                    done += 1
        except GhError as error:
            failed += 1
            print(f"error: one item failed: {error}", file=sys.stderr)
    return added, done, failed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org", default=ORG)
    parser.add_argument("--title", default=TITLE, help="project title")
    parser.add_argument("--project", type=int, help="use this existing project number")
    parser.add_argument("--create", action="store_true", help="create the project if missing")
    parser.add_argument("--dry-run", action="store_true", help="print the reports, change nothing")
    parser.add_argument("--include-prs", action="store_true", help="also collect pull requests")
    parser.add_argument("--open-only", action="store_true", help="skip closed reports")
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="LOGIN",
        help="treat this account as internal (repeatable; also $EXTERNAL_REPORTS_EXCLUDE)",
    )
    args = parser.parse_args(argv)

    internal = {login.lower() for login in (*ALWAYS_INTERNAL, *args.exclude)}
    internal.update(os.environ.get("EXTERNAL_REPORTS_EXCLUDE", "").lower().split())
    try:
        internal |= org_members(args.org)
    except GhError:
        print("warning: cannot list org members; relying on author_association", file=sys.stderr)

    try:
        reports = search(args.org, "issue", internal)
        if args.include_prs:
            reports += search(args.org, "pull-request", internal)
        if args.open_only:
            reports = [r for r in reports if r["state"] == "open"]
        open_count = sum(r["state"] == "open" for r in reports)
        print(f"{len(reports)} external reports ({open_count} open)")

        if args.dry_run:
            for r in reports:
                repo = r["repository_url"].rsplit("/", 1)[-1]
                print(f"{r['state']:6} {r['user']['login']:18} {repo}#{r['number']}  {r['title']}")
            return 0

        owner_id, projects = list_projects(args.org)
        if args.project:
            matches = [p for p in projects if p["number"] == args.project]
        else:
            matches = [p for p in projects if p["title"] == args.title and not p["closed"]]
        if matches:
            project = matches[0]
        elif args.project:
            print(f"error: no project number {args.project}", file=sys.stderr)
            return 1
        elif args.create:
            similar = [
                p for p in projects
                if not p["closed"]
                and any(word in p["title"].lower() for word in ("external", "report"))
            ]
            if similar:
                for p in similar:
                    print(f"existing project {p['number']}: {p['title']} {p['url']}")
                print("Not creating another. Re-run with --project N to use one of these.")
                return 1
            project = graphql(CREATE, owner=owner_id, title=args.title)
            project = project["createProjectV2"]["projectV2"]
            print(f"created private project {project['url']}")
        else:
            print(f"no project titled {args.title!r} yet; run once with --create")
            return 0

        added, done, failed = sync(project["id"], reports)
    except GhError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"added {added}, marked done {done}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
