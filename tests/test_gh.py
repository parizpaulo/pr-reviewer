import unittest
from unittest import mock

from pr_reviewer import gh


def thread(login, resolved):
    return {"id": f"T-{login}-{resolved}", "isResolved": resolved,
            "comments": {"nodes": [{"databaseId": 1, "author": {"login": login}}]}}


def page(nodes, has_next=False, cursor=None):
    return {"data": {"repository": {"pullRequest": {"reviewThreads": {
        "pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes}}}}}


class HasOpenThreadsByTest(unittest.TestCase):
    def test_finds_open_thread_on_second_page_ignoring_case(self):
        pages = [page([thread("dev1", False), thread("parizpaulo", True)], True, "c1"),
                 page([thread("ParizPaulo", False)])]
        with mock.patch.object(gh, "graphql", side_effect=pages) as graphql:
            self.assertTrue(gh.has_open_threads_by("org/repo", 10, "parizpaulo"))
        self.assertEqual(graphql.call_args_list[1].args[1]["after"], "c1")

    def test_other_authors_or_resolved_threads_do_not_count(self):
        pages = [page([thread("dev1", False), thread("parizpaulo", True)])]
        with mock.patch.object(gh, "graphql", side_effect=pages):
            self.assertFalse(gh.has_open_threads_by("org/repo", 10, "parizpaulo"))

    def test_thread_without_author_does_not_count(self):
        node = {"id": "T", "isResolved": False, "comments": {"nodes": [{"databaseId": 1, "author": None}]}}
        with mock.patch.object(gh, "graphql", return_value=page([node])):
            self.assertFalse(gh.has_open_threads_by("org/repo", 10, "parizpaulo"))


if __name__ == "__main__":
    unittest.main()
