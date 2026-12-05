"""The owner's gate with paths reserved for the owner (`owner_gate.reserved_paths` in `policy/params.yml`)."""
import unittest

from fakes import common as c, task
from flow_fixtures import Flow
from gate_fixtures import SCRIPT_GATE
import iteration_start as start

RESERVED = "owner_gate:\n  reserved_paths: [docs/]\n"


class ReservedPaths(Flow):
    """One task of work, with `check` and the owner's gate; `docs/` is reserved."""
    YML = "check: '! grep -rqs NOCHECK src'\n"
    PARAMS = RESERVED

    def work(self, files=None, delete=()):
        start.start_iteration()
        self.play_shaper(task("a"))
        t = self.task_issue("a")
        self.w.session(t, files=files, delete=delete)
        return t

    def requests(self):
        return self.hub.by_label("owner-request:merge-acceptance")

    def assert_waits_for_the_owner(self, t, *absent):
        self.assertEqual(len(self.requests()), 1)                 # one request for the whole change
        self.assertEqual(self.hub.report(t)["merged"], "pending-owner")
        for path in absent:
            self.assertIsNone(self.w.origin_file(path))


class ReservedPathsTest(ReservedPaths):
    def test_work_outside_the_list_merges_after_check_as_progress(self):
        t = self.work({"src/a.txt": "A"})
        self.assertEqual(self.w.origin_file("src/a.txt"), "A")
        self.assertEqual(self.requests(), [])
        report = self.hub.report(t)
        self.assertEqual((report["merged"], report["verdict"], report["improved"]), ("true", "accepted", "true"))
        self.assertEqual(report["detail"], "routine change outside the owner's reserved paths, not evaluated")
        self.assertTrue(self.record(0)["outcome"]["verdict"]["improved"])

    def test_a_change_touching_one_reserved_path_waits_for_the_owner_whole(self):
        t = self.work({"src/parse.py": "P", "docs/method.md": "M"})
        self.assert_waits_for_the_owner(t, "src/parse.py", "docs/method.md")

    def test_a_change_only_in_the_list_waits_for_the_owner(self):
        t = self.work({"docs/method.md": "M"})
        self.assert_waits_for_the_owner(t, "docs/method.md")

    def test_a_failed_check_merges_nothing_and_asks_nobody(self):
        t = self.work({"src/a.txt": "NOCHECK"})
        self.assertIsNone(self.w.origin_file("src/a.txt"))
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.hub.report(t)["check"], "fail")

    def test_moving_a_reserved_file_out_touches_it(self):
        self.w.push_main({"docs/method.md": "M"}, "owner's method")
        c.sync_main()
        t = self.work({"src/method.md": "M"}, delete=["docs/method.md"])
        self.assert_waits_for_the_owner(t, "src/method.md")
        self.assertEqual(self.w.origin_file("docs/method.md"), "M")

    def test_deleting_a_reserved_file_touches_it(self):
        self.w.push_main({"docs/method.md": "M"}, "owner's method")
        c.sync_main()
        t = self.work({"src/a.txt": "A"}, delete=["docs/method.md"])
        self.assert_waits_for_the_owner(t, "src/a.txt")


class DirectPathsAreNotWorkTest(ReservedPaths):
    """`docs/notes/` is managed directly here and lies inside the reserved `docs/`: it does not send the change to the owner."""
    YML = 'direct_paths: ["execution/", "policy/", "audit/", "journal/", "docs/notes/"]\n'

    def test_a_direct_path_inside_the_list_does_not_count(self):
        t = self.work({"src/a.txt": "A", "docs/notes/n.md": "N"})
        self.assertEqual(self.w.origin_file("src/a.txt"), "A")
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.hub.report(t)["merged"], "true")


class EmptyListTest(ReservedPaths):
    """An empty list is today's owner's gate: every change of work waits for the owner."""
    YML = ""
    PARAMS = "owner_gate:\n  reserved_paths: []\n"

    def test_every_change_waits_for_the_owner(self):
        t = self.work({"src/a.txt": "A"})
        self.assert_waits_for_the_owner(t, "src/a.txt")


class NullListTest(EmptyListTest):
    PARAMS = "owner_gate:\n  reserved_paths: null\n"


class ScriptGateTest(ReservedPaths):
    """With `gate.kind: script` the gate command decides, reserved paths or not."""
    YML = SCRIPT_GATE
    PARAMS = "owner_gate:\n  reserved_paths: [src/]\n"

    def test_the_gate_command_decides_a_change_in_the_list(self):
        t = self.work({"src/a.txt": "A"})
        self.assertEqual(self.w.origin_file("src/a.txt"), "A")
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.hub.report(t)["detail"], "changed: src/a.txt")


if __name__ == "__main__":
    unittest.main()
