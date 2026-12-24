"""Build README.md, index.json and the static site from entries/*.toml and data/*.json.

    python scripts/build.py [--site _site]
"""

import argparse
import datetime
import html
import json
import pathlib
import re
import shutil
import sys
import tomllib
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import checks  # noqa: E402
from entries import ROOT, load_audit, load_entries, load_meta  # noqa: E402

SITE = "https://safdafang.github.io/rattle-index"
SOURCE = "https://github.com/safdafang/rattle-index"

KINDS = {
    "crate": "Crate",
    "proof-lib": "Proof lib",
    "binding": "Binding",
    "tool": "Tool",
    "editor": "Editor",
    "app": "App",
    "fork": "Fork",
    "learning-resource": "Learning",
}
ECOS = {"rattle": "Rattle", "antt": "AnTT", "both": "Rattle + AnTT"}
SYSTEMS = {"bazel": "Bazel", "antt": "AnTT", "rattle-cli": "the Rattle CLI"}
TIERS = {
    "end-to-end": "End-to-end",
    "with-axioms": "With axioms",
    "partial": "Partial",
    "memory-safe": "Memory-safe",
    "unproved": "Unproved",
    "antt-proved": "AnTT proved",
    "antt-with-axioms": "AnTT + axioms",
    "not-applicable": "N/A",
}
TIER_COLORS = {
    "end-to-end": "#1d7347",
    "antt-proved": "#1d7347",
    "with-axioms": "#8f6200",
    "antt-with-axioms": "#8f6200",
    "memory-safe": "#0d6a82",
    "partial": "#a04a17",
    "unproved": "#6a7079",
    "not-applicable": "#6a7079",
}
TIER_ORDER = ["end-to-end", "antt-proved", "with-axioms", "antt-with-axioms", "memory-safe", "partial", "unproved"]


def inline_mark():
    """The brand mark from art/rattle-mark.svg, recoloured through CSS classes m-a / m-b."""
    s = (ROOT / "art" / "rattle-mark.svg").read_text(encoding="utf-8").strip()
    s = re.sub(r"<title>.*?</title>", "", s)
    s = s.replace(' xmlns="http://www.w3.org/2000/svg"', "")
    s = s.replace('role="img" aria-label="Rattle Index"', 'width="32" height="32" aria-hidden="true" focusable="false"')
    return s.replace('fill="#D14D2B"', 'class="m-a"').replace('fill="#1E2124"', 'class="m-b"')


LOGO_SVG = inline_mark()


def reel_mark():
    """The header's logo: a close-up of the mark that moves down it piece by piece.

    A second copy follows one seam below the first. The pieces alternate in colour and there are six of
    them, so the end of the loop looks the same as its start.
    """
    pieces = "".join(re.findall(r"<path[^>]*/>", LOGO_SVG))
    return ('<svg class="reel" viewBox="28 0 44 44" width="44" height="44" aria-hidden="true" focusable="false">'
            f'<g class="reel-strip"><g id="reel-mark">{pieces}</g><use href="#reel-mark" y="97.31"/></g></svg>')


