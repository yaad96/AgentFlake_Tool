import contextlib
import difflib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location(
    "apply_fix", Path(__file__).resolve().parents[1] / "LLM Scripts/apply_fix.py")
apply_fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply_fix)

SOURCE = """package demo;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Map;

public class Request {
  private final Map<String, Object> attributes = new HashMap<>();
  public Enumeration<String> getAttributeNames() {
    return Collections.enumeration(attributes.keySet());
  }
}
"""
METHOD = """public Enumeration<String> getAttributeNames() {
  ArrayList<String> keys = new ArrayList<>(attributes.keySet());
  Collections.sort(keys);
  return Collections.enumeration(keys);
}"""


def diff(path, before, after):
    return "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="a/" + path, tofile="b/" + path))


class ApplyFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "case"
        self.root = self.base / "Flaky"
        self.path = "src/main/java/demo/Request.java"
        self.file = self.root / self.path
        self.file.parent.mkdir(parents=True)
        self.file.write_text(SOURCE)
        self.entry = dict(file=self.path, method="getAttributeNames",
                          operation="replace_method", code=METHOD,
                          imports="import java.util.ArrayList;")
        self.import_diff = diff(self.path, SOURCE, SOURCE.replace(
            "import java.util.Collections;",
            "import java.util.ArrayList;\nimport java.util.Collections;"))

    def run_main(self, patch, entries):
        steps = self.base / "Steps_Output_Files"
        steps.mkdir(exist_ok=True)
        (steps / "llm_response.json").write_text(json.dumps({"response": {
            "output_a": {"patch": patch}, "output_b": {"fixed_code": entries}}}))
        # Real patch/splice pipeline, isolated from Maven and Docker.
        with mock.patch.object(apply_fix, "DATA_DIR", Path(self.tmp.name)), \
             mock.patch("sys.argv", ["apply_fix.py", "case", "--no-recompile"]), \
             mock.patch.object(apply_fix, "verify_compile", return_value={
                 "all_ok": True, "results": []}), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as exit_info:
                apply_fix.main()
        return json.loads((steps / "apply_report.json").read_text()), exit_info.exception.code

    def test_import_only_diff_uses_method_fallback(self):
        report, status = self.run_main(self.import_diff, [self.entry])
        self.assertEqual(status, 0)
        rejected = report["layers_attempted"][0]
        self.assertFalse(rejected["ok"])
        self.assertTrue(rejected["rolled_back"])
        self.assertEqual(rejected["missing_structured_edits"][0]["method"],
                         "getAttributeNames")
        self.assertEqual(report["result"]["layer"], "splice tree-sitter")
        self.assertIn("Collections.sort(keys);", self.file.read_text())
        self.assertEqual(self.file.read_text().count("import java.util.ArrayList;"), 1)

    def test_complete_diff_remains_primary(self):
        complete, _ = apply_fix.apply_fixed_code_entry_ts(SOURCE, self.entry)
        complete = complete.replace("Collections.sort(keys);",
                                    "Collections /* ordering */ . sort ( keys ) ;")
        report, status = self.run_main(diff(self.path, SOURCE, complete), [self.entry])
        self.assertEqual(status, 0)
        self.assertEqual(report["result"]["layer"], "git apply")
        self.assertEqual(report["result"]["structured_edits_verified"], 1)
        self.assertEqual(self.file.read_text(), complete)

    def test_complete_insert_is_not_applied_twice(self):
        entry = dict(file=self.path, method="reset", operation="insert_method",
                     anchor="end_of_class", code="public void reset() { attributes.clear(); }")
        complete, _ = apply_fix.apply_fixed_code_entry_ts(SOURCE, entry)
        report, status = self.run_main(diff(self.path, SOURCE, complete), [entry])
        self.assertEqual(status, 0)
        self.assertEqual(report["result"]["layer"], "git apply")
        self.assertEqual(self.file.read_text().count("void reset()"), 1)

    def test_missing_second_file_edit_rejects_whole_diff(self):
        other = "src/main/java/demo/Other.java"
        other_source = "package demo;\nclass Other { int value() { return 1; } }\n"
        (self.root / other).write_text(other_source)
        complete, _ = apply_fix.apply_fixed_code_entry_ts(SOURCE, self.entry)
        other_entry = dict(file=other, method="value", code="int value() { return 2; }")
        result = apply_fix.apply_patch(self.root, diff(self.path, SOURCE, complete),
                                       [self.entry, other_entry])
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_text(), SOURCE)
        self.assertEqual((self.root / other).read_text(), other_source)

    def test_rejected_diff_restores_deleted_files_and_removes_created_files(self):
        old, new = "old.txt", "new.txt"
        (self.root / old).write_text("old\n")
        patch = self.import_diff + (
            "--- a/old.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n"
            "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+new\n")
        result = apply_fix.apply_patch(self.root, patch, [self.entry])
        self.assertFalse(result["ok"])
        self.assertTrue(result["rolled_back"])
        self.assertEqual((self.root / old).read_text(), "old\n")
        self.assertFalse((self.root / new).exists())
        self.assertEqual(self.file.read_text(), SOURCE)

    def test_literal_whitespace_is_not_ignored(self):
        before = 'package demo;\nclass Request { String value() { return "old"; } }\n'
        after = before.replace('"old"', '"a b"')
        self.file.write_text(before)
        entry = dict(file=self.path, method="value", code='String value() { return "ab"; }')
        result = apply_fix.apply_patch(self.root, diff(self.path, before, after), [entry])
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_text(), before)

    def test_dry_run_checks_consistency_without_writing(self):
        result = apply_fix.check_patch(self.root, self.import_diff, [self.entry])
        self.assertFalse(result["ok"])
        self.assertIn("missing_structured_edits", result)
        self.assertEqual(self.file.read_text(), SOURCE)

    def test_diff_without_fallback_is_still_supported(self):
        result = apply_fix.apply_patch(self.root, self.import_diff)
        self.assertTrue(result["ok"])

    def test_complete_field_edit_keeps_remote_field_support(self):
        before = "package demo;\nclass Request {\n  private int count = 1;\n}\n"
        after = before.replace("count = 1", "count = 2")
        self.file.write_text(before)
        entry = dict(file=self.path, method="count", code="private int count = 2;")
        result = apply_fix.apply_patch(self.root, diff(self.path, before, after), [entry])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["layer"], "git apply")

    def test_dry_run_accepts_complete_new_file(self):
        path = "src/main/java/demo/New.java"
        source = "package demo;\nclass New { int value() { return 2; } }\n"
        patch = ''.join(difflib.unified_diff([], source.splitlines(True),
                                             fromfile="/dev/null", tofile="b/" + path))
        entry = dict(file=path, method="value", code="int value() { return 2; }")
        result = apply_fix.check_patch(self.root, patch, [entry])
        self.assertTrue(result["ok"], result)
        self.assertFalse((self.root / path).exists())

    def test_editing_wrong_overload_does_not_satisfy_fallback(self):
        before = ("package demo;\nclass Request {\n"
                  "  int value(int n) { return 1; }\n"
                  "  int value(String s) { return 1; }\n}\n")
        self.file.write_text(before)
        after = before.replace("value(String s) { return 1; }",
                               "value(String s) { return 2; }")
        entry = dict(file=self.path, method="value", code="int value(int n) { return 2; }")
        result = apply_fix.apply_patch(self.root, diff(self.path, before, after), [entry])
        self.assertFalse(result["ok"])
        self.assertEqual(self.file.read_text(), before)

    def test_failed_fallbacks_leave_no_partial_changes(self):
        bad_entry = dict(file=self.path, method="missing", code="void missing() {}")
        report, status = self.run_main(self.import_diff, [self.entry, bad_entry])
        self.assertNotEqual(status, 0)
        self.assertFalse(report["result"]["ok"])
        self.assertEqual(self.file.read_text(), SOURCE)


if __name__ == "__main__":
    unittest.main()
