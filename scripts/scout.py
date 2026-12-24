"""Find new Rattle and AnTT repositories since the last run and draft entries for review.

    python scripts/scout.py --report scout.md [--json scout.json] [--since 2026-12-19]
                            [--sources repos,topics,owners,code,forks,tracker] [--queue-only] [--dry-run]
"""

import argparse
import concurrent.futures as cf
import csv
import datetime
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ghapi  # noqa: E402
import verify  # noqa: E402
from discover import CODE_QUERIES, REPO_QUERIES, TOPICS, UPSTREAM, add, links_in  # noqa: E402
from entries import ROOT, load_entries, load_meta  # noqa: E402
from triage import auto_reason  # noqa: E402

STATE = ROOT / "discovery" / "scouted.json"
CANDIDATES = ROOT / "discovery" / "candidates.csv"
FIRST_DISCOVERY = "2026-12-19"
RECHECK_DAYS = 28
RECHECKABLE = (
    "no Rattle/AnTT files",
    "fork of anthropics/rattle with no commits",
    "empty repository",
    "not found",
    "inspect failed",
    "model: too-little-code",
)
SOURCES = ("repos", "topics", "owners", "code", "forks", "tracker")
OWNERS_PER_QUERY = 20
SELF = "safdafang/rattle-index"
INCIDENTAL_FILES, INCIDENTAL_OF = 2, 300
MAX_INSPECT = 200
PRIORITY = ("code-search", "topic", "upstream", "readme-of", "same-owner", "fork-of", "repo-search")


def priority(sources):
    return min((i for i, p in enumerate(PRIORITY) for s in sources if s.startswith(p)), default=len(PRIORITY))


def today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def days_since(iso):
    return (today() - datetime.date.fromisoformat(iso[:10])).days


def github_key(url):
    m = re.match(r"https://github\.com/([^/]+/[^/]+)", url or "")
    return m.group(1).lower() if m else None


def entry_id(full):
    return re.sub(r"[^a-z0-9]+", "-", full.lower()).strip("-")


def in_index():
    meta, out = load_meta(), set()
    for id_, (_, e) in load_entries().items():
        for url in (e.get("repo"), (meta.get(id_) or {}).get("canonical_repo")):
            k = github_key(url)
            if k:
                out.add(k)
    return out


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"version": 1, "last_run": None, "repos": {}, "queue": {}}


def decided():
    out = {}
    if CANDIDATES.exists():
        with CANDIDATES.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                key = github_key(row.get("url"))
                if key:
                    out[key] = (row["decision"], row.get("why", ""), FIRST_DISCOVERY)
    for key, r in load_state().get("repos", {}).items():
        out[key] = (r["decision"], r.get("reason", ""), r["checked"])
    return out


def worth_a_look(key, index, known):
    if key in index or key == UPSTREAM or key == os.environ.get("GITHUB_REPOSITORY", SELF).lower():
        return False
    prev = known.get(key)
    if prev is None:
        return True
    decision, reason, checked = prev
    return decision == "excluded" and reason.startswith(RECHECKABLE) and days_since(checked) >= RECHECK_DAYS


def new_repos_of(owners, since):
    """Repositories created since then by people who already have one in the index."""
    out = []
    for i in range(0, len(owners), OWNERS_PER_QUERY):
        fields = " ".join(
            f"o{n}:repositoryOwner(login:{json.dumps(o)}){{repositories(first:100,ownerAffiliations:OWNER,isFork:false,"
            "orderBy:{field:CREATED_AT,direction:DESC}){nodes{nameWithOwner createdAt}}}"
            for n, o in enumerate(owners[i:i + OWNERS_PER_QUERY]))
        for owner in ghapi.graphql(f"query{{{fields}}}", partial=True)["data"].values():
            nodes = ((owner or {}).get("repositories") or {}).get("nodes") or []
            out += [r["nameWithOwner"] for r in nodes if r and r["createdAt"] >= since]
    return out


def collect(since, sources, failed):
    found, forks = {}, {}

    def searches(find, queries):
        for label, q in queries:
            try:
                names = find(q)
            except RuntimeError as ex:
                failed.append(f"{label}: {ex}"[:300])
                continue
            print(f"{label}: {len(names)}", flush=True)
            for name in names:
                add(found, name, label)

    def repos(q):
        return ghapi.search_repos(q, since)

    def code(q):
        return [it["repository"]["full_name"] for it in ghapi.search("code", q)]

    if "repos" in sources:
        searches(repos, [(f"repo-search:{q}", q) for q in REPO_QUERIES])
    if "topics" in sources:
        searches(repos, [(f"topic:{t}", f"topic:{t}") for t in TOPICS])
    if "owners" in sources:
        owners = sorted({key.split("/")[0] for key in in_index()})
        searches(lambda names: new_repos_of(names, since), [("same-owner", owners)])
    if "code" in sources:
        searches(code, [(f"code-search:{q}", q) for q in CODE_QUERIES])
    if "forks" in sources:
        try:
            page = 1
            while page <= 10:
                batch = ghapi.rest(f"repos/{UPSTREAM}/forks", {"sort": "newest", "per_page": 100, "page": page}) or []
                for f in batch:
                    if f["pushed_at"] >= since and f["pushed_at"] > f["created_at"]:
                        add(found, f["full_name"], f"fork-of-{UPSTREAM}")
                if len(batch) < 100:
                    break
                page += 1
        except RuntimeError as ex:
            failed.append(f"forks: {ex}"[:300])
    if "tracker" in sources:
        try:
            texts = []
            for it in ghapi.paginate(f"repos/{UPSTREAM}/issues", {"state": "all", "since": since}):
                texts.append((f"upstream-issue#{it['number']}", it.get("body") or ""))
            for c in ghapi.paginate(f"repos/{UPSTREAM}/issues/comments", {"since": since}):
                num = (c.get("issue_url") or "").rsplit("/", 1)[-1]
                texts.append((f"upstream-comment#{num}", c.get("body") or ""))
            for src, text in texts:
                for repo in links_in(text):
                    add(found, repo, src)
        except RuntimeError as ex:
            failed.append(f"tracker: {ex}"[:300])
    found.pop("_done", None)
    return found, forks