REEL_SVG = reel_mark()


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def h(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def md_escape(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def anchor(title):
    return re.sub(r"[^a-z0-9 -]+", "", title.lower()).strip().replace(" ", "-")


def ago(iso, ref_time):
    if not iso:
        return ""
    try:
        dt = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        ref = datetime.datetime.fromisoformat(ref_time.replace("Z", "+00:00"))
    except ValueError:
        return iso[:10]
    days = max(0, (ref - dt).days)
    if days == 0:
        return "today"
    if days == 1:
        return "1d ago"
    if days < 30:
        return f"{days}d ago"
    if days < 365:
        return f"{days // 30}mo ago"
    return f"{days // 365}y ago"


def build_snippet(e, m, a=None):
    """Generate a copyable Bazel MODULE.bazel or AnTT antt-project.json snippet."""
    b = e.get("build")
    if not b:
        return None
    sys_kind = b.get("system")
    repo = (m or {}).get("canonical_repo") or e.get("repo")
    ref = (m or {}).get("latest_tag") or (m or {}).get("default_branch") or "main"
    commit = (m or {}).get("latest_tag_commit")
    subdir = (b.get("subdir") or "").strip("/")
    targets = b.get("targets") or []

    if sys_kind == "bazel" and repo and b.get("in_tree"):
        # No module of its own: it is a package of the anthropics/rattle workspace.
        src = f"/tmp/{e['name']}/{subdir}/." if subdir else f"/tmp/{e['name']}/."
        lines = [
            "# Builds inside an anthropics/rattle checkout; run from its rattle/ directory.",
            f"git clone --depth 1 --branch {ref} {repo}.git /tmp/{e['name']}",
            f"mkdir -p {b['in_tree']} && cp -r {src} {b['in_tree']}/",
        ]
        lines.append(f"bazel build {' '.join(targets[:2]) if targets else '//' + b['in_tree'] + '/...'}")
        return "\n".join(lines)

    if sys_kind == "bazel" and repo and a and a.get("source") and not a.get("module_roots"):
        # BUILD files naming @rattle but no MODULE.bazel: there is no module to depend on.
        return "\n".join([
            "# The repository has no MODULE.bazel, so it cannot be a bazel_dep.",
            f"# Copy {subdir + '/' if subdir else 'its BUILD.bazel and sources'} into a module of yours "
            "that has bazel_dep(name = \"rattle\").",
            f"git clone --depth 1 --branch {ref} {repo}.git",
        ])

    if sys_kind == "bazel" and repo:
        mod = b.get("module") or re.sub(r"[^a-z0-9_]+", "_", e["name"].lower()).strip("_")
        pin = f'commit = "{commit}"' if commit else f'branch = "{ref}"'
        lines = [
            f'bazel_dep(name = "{mod}")',
            "git_override(",
            f'    module_name = "{mod}",',
            f'    remote = "{repo}.git",',
            f"    {pin},",
        ]
        if subdir:
            lines.append(f'    strip_prefix = "{subdir}",')
        lines.append(")")
        if targets:
            dep = f"@{mod}{targets[0]}" if targets[0].startswith("//") else f"@{mod}//{targets[0]}"
            lines.append(f'# In BUILD.bazel deps: "{dep}"')
        return "\n".join(lines)

    if sys_kind == "antt" and repo:
        mount = b.get("mount") or re.sub(r"[^a-z0-9_]+", "_", e["name"].lower()).strip("_")
        subdir = f"/{b['subdir']}" if b.get("subdir") else ""
        return f'// antt-project.json -> "mounts":\n"{mount}": "../{e["name"]}{subdir}"'

    if sys_kind == "rattle-cli" and b.get("entry"):
        return f"rattle build --unproved --crate-name {e['name']} {b['entry']}"

    return None


def model(e, m, audit_rec, compat_rec):
    repo = (m or {}).get("canonical_repo") or e.get("repo")
    url = repo or e.get("url") or ""
    available = (m or {}).get("exists", True) if repo else True
    archived = bool((m or {}).get("archived", False))
    lic_override = e.get("license_override")
    lic_gh = (m or {}).get("license")
    lic = lic_override or lic_gh
    lic_src = "entry" if lic_override else ("github" if lic_gh else None)

    native_raw = e.get("native") or {}
    native = {
        "foreign_shims": bool(native_raw.get("foreign_shims", False)),
        "system_libs": native_raw.get("system_libs") or {},
        "tools": native_raw.get("tools") or [],
    }

    b_raw = e.get("build")
    build_obj = None
    if b_raw:
        ref = (m or {}).get("latest_tag") or (m or {}).get("default_branch")
        pinned = bool((m or {}).get("latest_tag"))
        build_obj = {
            "system": b_raw["system"],
            "module": b_raw.get("module"),
            "targets": b_raw.get("targets") or [],
            "subdir": b_raw.get("subdir"),
            "mount": b_raw.get("mount"),
            "project_file": b_raw.get("project_file"),
            "native_extensions": b_raw.get("native_extensions") or [],
            "entry": b_raw.get("entry"),
            "ref": ref,
            "pinned": pinned,
            "commit": (m or {}).get("latest_tag_commit"),
            "in_tree": b_raw.get("in_tree"),
            "snippet": build_snippet(e, m, audit_rec) if available else None,
        }

    audit_obj = None
    if audit_rec:
        audit_obj = {
            "tier": audit_rec.get("tier", "not-applicable"),
            "rt_files": audit_rec.get("rt_files", 0),
            "rs_dialect_files": audit_rec.get("rs_dialect_files", 0),
            "antt_files": audit_rec.get("antt_files", 0),
            "bazel_files": audit_rec.get("bazel_files", 0),
            "has_specs": bool(audit_rec.get("has_specs")),
            "has_proofs": bool(audit_rec.get("has_proofs")),
            "has_lemmas": bool(audit_rec.get("has_lemmas")),
            "has_foreign_shims": bool(audit_rec.get("has_foreign_shims")),
            "has_rust_dialect": bool(audit_rec.get("has_rust_dialect")),
            "proved_false_targets": audit_rec.get("proved_false_targets") or [],
            "unproved_modules": audit_rec.get("unproved_modules") or [],
            "axioms": audit_rec.get("axioms") or [],
            "contract_clauses": audit_rec.get("contract_clauses", 0),
            "partial_fns": audit_rec.get("partial_fns", 0),
            "pub_fns": audit_rec.get("pub_fns", 0),
            "pub_fns_specified": audit_rec.get("pub_fns_specified", 0),
            "contracts": audit_rec.get("contracts") or [],
            "holes": audit_rec.get("holes", 0),
            "audited_ref": audit_rec.get("ref"),
        }

    compat_obj = None
    if compat_rec:
        compat_obj = {}
        for os_name, r in compat_rec.items():
            slim = {k: v for k, v in r.items() if k != "log"}
            compat_obj[os_name] = slim

    return {
        "id": e["id"],
        "name": e["name"],
        "ecosystem": e["ecosystem"],
        "kind": e["kind"],
        "category": e["category"],
        "tags": e["tags"],
        "description": e["description"],
        "repo": repo,
        "url": url,
        "page": f"{SITE}/e/{e['id']}/",
        "available": available,
        "archived": archived,
        "latest_tag": (m or {}).get("latest_tag"),
        "tag_count": (m or {}).get("tag_count"),
        "default_branch": (m or {}).get("default_branch"),
        "last_commit": (m or {}).get("last_commit"),
        "created": (m or {}).get("created"),
        "stars": (m or {}).get("stars"),
        "license": lic,
        "license_source": lic_src,
        "platforms": e.get("platforms") or [],
        "native": native,
        "upstream_fork": e.get("upstream_fork"),
        "build": build_obj,
        "audit": audit_obj,
        "compat": compat_obj,
    }


def owner_of(x):
    m = re.match(r"https://[^/]+/([^/]+)/", x.get("repo") or "")
    return m.group(1) if m else None


TRUST_RANK = {"end-to-end": 0, "antt-proved": 0, "with-axioms": 1, "antt-with-axioms": 1,
              "memory-safe": 2, "partial": 3, "unproved": 4}


def _norm_repo(url):
    u = (url or "").strip().lower().rstrip("/")
    u = re.sub(r"\.git$", "", u)
    u = re.sub(r"^git@github\.com:", "https://github.com/", u)
    return u


def link_dependencies(entries, audit):
    """Resolve each entry's bazel_deps and AnTT mounts to other entries; fill deps, used_by and trust_closure.

    The trust closure is the weakest static tier among everything an entry transitively depends on: a crate
    whose own code is end-to-end but which calls a crate resting on axioms rests on those axioms too.
    """
    by_id = {x["id"]: x for x in entries}
    by_module, by_remote, by_name = {}, {}, {}
    for x in entries:
        a = audit.get(x["id"]) or {}
        for mod in {(x.get("build") or {}).get("module"), a.get("module_name")} - {None}:
            by_module.setdefault(mod, x["id"])
        for url in {x.get("repo"), x.get("url")} - {None, ""}:
            by_remote[_norm_repo(url)] = x["id"]
            by_name.setdefault(_norm_repo(url).rsplit("/", 1)[-1], []).append(x["id"])

    for x in entries:
        a = audit.get(x["id"]) or {}
        owner = owner_of(x)
        deps = []

        def add(dep_id, via):
            if dep_id and dep_id != x["id"] and all(d["id"] != dep_id for d in deps):
                deps.append({"id": dep_id, "via": via})

        for d in a.get("module_deps") or []:
            add(by_remote.get(_norm_repo(d.get("remote"))) or by_module.get(d["module"]), f"bazel_dep {d['module']}")
        for mount, path in (a.get("mount_paths") or {}).items():
            parts = [p for p in str(path).replace("\\", "/").split("/") if p not in ("", ".", "..")]
            if not parts or not str(path).startswith(".."):
                continue
            cands = by_name.get(parts[-1].lower(), [])
            same_owner = [c for c in cands if owner_of(by_id[c]) == owner]
            pick = (same_owner or cands)[:1]
            add(pick[0] if pick else None, f"AnTT mount {mount}")
        x["deps"] = deps
        x["used_by"] = []

    for x in entries:
        for d in x["deps"]:
            by_id[d["id"]]["used_by"].append(x["id"])

    for x in entries:
        seen, stack, worst = set(), [d["id"] for d in x["deps"]], None
        while stack:
            i = stack.pop()
            if i in seen:
                continue
            seen.add(i)
            stack.extend(d["id"] for d in by_id[i]["deps"])
        own = TRUST_RANK.get(tier_of(x))
        weakest = [i for i in seen if TRUST_RANK.get(tier_of(by_id[i])) is not None]
        if weakest and own is not None:
            rank = max(TRUST_RANK[tier_of(by_id[i])] for i in weakest)
            if rank > own:
                worst = {"tier": next(tier_of(by_id[i]) for i in sorted(weakest) if TRUST_RANK[tier_of(by_id[i])] == rank),
                         "from": sorted(i for i in weakest if TRUST_RANK[tier_of(by_id[i])] == rank)}
        x["transitive_deps"] = sorted(seen)
        x["trust_closure"] = worst


CHANGE_LABELS = {"broke": "Proofs broke", "fixed": "Proofs pass again", "proved": "Proofs pass", "changed": "Verdict changed"}
CHANGE_CI = {"broke": "fail", "fixed": "proved", "proved": "proved", "changed": "partial"}


def load_all():
    with (ROOT / "schema" / "categories.toml").open("rb") as f:
        cats = tomllib.load(f)["category"]
    raw_entries = load_entries()
    meta_doc = read_json(ROOT / "data" / "meta.json")
    audit_doc = read_json(ROOT / "data" / "audit.json")
    compat_doc = read_json(ROOT / "data" / "compat.json")
    history_doc = read_json(ROOT / "data" / "history.json")
    tags_doc = read_json(ROOT / "data" / "tags.json")
    swh_doc = read_json(ROOT / "data" / "swh.json")
    checks_doc = read_json(ROOT / "data" / "checks.json")

    meta = meta_doc.get("entries") or {}
    audit = audit_doc.get("entries") or {}
    compat = compat_doc.get("results") or {}

    entries = [model(e, meta.get(id_), audit.get(id_), compat.get(id_)) for id_, (_, e) in raw_entries.items()]
    link_dependencies(entries, audit)
    entries.sort(key=lambda x: (-(x["stars"] or 0), x["name"].lower()))
    return cats, entries, meta_doc, audit_doc, compat_doc, history_doc, tags_doc, swh_doc, checks_doc


def write_index_json(cats, entries, meta_doc, audit_doc, compat_doc, at):
    counts = {}
    for x in entries:
        counts[x["category"]] = counts.get(x["category"], 0) + 1
    doc = {
        "$schema": f"{SITE}/schema/index.schema.json",
        "format": "rattle-index",
        "version": 1,
        "generated_at": at,
        "meta_fetched_at": meta_doc.get("fetched_at"),
        "audited_at": audit_doc.get("audited_at"),
        "compat": {
            "toolchain": compat_doc.get("toolchain"),
            "upstream_commit": compat_doc.get("upstream_commit"),
            "ran_at": compat_doc.get("ran_at"),
            "run_url": compat_doc.get("run_url"),
        } if compat_doc else None,
        "site": SITE,
        "source": SOURCE,
        "categories": [
            {"id": c["id"], "title": c["title"], "scope": c["scope"], "count": counts.get(c["id"], 0)}
            for c in cats
        ],
        "entries": entries,
    }
    text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (ROOT / "index.json").write_text(text, encoding="utf-8")
    return text


README_ICON = ".github/assets/icons"
README_LIMIT = 500 * 1024
README_TIER_SHORT = {
    "end-to-end": "end-to-end", "antt-proved": "AnTT proved", "with-axioms": "with axioms",
    "antt-with-axioms": "AnTT + axioms", "memory-safe": "memory-safe", "partial": "partial", "unproved": "unproved",
}
README_CI = {"proved": "CI: proved", "axioms": "CI: proved with axioms",
             "partial": "CI: proved except for parts the project excludes", "code": "CI: builds, nothing proved",
             "proof-fail": "CI: builds, but the proof check fails", "fail": "CI: fails", "timeout": "CI: timed out"}
# How a CI status reads in a badge, where it differs from its id.
CI_LABELS = {"partial": "partly proved", "proof-fail": "proofs fail"}


def ri(name, alt, size=18):
    """An icon for the README, with alt text so the line still reads without images."""
    return f'<img src="{README_ICON}/{name}.svg" width="{size}" height="{size}" align="absmiddle" alt="{h(alt)}" title="{h(alt)}">'


def ri_small(name, alt=""):
    """A small icon beside its own label in an entry line. By reference: GitHub stops rendering a README at 500 KiB."""
    return f"![{alt}][{name}]"


def readme_entry(x):
    tier = tier_of(x)
    eco = ECOS.get(x["ecosystem"], x["ecosystem"])
    facts = [KINDS.get(x["kind"], x["kind"]).lower()]
    if x["stars"]:
        facts.append(f'{ri_small("star", "stars")} {x["stars"]}')
    if x["latest_tag"]:
        facts.append(md_escape(x["latest_tag"]))
    if tier != "not-applicable":
        facts.append(f'{ri_small(tier)} {README_TIER_SHORT.get(tier, tier)}')
    cs = ci_of(x)
    if cs in README_CI:
        facts.append(f'{ri_small(CI_ICON[cs])} CI {CI_LABELS.get(cs, cs)}')
    if x["license"] == "none":
        facts.append(f'{ri_small("warn")} no license')
    if x["archived"]:
        facts.append(f'{ri_small("archived")} archived')
    tail = f"<br><sub>{' · '.join(facts)}</sub>"
    unavailable = " **repository unavailable**" if not x["available"] else ""
    return (
        f'- ![{eco}] **[{md_escape(x["name"])}]({x["url"]})** '
        f'{md_escape(x["description"])}{unavailable}{tail}'
    )


def write_readme(cats, entries, audit_doc, compat_doc, at):
    n_total = len(entries)
    n_rattle = sum(1 for x in entries if x["ecosystem"] in ("rattle", "both"))
    n_antt = sum(1 for x in entries if x["ecosystem"] in ("antt", "both"))
    n_clean = sum(1 for x in entries if tier_of(x) in ("end-to-end", "antt-proved"))
    n_ci = sum(1 for x in entries if ci_of(x) in ("proved", "axioms"))
    kind_counts = {k: sum(1 for x in entries if x["kind"] == k) for k in KINDS}
    shown_kinds = [k for k in KINDS if kind_counts[k]]
    tc = (compat_doc or {}).get("toolchain")

    by_cat = {}
    for x in entries:
        by_cat.setdefault(x["category"], []).append(x)

    lines = [
        "<!-- Generated by scripts/build.py from entries/ and data/. Do not edit this file:",
        "     change entries/<id>.toml and the bot regenerates it. -->",
        "",
        f'<p align="center"><a href="{SITE}/"><img src=".github/assets/banner.png" alt="Rattle Index" width="100%"></a></p>',
        "",
        '<p align="center">',
        f'  <a href="{SITE}/"><img src=".github/assets/button-catalog.png" height="40" alt="Open the catalog"></a>',
        f'  <a href="{SITE}/verification/"><img src=".github/assets/button-verification.png" height="40" alt="Verification matrix"></a>',
        '  <a href="CONTRIBUTING.md"><img src=".github/assets/button-add.png" height="40" alt="Add a project"></a>',
        "</p>",
        "",
        '<p align="center">',
        f'  <a href="{SOURCE}/actions/workflows/update.yml"><img alt="update" src="{SOURCE}/actions/workflows/update.yml/badge.svg"></a>',
        f'  <a href="{SOURCE}/actions/workflows/compat.yml"><img alt="compat" src="{SOURCE}/actions/workflows/compat.yml/badge.svg"></a>',
        f'  <a href="#contents"><img alt="{n_total} entries" src="https://img.shields.io/badge/entries-{n_total}-c4431f"></a>',
        f'  <a href="{SITE}/verification/"><img alt="{n_clean} pass the static scan" src="https://img.shields.io/badge/static%20scan%20clean-{n_clean}-0d6a82"></a>',
        f'  <a href="{SITE}/compat/"><img alt="{n_ci} proof-checked in CI" src="https://img.shields.io/badge/proof--checked%20in%20CI-{n_ci}-{"1d7347" if n_ci else "6a7079"}"></a>',
        '  <a href="#licence"><img alt="Licence: MIT and CC0" src="https://img.shields.io/badge/licence-MIT%20%2B%20CC0-6a7079"></a>',
        "</p>",
        "",
        f'<p align="center"><a href="{SITE}/compat/">Compatibility</a> · '
        f'<a href="{SITE}/stats/">Stats</a> · '
        f'<a href="{SITE}/index.json"><code>index.json</code></a> · '
        f'<a href="{SITE}/llms.txt"><code>llms.txt</code></a> · '
        f'<a href="{SITE}/feed.xml">Atom</a></p>',
        "",
        f"Crates, AnTT formal models and proof libraries, toolchains, editor support and programs for "
        f"[Rattle](https://github.com/anthropics/rattle) and its proof assistant AnTT: **{n_total}** projects "
        f"({n_rattle} Rattle, {n_antt} AnTT), each described in our own words. A static scan of each repository's "
        f"source finds **{n_clean}** with contracts and no axioms, foreign shims, `proved = False` "
        f"targets or `unproved` modules. The scan reads code and does not run the prover: "
        f"**{n_ci}** {'has' if n_ci == 1 else 'have'} had {'its' if n_ci == 1 else 'their'} proofs checked by the compiler in CI so far.",
        "",
        "> [!NOTE]",
        "> **An index, not a registry.** Every entry links to its author's own repository. Nothing is hosted, "
        "mirrored or vendored here. To use a crate, copy its Bazel or AnTT snippet from its page on the site.",
        "",
        "| " + " | ".join(f'{ri(k, KINDS[k])} {KINDS[k]}' for k in shown_kinds) + " | **Total** |",
        "|" + "--:|" * (len(shown_kinds) + 1),
        "| " + " | ".join(str(kind_counts[k]) for k in shown_kinds) + f" | **{n_total}** |",
        "",
        "<details>",
        "<summary><b>What the icons mean</b></summary>",
        "",
        "| Mark | Meaning |",
        "|---|---|",
        f'| {ri("rattle", "Rattle")} {ri("antt", "AnTT")} {ri("rattle-antt", "Rattle + AnTT")} | ecosystem: Rattle code, AnTT proofs, or both |',
        f'| {ri("end-to-end", "end-to-end")} {ri("antt-proved", "AnTT proved")} | static scan: contracts, and no `proved = False`, `unproved` modules, foreign shims or AnTT axioms found. Not a proof check |',
        f'| {ri("with-axioms", "with axioms")} | static scan: rests on axioms or foreign (FFI) code |',
        f'| {ri("memory-safe", "memory-safe")} {ri("partial", "partial")} {ri("unproved", "unproved")} | static scan: built through the verifier but states no contracts; some targets or modules unproved; no proofs |',
        f'| {ri("pass", "proved in CI")} {ri("axioms", "axioms in CI")} {ri("partial", "partly proved in CI")} {ri("code", "code only")} {ri("fail", "fails")} {ri("timeout", "timeout")} | '
        f'CI on Linux x86-64{f" with Rattle {md_escape(tc)}" if tc else ""}: proved, proved with axioms, partly proved, builds with nothing proved, code or proofs fail, timed out |',
        f'| {ri("star", "stars")} | stars on the source repository |',
        f'| {ri("warn", "no license")} {ri("archived", "archived")} | no license file, so nobody may reuse the code yet; archived by its author |',
        "",
        "</details>",
        "",
        "## Contents",
        "",
    ]
    cells = [f'<td>{ri(c["id"], c["title"], 20)} <a href="#{anchor(c["title"])}">{h(c["title"])}</a> {len(by_cat[c["id"]])}</td>'
             for c in cats if by_cat.get(c["id"])]
    # HTML, because a Markdown table cannot go without a header row.
    lines += ["<table>"] + [f'<tr>{"".join(cells[i:i + 2])}</tr>' for i in range(0, len(cells), 2)] + ["</table>"]

    for c in cats:
        items = by_cat.get(c["id"], [])
        if not items:
            continue
        items = sorted(items, key=lambda x: (-(x["stars"] or 0), x["name"].lower()))
        lines += ["", f'## {c["title"]}', "", f'{ri(c["id"], c["title"], 20)} _{c["scope"]}_ · [browse on the site]({SITE}/c/{c["id"]}/)', ""]
        lines += [readme_entry(x) for x in items]

    lines += [
        "",
        "## How the index works",
        "",
        "- **How entries are found.** Repository, code and topic search across GitHub, the upstream issue tracker and the forks "
        "of `anthropics/rattle`. Each candidate is kept or dropped by reading its files; the first pass, with a reason for every "
        "decision, is in [`discovery/candidates.csv`](discovery/candidates.csv). A weekly scout repeats the search for what is new.",
        "- **What updates by itself.** Tags, stars, last commit, archived state and license are fetched daily; the static audit "
        "runs with them, and the CI build and proof check runs weekly. Descriptions and categories change by pull request.",
        f"- **Data for tools.** [`index.json`](index.json) (also at {SITE}/index.json) holds every entry with its build snippet, "
        "audit and CI results; its format is documented in [docs/index-json.md](docs/index-json.md). For AI agents, "
        f"[`llms.txt`]({SITE}/llms.txt) and [`llms-full.txt`]({SITE}/llms-full.txt) summarize the catalog in plain text; "
        f"Atom feeds list new projects ([`feed.xml`]({SITE}/feed.xml)), tagged releases ([`releases.xml`]({SITE}/releases.xml)) and "
        f"proofs that broke or started to pass ([`checks.xml`]({SITE}/checks.xml)), and there is a [weekly digest]({SITE}/weekly/). "
        "Other sites can [show the proof-check results](docs/statuses.md). "
        "An [MCP server](mcp-server/README.md) lets an AI assistant search the index.",
        "",
        "## Contributing",
        "",
        "Adding a project is one file, `entries/<id>.toml`, in a pull request: see [CONTRIBUTING.md](CONTRIBUTING.md). "
        f"Wrong description, dead link, or you are the author and want your project removed? [Open an issue]({SOURCE}/issues/new/choose). "
        "Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md); a listed project that looks malicious is reported "
        "as described in [SECURITY.md](SECURITY.md).",
        "",
        "## Licence",
        "",
        "The code here (`scripts/`, `web/`, `mcp-server/`, `.github/`) is [MIT](LICENSE); the entry data and descriptions (`entries/`, `data/`, "
        "this README and `index.json`) are [CC0 1.0](data/LICENSE). Listed projects keep their own licenses. Rattle and AnTT are "
        "projects of their own authors; this index is not affiliated with them.",
        "",
        f"<sub>Generated {at}. Icons: [art/icons](art/icons), built by `art/build_icons.py`.</sub>",
    ]
    # Entry lines name their ecosystem icon by reference, which is far shorter than an <img> tag on each.
    lines += ["", *(f'[{ECOS[eco]}]: {README_ICON}/{icon}.svg "{h(ECOS[eco])}"' for eco, icon in ECO_ICON.items())]
    lines += [f"[{icon.stem}]: {README_ICON}/small/{icon.name}" for icon in sorted((ROOT / README_ICON / "small").glob("*.svg"))]
    text = "\n".join(lines) + "\n"
    size = len(text.encode("utf-8"))
    if size > README_LIMIT:
        print(f"warning: README.md is {size // 1024} KiB; GitHub shows only the first {README_LIMIT // 1024} KiB")
    (ROOT / "README.md").write_text(text, encoding="utf-8")


ACTIVE = ' class="active" aria-current="page"'
SITE_ROOT = urllib.parse.urlparse(SITE).path.rstrip("/") + "/"
ECO_ICON = {"rattle": "rattle", "antt": "antt", "both": "rattle-antt"}
CI_ICON = {"proved": "pass", "axioms": "axioms", "partial": "partial", "code": "code", "proof-fail": "fail", "fail": "fail",
           "timeout": "timeout", "skip": "skip", "untested": "untested"}
CAT_TITLES = {}


def icon(name, root, duo=False):
    """A sprite icon; duo=True picks the duotone drawing, made for tiles of 40 px and up."""
    return f'<svg class="i" aria-hidden="true"><use href="{root}assets/icons.svg#{"d" if duo else "i"}-{name}"/></svg>'


def big_tile(name, root):
    return f'<div class="tile lg">{icon(name, root, duo=True)}</div>'


def page_shell(root, title, body, desc="", active=None, path=None, full=False):
    nav_items = [
        ("home", f"{root}", "Catalog"),
        ("verification", f"{root}verification/", "Verification"),
        ("compat", f"{root}compat/", "Compatibility"),
        ("authors", f"{root}u/", "Authors"),
        ("stats", f"{root}stats/", "Statistics"),
        ("about", f"{root}about/", "About"),
    ]
    nav_html = "".join(
        f'<a href="{href}"{ACTIVE if active == key else ""}>{label}</a>' for key, href, label in nav_items
    )
    canonical = f'<link rel="canonical" href="{SITE}{path}">' if path is not None else ""
    meta_desc = f'<meta name="description" content="{h(desc)}">' if desc else ""
    main = body if full else f'<div class="wrap">{body}</div>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h(title)}</title>
{meta_desc}
{canonical}
<meta name="theme-color" content="#17181a">
<meta property="og:title" content="{h(title)}">
<meta property="og:image" content="{SITE}/assets/social.png">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="preload" href="{root}assets/fonts/figtree-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{root}assets/style.css">
<link rel="alternate" type="application/atom+xml" title="Rattle Index: new entries" href="{SITE}/feed.xml">
<link rel="alternate" type="application/atom+xml" title="Rattle Index: releases" href="{SITE}/releases.xml">
</head>
<body>
<header class="top">
  <div class="wrap top-inner">
    <a class="brand" href="{root}">{REEL_SVG}<span>Rattle Index</span></a>
    <nav class="nav" aria-label="Primary">{nav_html}<a class="ext" href="{SOURCE}">{icon("git", root)}GitHub</a></nav>
  </div>
</header>
<main>{main}</main>
<footer class="foot">
  <div class="wrap foot-inner">
    <div class="foot-brand">{LOGO_SVG}<div><strong>Rattle Index</strong>Links-only catalog for Rattle and AnTT. Data CC0 1.0, code MIT.</div></div>
    <div class="foot-links">
      <a href="{root}index.json">index.json</a>
      <a href="{root}llms.txt">llms.txt</a>
      <a href="{root}feed.xml">Atom feed</a>
      <a class="btn" href="{SOURCE}/blob/main/CONTRIBUTING.md">{icon("new", root)}Add a project</a>
    </div>
  </div>
</footer>
<script src="{root}assets/app.js" defer></script>
</body>
</html>
"""


def facet(name, value, label, root, ico, count=None, checked=False):
    cnt = f"<em>{count}</em>" if count is not None else ""
    chk = " checked" if checked else ""
    return (
        f'<label class="facet"><input type="radio" name="{h(name)}" value="{h(value)}"{chk}>'
        f'<span class="f">{icon(ico, root)}<b>{h(label)}</b>{cnt}</span></label>'
    )


def crumbs(*parts):
    return '<nav class="crumbs" aria-label="Breadcrumb">' + '<span class="sep">/</span>'.join(parts) + "</nav>"


def tier_of(x):
    return (x.get("audit") or {}).get("tier") or "not-applicable"


def ci_of(x):
    return ((x.get("compat") or {}).get("linux") or {}).get("status")


def eco_badge(x, root):
    e = x["ecosystem"]
    return f'<span class="badge eco">{icon(ECO_ICON.get(e, "rattle"), root)}{h(ECOS.get(e, e))}</span>'


def kind_badge(x, root):
    k = x["kind"]
    return f'<span class="badge plain">{h(KINDS.get(k, k))}</span>'


def tier_badge(tier, root):
    if tier == "not-applicable":
        return ""
    return f'<span class="badge tier-{h(tier)}" title="Static verification tier">{icon(tier, root)}{h(TIERS.get(tier, tier))}</span>'


def ci_badge(cs, root):
    if not cs or cs == "skip":
        return ""
    return f'<span class="badge st-{h(cs)}" title="CI result on Linux x86-64">{icon(CI_ICON.get(cs, "skip"), root)}CI {h(CI_LABELS.get(cs, cs))}</span>'


def cat_tile(cat_id, root, cls="tile"):
    return f'<div class="{cls}" title="{h(CAT_TITLES.get(cat_id, cat_id))}">{icon(cat_id, root, duo=True)}</div>'


def row_html(x, root, ref_time, compact=False):
    tags = "" if compact else "".join(f'<span class="tag">{h(t)}</span>' for t in x["tags"][:4])
    side = []
    if x["stars"] is not None:
        side.append(f'<span class="fact stars" title="GitHub stars">{icon("star", root)}{x["stars"]}</span>')
    if not x["available"]:
        side.append(f'<span class="fact flag">{icon("warn", root)}unavailable</span>')
    if x["archived"]:
        side.append(f'<span class="fact flag soft">{icon("archived", root)}archived</span>')
    if not compact:
        if x["last_commit"]:
            side.append(f'<span class="fact" title="Last commit {h(x["last_commit"][:10])}">{h(ago(x["last_commit"], ref_time))}</span>')
        if x["latest_tag"]:
            side.append(f'<span class="fact mono" title="Latest tag">{h(x["latest_tag"])}</span>')
        if x["license"] == "none":
            side.append(f'<span class="fact flag">{icon("warn", root)}no license</span>')
        elif x["license"]:
            side.append(f'<span class="fact" title="License">{h(x["license"])}</span>')
        snippet = (x.get("build") or {}).get("snippet")
        if snippet:
            side.append(f'<button type="button" class="copy" data-copy="{h(snippet)}">{icon("copy", root)}Copy</button>')
    owner = owner_of(x) or ""
    meta = eco_badge(x, root) + kind_badge(x, root) + tier_badge(tier_of(x), root)
    if not compact:
        meta += ci_badge(ci_of(x), root) + f'<span class="tags">{tags}</span>'
    return f"""<article class="row">
  {cat_tile(x["category"], root)}
  <div class="row-main">
    <h3 class="row-title"><a href="{root}e/{h(x['id'])}/">{h(x['name'])}</a><span class="row-owner">{h(owner)}</span></h3>
    <p class="row-desc">{h(x['description'])}</p>
    <div class="row-meta">{meta}</div>
  </div>
  <div class="row-side">{"".join(side)}</div>
</article>"""


def home_page(cats, entries, ref_time, authors):
    n_total = len(entries)
    n_clean = sum(1 for x in entries if tier_of(x) in ("end-to-end", "antt-proved"))
    n_ci = sum(1 for x in entries if ci_of(x) in ("proved", "axioms"))

    eco_counts = {k: sum(1 for x in entries if x["ecosystem"] == k) for k in ECOS}
    tier_counts = {}
    for x in entries:
        t = tier_of(x)
        tier_counts[t] = tier_counts.get(t, 0) + 1
    kind_counts = {k: sum(1 for x in entries if x["kind"] == k) for k in KINDS}
    cat_counts = {}
    for x in entries:
        cat_counts[x["category"]] = cat_counts.get(x["category"], 0) + 1

    eco_f = facet("eco", "", "All ecosystems", "", "grid", n_total, True) + "".join(
        facet("eco", k, v, "", ECO_ICON[k], eco_counts[k]) for k, v in ECOS.items() if eco_counts[k]
    )
    tier_f = facet("tier", "", "Any tier", "", "shield", n_total, True) + "".join(
        facet("tier", k, TIERS[k], "", k, tier_counts.get(k, 0)) for k in TIER_ORDER if tier_counts.get(k, 0)
    )
    kind_f = facet("kind", "", "All kinds", "", "grid", n_total, True) + "".join(
        facet("kind", k, v, "", k, kind_counts[k]) for k, v in KINDS.items() if kind_counts[k]
    )
    cat_f = facet("cat", "", "All categories", "", "grid", n_total, True) + "".join(
        facet("cat", c["id"], c["title"], "", c["id"], cat_counts.get(c["id"], 0))
        for c in cats if cat_counts.get(c["id"], 0)
    )
    initial_rows = "".join(row_html(x, "", ref_time) for x in entries[:24])

    newest = sorted((x for x in entries if x.get("created")), key=lambda x: x["created"], reverse=True)[:4]
    recent = "".join(
        f'<a class="card" href="e/{h(x["id"])}/">{cat_tile(x["category"], "")}'
        f'<div><div class="card-name">{h(x["name"])}</div><p class="card-desc">{h(x["description"])}</p>'
        f'<div class="card-when">{h(owner_of(x) or "")} &middot; {h(x["created"][:10])}</div></div></a>'
        for x in newest
    )
    cat_grid = "".join(
        f'<a href="c/{h(c["id"])}/">{cat_tile(c["id"], "")}<span>{h(c["title"])}</span><em>{cat_counts.get(c["id"], 0)}</em></a>'
        for c in cats if cat_counts.get(c["id"], 0)
    )

    body = f"""
<div class="wrap">
  <section class="hero">
    <div class="hero-text">
      <h1>Every Rattle crate and AnTT proof, statically audited.</h1>
      <p class="lede">Crates, formal models, proof libraries, toolchains, editor support and programs built for <a href="https://github.com/anthropics/rattle">Rattle</a> and its proof assistant AnTT. Each entry links to its author's repository and shows what was actually proved.</p>
      <div class="searchbox" role="search">
        {icon("search", "")}
        <label class="sr" for="q">Search the catalog</label>
        <input id="q" type="search" placeholder="Search crates, tags, owners" autocomplete="off" spellcheck="false">
        <kbd title="Press / to search">/</kbd>
      </div>
      <dl class="figures">
        <div><dt>projects</dt><dd>{n_total}</dd></div>
        <div><dt>authors</dt><dd>{len(authors)}</dd></div>
        <div title="Static scan of the source: contracts and no escape hatches found"><dt>clean in static scan</dt><dd>{n_clean}</dd></div>
        <div title="Proofs accepted by the compiler in the compatibility run"><dt>proof-checked in CI</dt><dd>{n_ci}</dd></div>
      </dl>
    </div>
    <div class="hero-mark" aria-hidden="true">{LOGO_SVG}</div>
  </section>
</div>

<div class="wrap">
  <section class="section">
    <div class="section-head"><h2>Newest projects</h2><p>By repository creation date &middot; <a href="feed.xml">Atom feed</a></p></div>
    <div class="recent">{recent}</div>
  </section>

  <div class="catalog" id="catalog">
    <button type="button" class="btn filters-toggle" id="filters-toggle" aria-expanded="false" aria-controls="facets">{icon("filter", "")}Filters</button>
    <aside class="facets" id="facets" aria-label="Filters">
      <section class="facet-group"><h2>Ecosystem</h2>{eco_f}</section>
      <section class="facet-group"><h2>Verification</h2>{tier_f}</section>
      <section class="facet-group"><h2>Kind</h2>{kind_f}</section>
      <section class="facet-group"><h2>Properties</h2>
        <div class="checks">
          <label><input type="checkbox" id="has-build"> Has Bazel / AnTT snippet</label>
          <label><input type="checkbox" id="pure"> No foreign shims</label>
          <label><input type="checkbox" id="tagged"> Tagged release</label>
          <label><input type="checkbox" id="licensed"> Open license</label>
        </div>
      </section>
      <section class="facet-group"><h2>Category</h2>{cat_f}</section>
    </aside>

    <div>
      <div class="toolbar">
        <div id="count" class="count"><strong>{n_total}</strong> entries</div>
        <label class="sort" for="sort">Sort
          <select id="sort">
            <option value="stars">Most stars</option>
            <option value="updated">Recently updated</option>
            <option value="tier">Verification tier</option>
            <option value="name">Name</option>
          </select>
        </label>
        <button type="button" class="btn" id="reset">Reset</button>
      </div>
      <div id="cards" class="results" data-per-page="24">{initial_rows}</div>
      <div id="empty" class="empty" hidden>No projects match the current filters.</div>
      <div id="pager" class="pager"></div>
    </div>
  </div>

  <section class="section">
    <div class="section-head"><h2>Browse by category</h2><p>{len(cat_counts)} categories</p></div>
    <div class="cat-grid">{cat_grid}</div>
  </section>
</div>
"""
    return page_shell("", "Rattle Index: Rattle & AnTT Package and Proof Catalog", body,
                      desc="Searchable catalog of Rattle crates, AnTT proof libraries, formal models and tools.",
                      active="home", path="/", full=True)


def find_similar(x, entries, limit=4):
    x_tags = set(x["tags"])
    scored = []
    for o in entries:
        if o["id"] == x["id"]:
            continue
        sc = (3 if o["category"] == x["category"] else 0) + (2 if o["ecosystem"] == x["ecosystem"] else 0)
        sc += 2 * len(x_tags & set(o["tags"]))
        if sc > 0:
            scored.append((sc, o["stars"] or 0, o))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return [o for _, _, o in scored[:limit]]


def panel(title, ico, root, inner, body=True):
    content = f'<div class="panel-body">{inner}</div>' if body else inner
    return f'<section class="panel"><h2>{icon(ico, root)}{title}</h2>{content}</section>'


def commit_link(repo, commit):
    if not commit:
        return '<span class="na">not recorded</span>'
    return f'<a href="{h(repo)}/commit/{h(commit)}"><code>{h(commit[:10])}</code></a>' if repo else f"<code>{h(commit[:10])}</code>"


def ci_cell(status, root):
    return ci_badge(status, root).replace("CI ", "")


def check_history_panel(x, checks_doc, root):
    """Every result the CI recorded for a project, newest first, with what changed between them."""
    rows = ((checks_doc.get("entries") or {}).get(x["id"]) or {}).get("linux") or []
    if not rows:
        return ""
    trs = []
    for i in range(len(rows) - 1, -1, -1):
        r = rows[i]
        c = checks.change(rows[i - 1], r) if i else None
        what = f"{CHANGE_LABELS[c[0]]} ({c[1]})" if c else ("First check" if not i else "")
        when = r["first"][:10] + (f" to {r['last'][:10]}" if r["last"][:10] != r["first"][:10] else "")
        if r.get("run_url"):
            when = f'<a href="{h(r["run_url"])}">{h(when)}</a>'
        trs.append(f'<tr><td class="d">{when}</td><td>{ci_cell(r["status"], root)}</td><td>{commit_link(x.get("repo"), r.get("commit"))}</td>'
                   f"<td><code>{h(r.get('toolchain') or '')}</code></td><td>{h(what)}</td></tr>")
    return panel("Check history", "chart", root,
                 '<div class="table-wrap"><table><thead><tr><th>Checked</th><th>Result</th><th>Commit</th><th>Rattle</th><th>Change</th></tr></thead>'
                 f'<tbody>{"".join(trs)}</tbody></table></div>'
                 '<p class="cnote feed-note"><a href="checks.xml">Subscribe to this project\'s changes</a>, or '
                 f'<a href="{SOURCE}/blob/main/docs/statuses.md#hear-when-your-proofs-break">get an issue when its proofs break</a>.</p>', body=False)


def entry_page(x, cats_by_id, entries, ref_time, tags_doc, swh_doc, checks_doc):
    R = "../../"
    cat = cats_by_id[x["category"]]
    owner = owner_of(x)
    audit = x.get("audit") or {}
    tier = tier_of(x)
    build = x.get("build") or {}
    snippet = build.get("snippet")

    snippet_html = ""
    if snippet:
        snippet_html = panel(f"Install with {h(SYSTEMS.get(build.get('system'), build.get('system')))}", "terminal", R, f"""<div class="snippet-box">
    <button type="button" class="copy" data-copy="{h(snippet)}">{icon("copy", R)}Copy</button>
    <pre><code>{h(snippet)}</code></pre>
  </div>""")

    passport_html = ""
    if audit:
        flags = []
        if audit.get("proved_false_targets"):
            flags.append(f"<li><strong>proved = False targets:</strong> {', '.join(h(t) for t in audit['proved_false_targets'])}</li>")
        if audit.get("unproved_modules"):
            flags.append(f"<li><strong>unproved modules:</strong> {', '.join(h(t) for t in audit['unproved_modules'])}</li>")
        if audit.get("axioms"):
            flags.append(f"<li><strong>AnTT axioms:</strong> {', '.join(h(t) for t in audit['axioms'][:12])}</li>")
        if audit.get("has_foreign_shims") or (x.get("native") or {}).get("foreign_shims"):
            flags.append("<li><strong>Foreign FFI shims:</strong> links external C or Rust code (treated as an axiom by Rattle).</li>")
        if audit.get("has_rust_dialect"):
            flags.append("<li><strong>Rust dialect:</strong> uses <code>#![dialect(Rust)]</code> or <code>.rs</code> files.</li>")
        if audit.get("partial_fns"):
            flags.append(f"<li><strong>Partial functions:</strong> {audit['partial_fns']} marked <code>#[partial]</code>: "
                         "their contracts hold only if they terminate.</li>")
        if audit.get("holes"):
            flags.append(f"<li><strong>Open holes (?):</strong> {audit['holes']} detected in <code>.antt</code> files.</li>")
        if not flags and tier != "not-applicable":
            flags.append("<li>No <code>proved = False</code>, <code>unproved</code> lists, foreign shims or AnTT axioms found by the static scan.</li>")
        if tier != "not-applicable":
            flags.append("<li>This is a static scan of the source, not a proof check: see <em>CI build &amp; proof check</em> "
                         "for what the compiler accepted in CI.</li>")

        folders = [name for name, key in (("specs/", "has_specs"), ("proofs/", "has_proofs"), ("lemmas/", "has_lemmas")) if audit.get(key)]
        ref_note = f" &middot; at <code>{h(audit['audited_ref'])}</code>" if audit.get("audited_ref") else ""
        passport_html = panel(f"Verification passport &middot; static audit{ref_note}", "shield", R, f"""<div class="badges">
    {tier_badge(tier, R)}
    {"".join(f'<span class="badge">{icon("formal-models", R)}{f}</span>' for f in folders)}
  </div>
  <div class="passport-grid">
    <div class="pstat"><strong>{audit.get('rt_files', 0)}</strong><span>.rt files</span></div>
    <div class="pstat"><strong>{audit.get('rs_dialect_files', 0)}</strong><span>Rust-dialect .rs</span></div>
    <div class="pstat"><strong>{audit.get('antt_files', 0)}</strong><span>.antt files</span></div>
    <div class="pstat"><strong>{audit.get('bazel_files', 0)}</strong><span>BUILD files</span></div>
    <div class="pstat"><strong>{audit.get('contract_clauses', 0)}</strong><span>Contract clauses</span></div>
    <div class="pstat"><strong>{audit.get('partial_fns', 0)}</strong><span>Partial fns</span></div>
  </div>
  <h3>Trust assumptions &amp; notes</h3>
  <ul>{"".join(flags)}</ul>""")

    contracts_html = ""
    if audit and audit.get("pub_fns"):
        n, k = audit["pub_fns"], audit.get("pub_fns_specified", 0)
        pct = round(100 * k / n) if n else 0
        items = []
        for c in audit.get("contracts") or []:
            part = ' <span class="badge">#[partial]</span>' if c.get("partial") else ""
            lis = "".join(
                f'<li><span class="ck">{h(cl["kind"])}{(" " + h(cl["label"])) if cl.get("label") else ""}</span>'
                f'<code>{h(cl["text"])}</code></li>'
                for cl in c["clauses"]
            )
            items.append(f'<div class="contract"><h4><code>fn {h(c["fn"])}</code>{part}'
                         f'<span class="cfile">{h(c["file"])}</span></h4><ul>{lis}</ul></div>')
        more = ""
        if k > len(items):
            more = f'<p class="cnote">Showing {len(items)} of {k} specified functions, shallowest files first.</p>'
        body = (f'<p class="cnote"><strong>{k}</strong> of <strong>{n}</strong> public functions ({pct}%) state a '
                "contract. These are the properties the author asks the prover to check; whether it accepted them "
                "is shown under <em>CI build &amp; proof check</em>.</p>" + "".join(items) + more)
        contracts_html = panel("What it claims &middot; public API contracts", "formal-models", R, body)

    deps_html = ""
    by_id = {y["id"]: y for y in entries}
    if x.get("deps") or x.get("used_by"):
        def dep_row(i, via=""):
            y = by_id[i]
            return (f'<li><a href="{R}e/{h(i)}/">{h(y["name"])}</a> <span class="cfile">{h(owner_of(y) or "")}</span> '
                    f'{tier_badge(tier_of(y), R) or ""}{(" <span class=cnote>" + h(via) + "</span>") if via else ""}</li>')
        parts = []
        tc = x.get("trust_closure")
        if tc:
            names = ", ".join(f'<a href="{R}e/{h(i)}/">{h(by_id[i]["name"])}</a>' for i in tc["from"])
            parts.append(f'<p class="cnote"><strong>Inherited trust:</strong> through its dependencies this project also '
                         f'rests on {names}, whose static tier is {tier_badge(tc["tier"], R)}. Its own tier describes '
                         "only its own code.</p>")
        elif x.get("deps"):
            n = len(x.get("transitive_deps") or [])
            parts.append(f'<p class="cnote">All {n} indexed project{"s" if n != 1 else ""} it depends on, directly or '
                         "not, are at least as strong in the static scan as this one.</p>")
        if x.get("deps"):
            parts.append("<h3>Depends on</h3><ul class=\"deplist\">" + "".join(dep_row(d["id"], d["via"]) for d in x["deps"]) + "</ul>")
        if x.get("used_by"):
            parts.append("<h3>Used by</h3><ul class=\"deplist\">" + "".join(dep_row(i) for i in sorted(x["used_by"])) + "</ul>")
        deps_html = panel("Dependencies &amp; trust", "deps", R, "".join(parts))

    compat_html = ""
    c_linux = ((x.get("compat") or {}).get("linux"))
    if c_linux:
        note = c_linux.get("detail") or c_linux.get("reason")
        rows = [f"<dt>Status</dt><dd>{ci_badge(c_linux['status'], R) or h(c_linux['status'])}</dd>"]
        if c_linux.get("stage"):
            rows.append(f"<dt>Stage</dt><dd><code>{h(c_linux['stage'])}</code></dd>")
        if c_linux.get("toolchain"):
            rows.append(f"<dt>Toolchain</dt><dd><code>{h(c_linux['toolchain'])}</code></dd>")
        if c_linux.get("commit"):
            rows.append(f"<dt>Commit</dt><dd><code>{h(c_linux['commit'][:12])}</code></dd>")
        if c_linux.get("proof_checked_at"):
            rows.append(f"<dt>Proofs checked</dt><dd>{h(c_linux['proof_checked_at'][:10])}</dd>")
        excluded = (c_linux.get("proved_false_targets") or []) + (c_linux.get("unproved_modules") or [])
        if excluded:
            rows.append(f"<dt>Not proved</dt><dd>{', '.join(f'<code>{h(t)}</code>' for t in excluded)}</dd>")
        if c_linux.get("generated_build"):
            rows.append("<dt>Build files</dt><dd>written by the index: the project has no Bazel files</dd>")
        if note:
            rows.append(f"<dt>Note</dt><dd>{h(note)}</dd>")
        compat_html = panel("CI build &amp; proof check &middot; Linux x86-64", "compilers-and-vms", R,
                            f'<dl class="kv">{"".join(rows)}</dl>', body=False)

    tag_hist = (tags_doc.get("entries") or {}).get(x["id"]) or {}
    tags_html = ""
    if tag_hist:
        rows = "".join(
            f"<tr><td><code>{h(t)}</code></td><td><code>{h(rec.get('commit', '')[:10])}</code></td><td>{h(rec.get('date') or rec.get('first_seen') or '')}</td></tr>"
            for t, rec in list(tag_hist.items())[:12]
        )
        tags_html = panel("Tag history", "tag", R,
                          f'<div class="table-wrap"><table><thead><tr><th>Tag</th><th>Commit</th><th>Date</th></tr></thead><tbody>{rows}</tbody></table></div>',
                          body=False)

    similar = find_similar(x, entries)
    sim_html = ""
    if similar:
        sim_html = panel("Related projects", "networking", R,
                         f'<div class="results compact">{"".join(row_html(o, R, ref_time, compact=True) for o in similar)}</div>',
                         body=False)

    swh = (swh_doc.get("entries") or {}).get(x["id"])
    swh_row = ""
    if swh and swh.get("status") == "archived" and swh.get("snapshot"):
        swh_url = f"https://archive.softwareheritage.org/browse/snapshot/{swh['snapshot']}/directory/"
        swh_row = f'<dt>Archive</dt><dd><a href="{h(swh_url)}">Software Heritage</a> ({h(swh.get("last_visit", "")[:10])})</dd>'

    owner_link = f'<a href="{R}u/{h(owner.lower())}/">{h(owner)}</a>' if owner else "N/A"
    fork_row = f"<dt>Fork changes</dt><dd>{h(x['upstream_fork'])}</dd>" if x.get("upstream_fork") else ""
    plats = ", ".join(x["platforms"]) if x["platforms"] else "unstated"
    badge_md = f"[![Rattle Index]({SITE}/badge/{x['id']}.svg)]({SITE}/e/{x['id']}/)"
    lic = h(x["license"] or "unknown") if x["license"] != "none" else '<span class="flag">none</span>'

    body = f"""
{crumbs(f'<a href="{R}">Catalog</a>', f'<a href="{R}c/{h(x["category"])}/">{h(cat["title"])}</a>', h(x['name']))}
<header class="entry-head">
  {cat_tile(x["category"], R, "tile lg")}
  <div>
    <div class="badges">{eco_badge(x, R)}{kind_badge(x, R)}{tier_badge(tier, R)}{ci_badge(ci_of(x), R)}</div>
    <h1>{h(x['name'])}</h1>
    <p class="entry-owner">by {owner_link} &middot; <a href="{R}c/{h(x['category'])}/">{h(cat['title'])}</a></p>
    <p class="lead">{h(x['description'])}</p>
    <div class="tags">{"".join(f'<span class="tag">{h(t)}</span>' for t in x['tags'])}</div>
    <div class="actions">
      <a class="btn primary" href="{h(x['url'])}">{icon("external", R)}Open repository</a>
      <a class="btn" href="{SOURCE}/edit/main/entries/{h(x['id'])}.toml">{icon("edit", R)}Edit entry</a>
    </div>
  </div>
</header>

<div class="detail-grid">
  <div>
    {snippet_html}
    {passport_html}
    {contracts_html}
    {deps_html}
    {compat_html}
    {check_history_panel(x, checks_doc, R)}
    {tags_html}
    {sim_html}
  </div>
  <aside>
    {panel("Details", "info", R, f'''<dl class="kv">
        <dt>Owner</dt><dd>{owner_link}</dd>
        <dt>Category</dt><dd><a href="{R}c/{h(x['category'])}/">{h(cat['title'])}</a></dd>
        <dt>Stars</dt><dd>{x['stars'] if x['stars'] is not None else 'N/A'}</dd>
        <dt>License</dt><dd>{lic}</dd>
        <dt>Latest tag</dt><dd>{h(x['latest_tag'] or 'untagged')}</dd>
        <dt>Last commit</dt><dd>{h((x['last_commit'] or '')[:10] or 'N/A')}</dd>
        <dt>Platforms</dt><dd>{h(plats)}</dd>
        <dt>Foreign shims</dt><dd>{'yes' if x['native']['foreign_shims'] else 'no'}</dd>
        {fork_row}
        {swh_row}
      </dl>''', body=False)}
    {panel("README badge", "tag", R, f'''<p><img src="{R}badge/{h(x['id'])}.svg" alt="Rattle Index badge"></p>
      <div class="snippet-box">
        <button type="button" class="copy" data-copy="{h(badge_md)}">{icon("copy", R)}Copy</button>
        <pre><code>{h(badge_md)}</code></pre>
      </div>''')}
  </aside>
</div>
"""
    return page_shell(R, f"{x['name']} | Rattle Index", body, desc=x["description"], path=f"/e/{x['id']}/")


def page_head(title, text, tile=""):
    return f'<section class="page-head">{tile}<div><h1>{title}</h1><p>{text}</p></div></section>'


def controls(root, input_id, placeholder, selects, count_id, count):
    return (
        f'<section class="controls"><div class="search">{icon("search", root)}'
        f'<input id="{input_id}" type="search" placeholder="{h(placeholder)}" aria-label="Filter"></div>'
        f'{selects}<span id="{count_id}" class="count">{count} entries</span></section>'
    )


ECO_OPTS = '<option value="">All ecosystems</option><option value="rattle">Rattle</option><option value="antt">AnTT</option><option value="both">Rattle + AnTT</option>'


def name_cell(x, root):
    return f'<td><a class="name" href="{root}e/{h(x["id"])}/">{icon(x["category"], root)}<strong>{h(x["name"])}</strong></a></td>'


def verification_page(entries):
    R = "../"
    rows = []
    for x in entries:
        a = x.get("audit") or {}
        tier = tier_of(x)
        assumptions = []
        if a.get("proved_false_targets"):
            assumptions.append(f"proved=False ({len(a['proved_false_targets'])})")
        if a.get("unproved_modules"):
            assumptions.append(f"unproved ({len(a['unproved_modules'])})")
        if a.get("axioms"):
            assumptions.append(f"axioms ({len(a['axioms'])})")
        if a.get("has_foreign_shims") or (x.get("native") or {}).get("foreign_shims"):
            assumptions.append("foreign shims")
        if a.get("has_rust_dialect"):
            assumptions.append("Rust dialect")
        if a.get("partial_fns"):
            assumptions.append(f"#[partial] ({a['partial_fns']})")
        if x.get("trust_closure"):
            assumptions.append(f"inherits {TIERS.get(x['trust_closure']['tier'], x['trust_closure']['tier'])} via dependencies")
        text = f"{x['name']} {x['id']} {x['description']} {' '.join(x['tags'])} {tier}"
        tb = tier_badge(tier, R) or '<span class="na">N/A</span>'
        rows.append(
            f'<tr data-text="{h(text)}" data-eco="{h(x["ecosystem"])}" data-tier="{h(tier)}" data-kind="{h(x["kind"])}">'
            f"{name_cell(x, R)}<td>{eco_badge(x, R)}</td><td>{tb}</td>"
            f'<td class="n">{a.get("rt_files", 0)} / {a.get("antt_files", 0)}</td>'
            f'<td class="n">{a.get("contract_clauses", 0)}</td>'
            f'<td class="n">{(str(a.get("pub_fns_specified", 0)) + " / " + str(a["pub_fns"])) if a.get("pub_fns") else "–"}</td>'
            f'<td>{h(", ".join(assumptions) or "none detected")}</td></tr>'
        )
    tier_opts = "".join(f'<option value="{k}">{v}</option>' for k, v in TIERS.items())
    kind_opts = "".join(f'<option value="{k}">{v}</option>' for k, v in KINDS.items())
    sels = (f'<select id="ve" aria-label="Ecosystem">{ECO_OPTS}</select>'
            f'<select id="vt" aria-label="Tier"><option value="">All tiers</option>{tier_opts}</select>'
            f'<select id="vk" aria-label="Kind"><option value="">All kinds</option>{kind_opts}</select>')
    body = f"""
{page_head("Verification matrix", "Static audit of Rattle and AnTT repositories: detects <code>proved = False</code>, <code>unproved</code> module lists, foreign FFI shims, Rust dialect usage, AnTT axioms and contract clauses without running the compiler.", big_tile("verification-and-auditing", R))}
{controls(R, "vq", "Filter by project, tag or assumption", sels, "verif-table-count", len(entries))}
<div class="table-wrap">
  <table id="verif-table">
    <thead><tr><th>Project</th><th>Ecosystem</th><th>Static tier</th><th class="n">.rt / .antt</th><th class="n">Clauses</th><th class="n" title="Public functions with a contract / all public functions">Specified API</th><th>Assumptions / notes</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
</div>
"""
    return page_shell(R, "Verification Matrix | Rattle Index", body, active="verification", path="/verification/")


UPSTREAM = "https://github.com/anthropics/rattle"
BLAME = {"compiler": "Rattle", "commit": "its own commit", "both": "Rattle or its own commit", "recheck": "neither: only rechecked",
         "unknown": "unknown"}


def compiler_name(rel):
    """How to call a compiler: the versions of the packages it came in, and its commit."""
    versions = ", ".join(rel["toolchains"])
    c = rel.get("compiler")
    link = f'<a href="{UPSTREAM}/commit/{h(c)}"><code>{h(c[:10])}</code></a>' if c else ""
    return " ".join(p for p in (h(versions), link) if p)


def releases_html(entries, checks_doc, root):
    """How the index fared with each Rattle compiler, and which projects the newest one broke."""
    by_id = {x["id"]: x for x in entries}
    rels = checks.releases(checks_doc)
    if not rels:
        return ""
    rows = []
    for i in range(len(rels) - 1, -1, -1):
        rel, n = rels[i], rels[i]["counts"]
        ours = sum(1 for b in rel["broke"] if b["blame"] == "compiler")
        change = f"{len(rel['broke'])} broke, {ours} of them because of Rattle; {len(rel['fixed'])} fixed" if i else "first one checked"
        rows.append(f'<tr><td>{compiler_name(rel)}</td><td class="d">{h(rel["first"][:10])}</td><td class="n">{sum(n.values())}</td>'
                    + f'<td class="n">{sum(n.get(s, 0) for s in checks.PROVED)}</td><td class="n">{sum(n.get(s, 0) for s in checks.FAILED)}</td>'
                    + f"<td>{h(change)}</td></tr>")
    out = panel("Rattle versions", "tag", root,
                '<div class="table-wrap"><table><thead><tr><th>Rattle</th><th>First checked</th><th class="n">Checked</th>'
                f'<th class="n">Proofs pass</th><th class="n">Fail</th><th>Change</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>', body=False)
    if len(rels) < 2:
        return out
    trs = []
    order = {"compiler": 0, "both": 1, "unknown": 2, "commit": 3, "recheck": 4}
    for what, items in (("broke", rels[-1]["broke"]), ("fixed", rels[-1]["fixed"])):
        for b in sorted(items, key=lambda b: (order[b["blame"]], b["id"])):
            x = by_id.get(b["id"])
            if x:
                trs.append(f'<tr>{name_cell(x, root)}<td><span class="badge st-{CHANGE_CI[what]}">{h(CHANGE_LABELS[what])}</span></td>'
                           f"<td>{h(BLAME[b['blame']])}</td><td>{ci_cell(b['from'], root)} {ci_cell(b['to'], root)}</td>"
                           f"<td>{ci_cell(b['now'], root)}</td><td>{commit_link(x.get('repo'), b['commit'])}</td></tr>")
    if trs:
        title = f"From Rattle {h(', '.join(rels[-2]['toolchains']))} to {h(', '.join(rels[-1]['toolchains']))}"
        out += panel(title, "chart", root,
                     '<div class="table-wrap"><table><thead><tr><th>Project</th><th>Change</th><th>Because of</th><th>Before and after</th>'
                     f'<th>Now</th><th>Commit</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>', body=False)
    return out


def changes_html(entries, checks_doc, history_doc, root):
    """The latest proofs that broke or started to pass, and how many projects passed in each run."""
    by_id = {x["id"]: x for x in entries}
    trs = []
    for ev in [ev for ev in checks.events(checks_doc) if ev["id"] in by_id][:25]:
        x = by_id[ev["id"]]
        trs.append(f'<tr>{name_cell(x, root)}<td class="d">{h(ev["at"][:10])}</td>'
                   f'<td><span class="badge st-{CHANGE_CI[ev["kind"]]}">{h(CHANGE_LABELS[ev["kind"]])}</span></td>'
                   f"<td>{ci_cell(ev['old']['status'], root)} {ci_cell(ev['new']['status'], root)}</td>"
                   f"<td>{commit_link(x.get('repo'), ev['new'].get('commit'))}</td><td>{h(ev['cause'])}</td></tr>")
    out = ""
    if trs:
        out += panel("What changed", "chart", root,
                     '<div class="table-wrap"><table><thead><tr><th>Project</th><th>Date</th><th>Change</th><th>Before and after</th>'
                     f'<th>Commit</th><th>Cause</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>', body=False)
    runs = [r for r in (history_doc.get("runs") or []) if any((r.get("counts") or {}).get(s) for s in checks.PROVED)][-12:]
    if runs:
        rows = "".join(
            "<tr><td>" + (f'<a href="{h(r["run_url"])}">{h(r["ran_at"][:10])}</a>' if r.get("run_url") else h(r["ran_at"][:10])) + "</td>"
            + "".join(f'<td class="n">{r["counts"].get(s, 0)}</td>' for s in ("proved", "axioms", "partial", "code", "proof-fail", "fail", "timeout"))
            + f"<td><code>{h(r.get('toolchain') or '')}</code></td></tr>" for r in reversed(runs))
        out += panel("Runs", "compilers-and-vms", root,
                     '<div class="table-wrap"><table><thead><tr><th>Date</th><th class="n">Proved</th><th class="n">With axioms</th>'
                     '<th class="n">Partly</th><th class="n">Code only</th><th class="n">Proofs fail</th><th class="n">Fail</th>'
                     f'<th class="n">Timeout</th><th>Rattle</th></tr></thead><tbody>{rows}</tbody></table></div>', body=False)
    return out


def compat_page(entries, compat_doc, checks_doc, history_doc):
    R = "../"
    tc = compat_doc.get("toolchain") or "not yet run"
    ran = compat_doc.get("ran_at") or "never"
    rows = []
    for x in entries:
        c = (x.get("compat") or {}).get("linux") or {}
        st = c.get("status") or "untested"
        detail = c.get("detail") or c.get("reason") or ""
        text = f"{x['name']} {x['id']} {st} {detail}"
        sb = ci_badge(st, R).replace("CI ", "") or f'<span class="badge">{icon(CI_ICON.get(st, "skip"), R)}{h(st)}</span>'
        rows.append(
            f'<tr data-text="{h(text)}" data-eco="{h(x["ecosystem"])}" data-st="{h(st)}" data-kind="{h(x["kind"])}">'
            f"{name_cell(x, R)}<td>{eco_badge(x, R)}</td><td>{h(KINDS.get(x['kind'], x['kind']))}</td>"
            f"<td>{sb}</td><td><code>{h(c.get('stage') or '')}</code></td><td>{h(detail[:160])}</td></tr>"
        )
    sels = (f'<select id="ce" aria-label="Ecosystem">{ECO_OPTS}</select>'
            '<select id="cs" aria-label="Status"><option value="">All statuses</option><option value="proved">proved</option>'
            '<option value="axioms">axioms</option><option value="partial">partly proved</option><option value="code">code</option>'
            '<option value="proof-fail">proofs fail</option><option value="fail">fail</option>'
            '<option value="timeout">timeout</option><option value="skip">skip</option><option value="untested">untested</option></select>')
    body = f"""
{page_head("Build &amp; proof compatibility", f"Automated Linux x86-64 checks using a precompiled Rattle toolchain and AnTT checker. Toolchain <code>{h(tc)}</code>, last run <code>{h(ran)}</code>.", big_tile("compilers-and-vms", R))}
{releases_html(entries, checks_doc, R)}
{changes_html(entries, checks_doc, history_doc, R)}
<p class="cnote">Follow this page with the <a href="{R}checks.xml">feed of every change</a> or the <a href="{R}weekly/">weekly digest</a>.</p>
{controls(R, "cq", "Filter compatibility results", sels, "compat-table-count", len(entries))}
<div class="table-wrap">
  <table id="compat-table">
    <thead><tr><th>Project</th><th>Ecosystem</th><th>Kind</th><th>Linux x86-64</th><th>Stage</th><th>Detail / reason</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
</div>
"""
    return page_shell(R, "Compatibility | Rattle Index", body, active="compat", path="/compat/")


def category_page(c, entries, ref_time):
    R = "../../"
    items = [x for x in entries if x["category"] == c["id"]]
    body = f"""
{crumbs(f'<a href="{R}">Catalog</a>', h(c['title']))}
{page_head(h(c['title']), f"{h(c['scope'])} {len(items)} projects.", cat_tile(c["id"], R, "tile lg"))}
<div class="results">{"".join(row_html(x, R, ref_time) for x in items)}</div>
"""
    return page_shell(R, f"{c['title']} | Rattle Index", body, desc=c["scope"], path=f"/c/{c['id']}/")


def collect_authors(entries):
    by_owner = {}
    for x in entries:
        o = owner_of(x)
        if not o:
            continue
        rec = by_owner.setdefault(o.lower(), {"name": o, "entries": [], "stars": 0})
        rec["entries"].append(x)
        rec["stars"] += x["stars"] or 0
    return sorted(by_owner.values(), key=lambda g: (-len(g["entries"]), -g["stars"], g["name"].lower()))


def authors_page(authors):
    R = "../"
    rows = "".join(
        f'<tr data-text="{h(g["name"])}">'
        f'<td><a class="name" href="{h(g["name"].lower())}/">{icon("user", R)}<strong>{h(g["name"])}</strong></a></td>'
        f'<td class="n">{len(g["entries"])}</td>'
        f'<td class="n">{g["stars"]}</td>'
        f'<td>{", ".join(h(x["name"]) for x in g["entries"][:4])}</td></tr>'
        for g in authors
    )
    body = f"""
{page_head("Authors &amp; organizations", f"{len(authors)} contributors building in Rattle and AnTT.", big_tile("users", R))}
{controls(R, "aq", "Filter authors", "", "authors-table-count", len(authors))}
<div class="table-wrap"><table id="authors-table"><thead><tr><th>Author</th><th class="n">Projects</th><th class="n">Total stars</th><th>Notable projects</th></tr></thead><tbody>{rows}</tbody></table></div>
"""
    return page_shell(R, "Authors | Rattle Index", body, active="authors", path="/u/")


def author_page(g, ref_time):
    R = "../../"
    gh = f'<a href="https://github.com/{h(g["name"])}">GitHub profile</a>'
    text = f"{len(g['entries'])} indexed project(s), {g['stars']} total GitHub stars. {gh}"
    body = f"""
{crumbs(f'<a href="{R}">Catalog</a>', f'<a href="{R}u/">Authors</a>', h(g['name']))}
{page_head(h(g['name']), text, big_tile("user", R))}
<div class="results">{"".join(row_html(x, R, ref_time) for x in g['entries'])}</div>
"""
    return page_shell(R, f"{g['name']} | Rattle Index", body, path=f"/u/{g['name'].lower()}/")


def stats_page(cats, entries, authors):
    R = "../"
    tier_counts, eco_counts, lic_counts, cat_counts = {}, {}, {}, {}
    for x in entries:
        t = tier_of(x)
        tier_counts[t] = tier_counts.get(t, 0) + 1
        eco_counts[x["ecosystem"]] = eco_counts.get(x["ecosystem"], 0) + 1
        lic = x["license"] or "unknown"
        lic_counts[lic] = lic_counts.get(lic, 0) + 1
        cat_counts[x["category"]] = cat_counts.get(x["category"], 0) + 1
    total = max(1, len(entries))

    def table(head, pairs, ok=()):
        top = max([v for _, _, v in pairs] or [1])
        rows = "".join(
            f'<tr><td><span class="name">{icon(ico, R) if ico else ""}{h(k)}</span></td><td class="n">{v}</td><td class="n">{100 * v / total:.0f}%</td>'
            f'<td style="width:36%"><div class="meter{" ok" if k in ok else ""}"><i style="width:{100 * v / top:.1f}%"></i></div></td></tr>'
            for k, ico, v in pairs
        )
        return f'<div class="table-wrap"><table><thead><tr><th>{head}</th><th class="n">Count</th><th class="n">Share</th><th></th></tr></thead><tbody>{rows}</tbody></table></div>'

    tiers = [(TIERS.get(k, k), k if k != "not-applicable" else "unproved", v) for k, v in sorted(tier_counts.items(), key=lambda kv: -kv[1])]
    ecos = [(ECOS.get(k, k), ECO_ICON.get(k), v) for k, v in sorted(eco_counts.items(), key=lambda kv: -kv[1])]
    lics = [(k, "warn" if k == "none" else "license", v) for k, v in sorted(lic_counts.items(), key=lambda kv: -kv[1])[:8]]
    titles = {c["id"]: c["title"] for c in cats}
    catp = [(titles.get(k, k), k, v) for k, v in sorted(cat_counts.items(), key=lambda kv: -kv[1])]
    body = f"""
{page_head("Ecosystem statistics", f"Snapshot of {len(entries)} indexed projects across {len(authors)} authors.", big_tile("chart", R))}
<div class="detail-grid even">
  <div>
    {panel("By verification tier", "shield", R, table("Tier", tiers, ok=(TIERS["end-to-end"], TIERS["antt-proved"])), body=False)}
    {panel("By ecosystem", "rattle", R, table("Ecosystem", ecos), body=False)}
    {panel("Top licenses", "license", R, table("License", lics), body=False)}
  </div>
  <div>
    {panel("By category", "grid", R, table("Category", catp), body=False)}
  </div>
</div>
"""
    return page_shell(R, "Statistics | Rattle Index", body, active="stats", path="/stats/")


def about_page(entries):
    R = "../"
    body = f"""
{page_head("About Rattle Index", "A links-only, open-data catalog for the Rattle programming language and AnTT proof assistant.", big_tile("info", R))}
<div class="detail-grid">
  <div>
    {panel("Principles", "verification-and-auditing", R, f'''<ul>
        <li><strong>Links only:</strong> the index never mirrors, hosts or vendors third-party code.</li>
        <li><strong>Verification transparency:</strong> every repository's full source, at the ref the snippet pins, is scanned for <code>proved = False</code>, <code>unproved</code> module lists, foreign FFI shims, AnTT axioms, <code>#[partial]</code> functions and contract clauses. The scan does not run the prover; the compatibility page shows what the compiler itself accepted.</li>
        <li><strong>Original descriptions:</strong> every description is written in our own words and verified against GitHub descriptions.</li>
        <li><strong>Machine readable:</strong> all {len(entries)} entries are exported as <a href="{R}index.json">index.json</a>, <a href="{R}llms.txt">llms.txt</a> and Atom feeds.</li>
      </ul>''')}
    {panel("Contributing", "new", R, f'<p>Add a TOML file under <code>entries/</code> or open an issue on <a href="{SOURCE}">GitHub</a>. See <a href="{SOURCE}/blob/main/CONTRIBUTING.md">CONTRIBUTING.md</a>.</p>')}
  </div>
  <aside>
    {panel("Data endpoints", "json", R, f'''<dl class="kv">
        <dt>Catalog</dt><dd><a href="{R}index.json">index.json</a></dd>
        <dt>LLM digest</dt><dd><a href="{R}llms.txt">llms.txt</a></dd>
        <dt>New entries</dt><dd><a href="{R}feed.xml">feed.xml</a></dd>
        <dt>Releases</dt><dd><a href="{R}releases.xml">releases.xml</a></dd>
        <dt>MCP server</dt><dd><a href="{SOURCE}/tree/main/mcp-server">mcp-server</a>, to search the index from an AI assistant</dd>
        <dt>Proof checks</dt><dd><a href="{R}checks.xml">checks.xml</a>, <a href="{R}checks.json">checks.json</a></dd>
        <dt>Statuses</dt><dd><a href="{R}status.json">status.json</a>, to <a href="{SOURCE}/blob/main/docs/statuses.md">show results on your site</a></dd>
        <dt>Weekly digest</dt><dd><a href="{R}weekly/">weekly</a>, <a href="{R}weekly.xml">weekly.xml</a></dd>
      </dl>''', body=False)}
  </aside>
</div>
"""
    return page_shell(R, "About | Rattle Index", body, active="about", path="/about/")


def notfound_page():
    R = SITE_ROOT
    body = f"""<section class="notfound"><h1>Page not found</h1>
<p>The page you asked for is not in the index. It may have been renamed or removed.</p>
<div class="actions"><a class="btn primary" href="{R}">{icon("search", R)}Search the catalog</a><a class="btn" href="{R}u/">{icon("users", R)}Browse authors</a></div></section>"""
    return page_shell(R, "Not found | Rattle Index", body)


def badge_svg(x):
    tier = tier_of(x)
    cs = ci_of(x)
    if cs in ("proved", "axioms"):
        # Only a proof check by the compiler earns the green "proved" badge.
        right = "proved in CI" if cs == "proved" else "proved in CI, axioms"
        color = TIER_COLORS["end-to-end"] if cs == "proved" else TIER_COLORS.get("with-axioms", "#6a7079")
    elif tier != "not-applicable":
        right = f"{TIERS.get(tier, tier)} (static)"
        color = "#0d6a82" if tier in ("end-to-end", "antt-proved") else TIER_COLORS.get(tier, "#6a7079")
    else:
        right = ECOS.get(x["ecosystem"], x["ecosystem"])
        color = "#6a7079"
    lw = 82
    rw = max(56, len(right) * 7 + 16)
    tw = lw + rw
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{tw}" height="20" role="img" aria-label="rattle-index: {h(right)}">'
        f'<clipPath id="r"><rect width="{tw}" height="20" rx="5"/></clipPath><g clip-path="url(#r)">'
        f'<rect width="{lw}" height="20" fill="#1e2124"/>'
        f'<rect x="{lw}" width="{rw}" height="20" fill="{color}"/>'
        f'<rect width="4" height="20" fill="#d14d2b"/></g>'
        f'<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,sans-serif" font-size="11">'
        f'<text x="{lw / 2 + 1.5:.1f}" y="14">rattle-index</text>'
        f'<text x="{lw + rw / 2:.1f}" y="14">{h(right)}</text>'
        f"</g></svg>"
    )


def build_search_json(entries, ref_time):
    items = []
    for x in entries:
        items.append({
            "id": x["id"],
            "n": x["name"],
            "o": owner_of(x) or "",
            "ec": x["ecosystem"],
            "k": x["kind"],
            "c": x["category"],
            "t": x["tags"],
            "d": x["description"],
            "r": bool(x["repo"]),
            "s": x["stars"] or 0,
            "up": (x["last_commit"] or "")[:10],
            "ag": ago(x["last_commit"], ref_time),
            "tg": x["latest_tag"] or "",
            "lc": x["license"] or "",
            "av": x["available"],
            "ar": x["archived"],
            "fs": x["native"]["foreign_shims"],
            "tr": (x.get("audit") or {}).get("tier") or "not-applicable",
            "cs": ((x.get("compat") or {}).get("linux") or {}).get("status") or "",
            "sn": (x.get("build") or {}).get("snippet") or "",
        })
    return json.dumps({"entries": items}, separators=(",", ":"), ensure_ascii=False)


def llms_txt(cats, entries, at):
    lines = [
        "# Rattle Index",
        "",
        f"> Links-only catalog of {len(entries)} projects for the Rattle programming language and AnTT proof assistant.",
        f"> Updated {at}. Full JSON: {SITE}/index.json",
        "",
        "## Endpoints",
        f"- {SITE}/index.json: Complete machine-readable catalog",
        f"- {SITE}/llms-full.txt: Full text listing with Bazel/AnTT usage snippets and static audit",
        f"- {SITE}/verification/: Static verification matrix",
        f"- {SOURCE}/tree/main/mcp-server: MCP server to search the index",
        f"- {SITE}/status.json: The latest proof-check result of every project, compact",
        f"- {SITE}/weekly/: Weekly digest of what broke, was proved and is new",
        f"- {SITE}/checks.json: What the compiler said about each project's proofs over time",
        "",
        "## Categories",
    ]
    by_cat = {}
    for x in entries:
        by_cat.setdefault(x["category"], []).append(x)
    for c in cats:
        items = by_cat.get(c["id"], [])
        if items:
            lines.append(f"- [{c['title']}]({SITE}/c/{c['id']}/) ({len(items)}): {c['scope']}")
    return "\n".join(lines) + "\n"


def llms_full_txt(cats, entries, at):
    lines = [f"# Rattle Index (full text, {len(entries)} entries, generated {at})", ""]
    for x in entries:
        tier = (x.get("audit") or {}).get("tier") or "not-applicable"
        lines += [
            f"## {x['name']} ({x['id']})",
            f"- URL: {x['url']}",
            f"- Ecosystem: {x['ecosystem']} | Kind: {x['kind']} | Category: {x['category']} | Tier: {tier}",
            f"- Stars: {x['stars']} | License: {x['license']} | Tags: {', '.join(x['tags'])}",
            f"- Description: {x['description']}",
        ]
        sn = (x.get("build") or {}).get("snippet")
        if sn:
            lines += ["- Usage snippet:", "```", sn, "```"]
        lines.append("")
    return "\n".join(lines)


def atom_feed(filename, title, subtitle, items, at):
    entries_xml = []
    for x, updated in items[:40]:
        tier = (x.get("audit") or {}).get("tier") or "not-applicable"
        entries_xml.append(
            f"  <entry>\n"
            f"    <id>{h(x['page'])}</id>\n"
            f"    <title>{h(x['name'])} ({h(x['ecosystem'])} / {h(TIERS.get(tier, tier))})</title>\n"
            f"    <link href=\"{h(x['page'])}\"/>\n"
            f"    <updated>{h(updated)}</updated>\n"
            f"    <summary>{h(x['description'])}</summary>\n"
            f"  </entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">\n'
        f"  <id>{SITE}/{filename}</id>\n"
        f"  <title>{h(title)}</title>\n"
        f"  <subtitle>{h(subtitle)}</subtitle>\n"
        f"  <link href=\"{SITE}/{filename}\" rel=\"self\"/>\n"
        f"  <link href=\"{SITE}/\"/>\n"
        f"  <updated>{at}</updated>\n"
        + "\n".join(entries_xml)
        + "\n</feed>\n"
    )


def checks_feed(entries, evs, at, only=None):
    """An Atom feed of proofs that broke or started to pass, in one project if only is its entry."""
    by_id = {x["id"]: x for x in entries}
    path = f"e/{only['id']}/checks.xml" if only else "checks.xml"
    page = only["page"] if only else f"{SITE}/compat/"
    title = f"{only['name']}: proof checks" if only else "Rattle Index: proof checks"
    items = []
    for ev in [ev for ev in evs if ev["id"] in by_id][:60]:
        x, new = by_id[ev["id"]], ev["new"]
        commit = f" at commit {new['commit'][:10]}" if new.get("commit") else ""
        items.append(
            f"  <entry>\n"
            f"    <id>{h(x['page'])}#{h(ev['at'])}</id>\n"
            f"    <title>{h(x['name'])}: {h(CHANGE_LABELS[ev['kind']].lower())}</title>\n"
            f"    <link href=\"{h(x['page'])}\"/>\n"
            f"    <updated>{h(ev['at'])}</updated>\n"
            f"    <summary>{h(ev['old']['status'])} to {h(new['status'])}{h(commit)} with Rattle {h(new.get('toolchain') or '')} ({h(ev['cause'])}).</summary>\n"
            f"  </entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">\n'
        f"  <id>{SITE}/{path}</id>\n  <title>{h(title)}</title>\n"
        "  <subtitle>Projects whose proofs broke or started to pass in CI</subtitle>\n"
        f"  <link href=\"{SITE}/{path}\" rel=\"self\"/>\n  <link href=\"{h(page)}\"/>\n  <updated>{at}</updated>\n"
        + "\n".join(items) + "\n</feed>\n"
    )


WEEK_PARTS = (("broke", "Proofs broke"), ("fixed", "Proofs pass again"), ("proved", "Newly proved"),
              ("tags", "Projects with new releases"), ("new", "New repositories"))
WEEK_SHOWN = 12


def week_html(w, by_id, root):
    """The body of one week of the digest."""
    def link(id_):
        return f'<a href="{root}e/{h(id_)}/">{h(by_id[id_]["name"])}</a>'

    out = []
    for rel in w["rattle"]:
        ours = sum(1 for b in rel["broke"] if b["blame"] == "compiler")
        out.append(f"<p><strong>New Rattle {h(', '.join(rel['toolchains']))}.</strong> The proofs of {len(rel['broke'])} projects broke, "
                   f"{ours} of them because of Rattle, and those of {len(rel['fixed'])} pass again.</p>")
    for key, label in WEEK_PARTS:
        items = w[key]
        if not items:
            continue
        if key == "new":
            items = sorted(items, key=lambda i: (-(by_id[i].get("stars") or 0), i))
            shown = [link(i) for i in items]
        elif key == "tags":
            tags = {}
            for i, tag in items:
                tags.setdefault(i, []).append(tag)
            shown = [f"{link(i)} {h(max(tags[i], key=checks.version_key))}" + (f" and {len(tags[i]) - 1} more" if len(tags[i]) > 1 else "")
                     for i in sorted(tags, key=lambda i: (-(by_id[i].get("stars") or 0), i))]
        else:
            quiet = ("first check", checks.CAUSES["unknown"])
            shown = [link(i) + (f" ({h(cause)})" if cause not in quiet else "") for i, cause in sorted(dict(items).items())]
        more = f" and {len(shown) - WEEK_SHOWN} more" if len(shown) > WEEK_SHOWN else ""
        out.append(f"<p><strong>{label}: {len(shown)}.</strong> {', '.join(shown[:WEEK_SHOWN])}{more}.</p>")
    return "".join(out)


def week_title(w):
    end = datetime.date.fromisoformat(w["week"]) + datetime.timedelta(days=6)
    return f"{w['week']} to {end.isoformat()}"


def weekly_page(entries, weeks):
    R = "../"
    by_id = {x["id"]: x for x in entries}
    panels = "".join(panel(h(week_title(w)) + ("" if w["ended"] else " (so far)"), "chart", R, week_html(w, by_id, R)) for w in weeks)
    body = f"""
{page_head("Weekly digest", f'What broke, what was proved and what is new among Rattle and AnTT projects. <a href="{R}weekly.xml">Subscribe to the feed</a>, which gets each week once it is over.')}
{panels or '<p class="cnote">Nothing has happened yet.</p>'}
"""
    return page_shell(R, "Weekly digest | Rattle Index", body, desc="What broke, what was proved and what is new in the Rattle ecosystem, week by week.",
                      path="/weekly/")


def weekly_feed(entries, weeks, at):
    by_id = {x["id"]: x for x in entries}
    items = []
    for w in weeks:
        if w["ended"]:
            over = (datetime.date.fromisoformat(w["week"]) + datetime.timedelta(days=7)).isoformat()
            items.append(f"  <entry>\n    <id>{SITE}/weekly/#{w['week']}</id>\n    <title>Rattle Index, {week_title(w)}</title>\n"
                         f"    <link href=\"{SITE}/weekly/\"/>\n    <updated>{over}T00:00:00Z</updated>\n"
                         f"    <content type=\"html\">{h(week_html(w, by_id, SITE + '/'))}</content>\n  </entry>")
    return ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">\n'
            f"  <id>{SITE}/weekly.xml</id>\n  <title>Rattle Index: weekly digest</title>\n"
            f"  <link href=\"{SITE}/weekly.xml\" rel=\"self\"/>\n  <link href=\"{SITE}/weekly/\"/>\n  <updated>{at}</updated>\n"
            + "\n".join(items) + "\n</feed>\n")


def status_json(entries, at):
    """The proof-check result of every project in a form small enough for other sites to load."""
    out = []
    for x in entries:
        c = (x.get("compat") or {}).get("linux") or {}
        rec = {"id": x["id"], "repo": x.get("repo"), "status": c.get("status") or "untested", "commit": c.get("commit"), "ref": c.get("ref"),
               "toolchain": c.get("toolchain"), "compiler": c.get("compiler"), "checked_at": c.get("ran_at"),
               "page": x["page"], "badge": f"{SITE}/badge/{x['id']}.svg"}
        out.append({k: v for k, v in rec.items() if v})
    return json.dumps({"version": 1, "generated_at": at, "entries": out}, ensure_ascii=False, separators=(",", ":")) + "\n"


def sitemap_xml(cats, entries, authors):
    urls = [f"{SITE}/", f"{SITE}/verification/", f"{SITE}/compat/", f"{SITE}/u/", f"{SITE}/stats/", f"{SITE}/about/"]
    urls += [f"{SITE}/c/{c['id']}/" for c in cats]
    urls += [f"{SITE}/e/{x['id']}/" for x in entries]
    urls += [f"{SITE}/u/{g['name'].lower()}/" for g in authors]
    body = "\n".join(f"  <url><loc>{h(u)}</loc></url>" for u in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}\n</urlset>\n'


def write_site(out_dir, cats, entries, compat_doc, history_doc, tags_doc, swh_doc, checks_doc, index_text, ref_time, at):
    out = pathlib.Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    (out / "badge").mkdir(parents=True)
    shutil.copy2(ROOT / "web" / "style.css", out / "assets" / "style.css")
    shutil.copy2(ROOT / "web" / "app.js", out / "assets" / "app.js")
    shutil.copy2(ROOT / "web" / "favicon.svg", out / "assets" / "favicon.svg")
    shutil.copy2(ROOT / "web" / "icons.svg", out / "assets" / "icons.svg")
    shutil.copytree(ROOT / "web" / "fonts", out / "assets" / "fonts")
    shutil.copy2(ROOT / ".github" / "assets" / "social.png", out / "assets" / "social.png")
    for mark in ("rattle-mark.svg", "rattle-mark-inverse.svg", "rattle-mark-mono.svg"):
        shutil.copy2(ROOT / "art" / mark, out / "assets" / mark)
    if (ROOT / "schema").exists():
        shutil.copytree(ROOT / "schema", out / "schema")

    cats_by_id = {c["id"]: c for c in cats}
    CAT_TITLES.update({c["id"]: c["title"] for c in cats})
    authors = collect_authors(entries)

    checks_doc = checks_doc or {"version": 1, "entries": {}}
    weeks = checks.weeks(entries, checks_doc, tags_doc, at)
    events_of = {}
    for ev in checks.events(checks_doc):
        events_of.setdefault(ev["id"], []).append(ev)

    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "index.json").write_text(index_text, encoding="utf-8")
    (out / "search.json").write_text(build_search_json(entries, ref_time), encoding="utf-8")
    (out / "llms.txt").write_text(llms_txt(cats, entries, at), encoding="utf-8")
    (out / "llms-full.txt").write_text(llms_full_txt(cats, entries, at), encoding="utf-8")
    (out / "index.html").write_text(home_page(cats, entries, ref_time, authors), encoding="utf-8")
    (out / "404.html").write_text(notfound_page(), encoding="utf-8")

    for rel, content in [
        ("verification/index.html", verification_page(entries)),
        ("compat/index.html", compat_page(entries, compat_doc, checks_doc, history_doc)),
        ("u/index.html", authors_page(authors)),
        ("stats/index.html", stats_page(cats, entries, authors)),
        ("about/index.html", about_page(entries)),
        ("weekly/index.html", weekly_page(entries, weeks)),
    ]:
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    for c in cats:
        p = out / "c" / c["id"] / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(category_page(c, entries, ref_time), encoding="utf-8")

    for g in authors:
        p = out / "u" / g["name"].lower() / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(author_page(g, ref_time), encoding="utf-8")

    for x in entries:
        p = out / "e" / x["id"] / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(entry_page(x, cats_by_id, entries, ref_time, tags_doc, swh_doc, checks_doc), encoding="utf-8")
        (out / "badge" / f"{x['id']}.svg").write_text(badge_svg(x), encoding="utf-8")
        if x["id"] in checks_doc["entries"]:
            (p.parent / "checks.xml").write_text(checks_feed(entries, events_of.get(x["id"], []), at, only=x), encoding="utf-8")

    newest = sorted([(x, x["created"] or at) for x in entries], key=lambda t: t[1], reverse=True)
    releases = sorted([(x, x["last_commit"] or at) for x in entries if x["latest_tag"]], key=lambda t: t[1], reverse=True)
    (out / "feed.xml").write_text(atom_feed("feed.xml", "Rattle Index: new projects", "Newly listed Rattle and AnTT projects", newest, at), encoding="utf-8")
    (out / "releases.xml").write_text(atom_feed("releases.xml", "Rattle Index: releases", "Tagged Rattle and AnTT projects", releases, at), encoding="utf-8")
    (out / "checks.xml").write_text(checks_feed(entries, checks.events(checks_doc), at), encoding="utf-8")
    (out / "checks.json").write_text(json.dumps(checks_doc, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "weekly.xml").write_text(weekly_feed(entries, weeks, at), encoding="utf-8")
    (out / "status.json").write_text(status_json(entries, at), encoding="utf-8")
    (out / "sitemap.xml").write_text(sitemap_xml(cats, entries, authors), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site", help="output directory for the static site (e.g. _site)")
    a = ap.parse_args()

    at = now_utc()
    cats, entries, meta_doc, audit_doc, compat_doc, history_doc, tags_doc, swh_doc, checks_doc = load_all()
    ref_time = meta_doc.get("fetched_at") or at
    index_text = write_index_json(cats, entries, meta_doc, audit_doc, compat_doc, at)
    write_readme(cats, entries, audit_doc, compat_doc, at)
    if a.site:
        write_site(a.site, cats, entries, compat_doc, history_doc, tags_doc, swh_doc, checks_doc, index_text, ref_time, at)
    print(f"built {len(entries)} entries (README.md, index.json{', ' + a.site if a.site else ''})")


if __name__ == "__main__":
    main()
