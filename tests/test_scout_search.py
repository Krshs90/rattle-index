import datetime
import pathlib
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import ghapi  # noqa: E402
import scout  # noqa: E402

START = datetime.datetime(2026, 12, 17, tzinfo=datetime.timezone.utc)


class FakeSearch:
    """Answers like GitHub: it counts every match but never hands out more than 1000."""

    def __init__(self, repos):
        self.repos = repos
        self.queries = set()

    def __call__(self, query, partial=False, s="", c=None):
        self.queries.add(s)
        a, b = (datetime.datetime.fromisoformat(x) for x in re.search(r"pushed:(\S+)\.\.(\S+)", s).groups())
        hits = [name for name, when in self.repos if a <= when <= b]
        i = int(c or 0)
        return {"data": {"search": {
            "repositoryCount": len(hits),
            "pageInfo": {"hasNextPage": i + 100 < min(len(hits), 1000), "endCursor": str(i + 100)},
            "nodes": [{"nameWithOwner": n} for n in hits[:1000][i:i + 100]],
        }}}


class TestSearchRepos(unittest.TestCase):
    def search(self, repos, until):
        fake = FakeSearch(repos)
        with mock.patch.object(ghapi, "graphql", fake):
            return ghapi.search_repos("rattle", "2026-12-17", until), fake

    def test_finds_more_than_the_cap(self):
        repos = [(f"o/r{i}", START + datetime.timedelta(minutes=3 * i)) for i in range(3300)]
        names, fake = self.search(repos, START + datetime.timedelta(days=7))
        self.assertEqual(sorted(names), sorted(n for n, _ in repos))
        self.assertGreater(len(fake.queries), 1)

    def test_small_result_is_one_query(self):
        names, fake = self.search([("o/a", START), ("O/A", START), ("o/b", START)], START + datetime.timedelta(days=7))
        self.assertEqual(names, ["o/a", "o/b"])
        self.assertEqual(len(fake.queries), 1)

    def test_burst_within_the_shortest_window_ends(self):
        names, _ = self.search([(f"o/r{i}", START) for i in range(1500)], START + datetime.timedelta(days=1))
        self.assertEqual(len(names), 1000)


class TestSameOwner(unittest.TestCase):
    def test_keeps_only_new_repositories(self):
        doc = {"data": {"o0": None, "o1": {"repositories": {"nodes": [
            {"nameWithOwner": "a/new", "createdAt": "2026-12-22T00:00:00Z"},
            {"nameWithOwner": "a/old", "createdAt": "2026-12-01T00:00:00Z"}, None]}}}}
        with mock.patch.object(ghapi, "graphql", return_value=doc):
            self.assertEqual(scout.new_repos_of(["gone", "a"], "2026-12-20"), ["a/new"])


if __name__ == "__main__":
    unittest.main()