def fork_detail(full, branch):
    try:
        cmp = ghapi.rest(f"repos/{UPSTREAM}/compare/main...{full.split('/')[0]}:{branch}")
    except RuntimeError as ex:
        return {"ahead_by": f"unknown ({str(ex)[:80]})", "default_branch": branch, "recent_commits": []}
    return {
        "ahead_by": cmp["ahead_by"] if cmp else None,
        "default_branch": branch,
        "recent_commits": [c["commit"]["message"].split("\n")[0] for c in (cmp or {}).get("commits", [])][-10:],
    }


def inspect(names, forks):
    signals = {n.lower(): s for n, s in verify.run(names, forks).items()}
    todo = {}
    for s in signals.values():
        meta = s.get("meta") or {}
        full = meta.get("nameWithOwner", "")
        if "fork_of_rattle" in s and full.lower() not in forks:
            todo[full] = (meta.get("defaultBranchRef") or {}).get("name") or "main"
    if todo:
        with cf.ThreadPoolExecutor(6) as ex:
            for full, d in zip(todo, ex.map(fork_detail, todo, todo.values())):
                forks[full.lower()] = d
    for s in signals.values():
        if "fork_of_rattle" in s:
            s["fork_of_rattle"] = forks.get(s["meta"]["nameWithOwner"].lower(), {})
    return signals


def incidental(s):
    n = s.get("n_rt", 0) + s.get("n_antt", 0)
    total = s.get("n_files", 0)
    if s.get("fork_of_rattle") is None and not s.get("has_rattle_bazel") and not s.get("has_antt_project"):
        if 0 < n <= INCIDENTAL_FILES and total >= INCIDENTAL_OF:
            return f"only incidental Rattle/AnTT files: {n} of {total}"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--since", default="")
    ap.add_argument("--sources", default=",".join(SOURCES))
    ap.add_argument("--queue-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    state = load_state()
    since = a.since or state.get("last_run") or FIRST_DISCOVERY
    index = in_index()
    known = decided()
    failed = []
    queue = dict(state.get("queue") or {})
    forks = {}

    if not a.queue_only:
        found, forks = collect(since, tuple(s.strip() for s in a.sources.split(",") if s.strip()), failed)
        for key, item in found.items():
            if worth_a_look(key, index, known):
                prev = queue.get(key) or {"name": item["name"], "sources": []}
                for s in item["sources"]:
                    if s not in prev["sources"]:
                        prev["sources"].append(s)
                queue[key] = prev

    queue = {k: v for k, v in queue.items() if worth_a_look(k, index, known)}
    ordered = sorted(queue.items(), key=lambda kv: (priority(kv[1]["sources"]), kv[0]))
    batch = ordered[:MAX_INSPECT]
    remaining = dict(ordered[MAX_INSPECT:])

    signals = inspect([v["name"] for _, v in batch], forks) if batch else {}
    checked_date = today().isoformat()
    candidates = []

    for key, item in batch:
        s = signals.get(key) or {}
        reason = auto_reason(s, forks) or incidental(s)
        if reason:
            state["repos"][key] = {"decision": "excluded", "reason": reason, "checked": checked_date}
            continue
        state["repos"][key] = {"decision": "review", "reason": "needs judge/review", "checked": checked_date}
        candidates.append({"key": key, "name": item["name"], "sources": item["sources"], "signals": s})

    lines = [f"# Rattle Index scout report ({checked_date})", "",
             f"Checked {len(batch)} candidates since {since}; {len(candidates)} need review ({len(remaining)} queued)."]
    if failed:
        lines += ["", "## Search warnings", *[f"- {f}" for f in failed]]
    for c in candidates[:40]:
        m = c["signals"].get("meta") or {}
        lines += [
            "",
            f"### [{m.get('nameWithOwner', c['name'])}](https://github.com/{m.get('nameWithOwner', c['name'])})",
            f"- Stars: {m.get('stargazerCount', 0)} | Sources: {', '.join(c['sources'][:4])}",
            f"- Description: {m.get('description') or '(none)'}",
            f"- Signals: rt={c['signals'].get('n_rt', 0)}, antt={c['signals'].get('n_antt', 0)}, "
            f"rattle_bazel={c['signals'].get('has_rattle_bazel')}, antt_proj={c['signals'].get('has_antt_project')}",
        ]
    pathlib.Path(a.report).write_text("\n".join(lines) + "\n", encoding="utf-8")

    if a.json_out:
        pathlib.Path(a.json_out).write_text(
            json.dumps({"since": since, "checked": checked_date, "candidates": candidates}, indent=1, ensure_ascii=False),
            encoding="utf-8",
        )

    if not a.dry_run:
        state["last_run"] = checked_date
        state["queue"] = remaining
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"count={len(candidates)}\nsince={since}\nqueued={len(remaining)}\n")
    print(f"scout: {len(batch)} inspected, {len(candidates)} candidates, {len(remaining)} queued")


if __name__ == "__main__":
    main()
