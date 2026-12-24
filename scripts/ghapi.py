"""Wrapper over the `gh` CLI: REST, paginated REST and GraphQL with retries."""

import datetime
import json
import re
import subprocess
import sys
import time

_last_search = {"repos": 0.0, "code": 0.0}
_SEARCH_GAP = {"repos": 2.2, "code": 6.5}
CALL_TIMEOUT = 90
WINDOW_MAX = 950
WINDOW_MIN = datetime.timedelta(hours=1)
REPO_SEARCH = """query($s:String!,$c:String){search(query:$s,type:REPOSITORY,first:100,after:$c){
  repositoryCount pageInfo{hasNextPage endCursor} nodes{... on Repository{nameWithOwner}}}}"""


def _gh(args, stdin=None):
    try:
        return subprocess.run(
            ["gh", *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=CALL_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 1, "", f"timeout: no answer in {CALL_TIMEOUT}s")


def _run(args, stdin=None):
    for attempt in range(6):
        p = _gh(args, stdin)
        if p.returncode == 0:
            return p.stdout
        err = p.stderr
        transient = (
            "rate limit", "secondary", "http 403", "http 500", "http 502", "http 503", "http 504",
            "timeout", "wsarecv", "connection reset", "connection refused", "eof", "tls handshake",
            "no such host", "i/o timeout", "connection attempt failed",
        )
        if "api rate limit exceeded" in err.lower():
            wait = _until_reset()
            print(f"  gh: rate limit; waiting {wait}s for reset", file=sys.stderr)
            time.sleep(wait)
            continue
        m = re.search(r"try again in ([\d.]+)(ms|s)", err)
        if m or "http 429" in err.lower():
            wait = (float(m.group(1)) / (1000 if m.group(2) == "ms" else 1) if m else 30) + 2 + 5 * attempt
            print(f"  gh: HTTP 429; waiting {wait:.0f}s", file=sys.stderr)
            time.sleep(wait)
            continue
        if any(t in err.lower() for t in transient):
            wait = 15 * (attempt + 1)
            print(f"  gh: {err.strip()[:120]} (waiting {wait}s)", file=sys.stderr)
            time.sleep(wait)
            continue
        if "HTTP 404" in err or "HTTP 409" in err or "HTTP 451" in err:
            return None
        raise RuntimeError(f"gh {' '.join(args)} failed: {err.strip()[:400]}")
    raise RuntimeError(f"gh {' '.join(args)}: gave up after retries")


def _until_reset():
    p = _gh(["api", "rate_limit"])
    try:
        res = json.loads(p.stdout)["resources"]
        resets = [r["reset"] for r in res.values() if r.get("remaining") == 0]
        return max(5, int(max(resets) - time.time()) + 5) if resets else 30
    except (ValueError, KeyError):
        return 60


def _space(kind):
    gap = _SEARCH_GAP[kind] - (time.time() - _last_search[kind])
    if gap > 0:
        time.sleep(gap)
    _last_search[kind] = time.time()


def rest(path, params=None, accept=None, raw=False):
    args = ["api", "-X", "GET", path]
    for k, v in (params or {}).items():
        args += ["-f", f"{k}={v}"]
    if accept:
        args += ["-H", f"Accept: {accept}"]
    out = _run(args)
    if out is None:
        return None
    return out if raw else json.loads(out)


def search(kind, q, max_results=1000):
    """Search GitHub 'repositories' or 'code'. Returns list of items."""
    items, page = [], 1
    while len(items) < max_results:
        _space("code" if kind == "code" else "repos")
        res = rest(f"search/{kind}", {"q": q, "per_page": 100, "page": page})
        if not res:
            break
        batch = res.get("items", [])
        items += batch
        if len(batch) < 100 or len(items) >= res.get("total_count", 0):
            break
        page += 1
    return items


def search_repos(q, since, until=None, field="pushed"):
    """Full names of every repository matching q whose `field` date is in the window.

    GitHub returns at most 1000 results for a query, so a window with more is halved until each
    part fits. GraphQL search also has a far larger allowance than REST search.
    """
    def moment(x):
        x = datetime.datetime.fromisoformat(x) if isinstance(x, str) else x
        return x if x.tzinfo else x.replace(tzinfo=datetime.timezone.utc)

    names = {}
    windows = [(moment(since), moment(until or datetime.datetime.now(datetime.timezone.utc)))]
    while windows:
        start, end = windows.pop()
        text = f"{q} {field}:{start:%Y-%m-%dT%H:%M:%SZ}..{end:%Y-%m-%dT%H:%M:%SZ}"
        cursor = None
        while True:
            doc = graphql(REPO_SEARCH, partial=True, s=text, **({"c": cursor} if cursor else {}))
            found = doc["data"]["search"]
            if cursor is None and found["repositoryCount"] > WINDOW_MAX and end - start > WINDOW_MIN:
                middle = start + (end - start) / 2
                windows += [(start, middle), (middle, end)]
                break
            for node in found["nodes"]:
                if node:
                    names.setdefault(node["nameWithOwner"].lower(), node["nameWithOwner"])
            if not found["pageInfo"]["hasNextPage"]:
                break
            cursor = found["pageInfo"]["endCursor"]
    return list(names.values())


def paginate(path, params=None):
    out, page = [], 1
    while True:
        p = dict(params or {}, per_page=100, page=page)
        batch = rest(path, p)
        if not batch:
            break
        out += batch
        if len(batch) < 100:
            break
        page += 1
    return out


def graphql(query, partial=False, **variables):
    """Run a GraphQL query. With partial=True, return data even when some fields error."""
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    if partial:
        for attempt in range(6):
            p = _gh(args)
            try:
                doc = json.loads(p.stdout)
            except ValueError:
                doc = None
            if doc and doc.get("data") is not None:
                return doc
            wait = _until_reset() if "rate limit" in p.stderr.lower() else 15 * (attempt + 1)
            print(f"  gh graphql: {p.stderr.strip()[:120]} (waiting {wait}s)", file=sys.stderr)
            time.sleep(wait)
        raise RuntimeError(f"graphql gave up: {p.stderr.strip()[:300]}")
    out = _run(args)
    return json.loads(out) if out else None
