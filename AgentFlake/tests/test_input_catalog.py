import contextlib
import csv
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agentic"))
import input_catalog
import run_agentic_bulk


class InputCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.row = dict(zip(input_catalog.COLUMNS, [
            "id", "new-subject", "bundle", "module", "", "demo.Test#check",
            "5", "All", "11", "123", "https://example.org/bundle.zip"]))

    def write_csv(self, name, columns, rows):
        path = self.directory / name
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_real_cohort_is_exactly_164_and_41_per_type(self):
        rows = input_catalog.load_catalog(ROOT / "test_config.csv")
        selected = input_catalog.select_subjects(rows, ROOT / "all_results.csv")
        self.assertEqual(len(selected), 164)
        self.assertEqual(len({r['result_container'] for r in selected}), 164)
        for category in ("id", "nio", "od", "td"):
            self.assertEqual(sum(r['test_type'] == category for r in selected), 41)
        input_catalog.validate_rows(selected)

    def test_sheet_tab_is_preserved_and_csv_is_downloaded(self):
        url = 'https://docs.google.com/spreadsheets/d/example/edit#gid=987'
        with mock.patch.object(input_catalog, 'urlopen', return_value=io.BytesIO(
                b'container,test_type\nnew-subject,id\n')) as download:
            selected = input_catalog.select_subjects([self.row], url)
        self.assertEqual(selected, [self.row])
        self.assertEqual(download.call_args.args[0],
                         'https://docs.google.com/spreadsheets/d/example/export?format=csv&gid=987')

    def test_missing_or_duplicate_subjects_are_not_silently_skipped(self):
        path = self.write_csv('subjects.csv', ['container'], [{'container': 'absent'}])
        with self.assertRaisesRegex(ValueError, 'absent'):
            input_catalog.select_subjects([self.row], path)
        path = self.write_csv('subjects.csv', ['container'],
                              [{'container': 'new-subject'}] * 2)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            input_catalog.select_subjects([self.row], path)

    def test_category_mismatch_is_an_error(self):
        path = self.write_csv('subjects.csv', ['container', 'test_type'],
                              [{'container': 'new-subject', 'test_type': 'td'}])
        with self.assertRaisesRegex(ValueError, 'Category mismatch'):
            input_catalog.select_subjects([self.row], path)

    def test_shell_unsupported_cells_fail_before_execution(self):
        with self.assertRaisesRegex(ValueError, 'delimiters'):
            input_catalog.snapshot_config([dict(self.row, module='one,two')], self.directory)

    def test_bulk_passes_snapshot_to_child_and_does_not_change_default_catalog(self):
        path = self.write_csv('config.csv', input_catalog.COLUMNS, [self.row])
        observed = []
        def child(cmd, cwd, env):
            config = Path(env['AGENTFLAKE_CSV'])
            self.assertTrue(config.is_absolute())
            self.assertEqual(input_catalog.load_catalog(config), [self.row])
            observed.append(config)
            return subprocess.CompletedProcess(cmd, 0)
        original = (ROOT / 'test_config.csv').read_bytes()
        with mock.patch.object(run_agentic_bulk, 'AGENTFLAKE_DIR', self.directory), \
             mock.patch.object(run_agentic_bulk.subprocess, 'run', side_effect=child), \
             mock.patch('sys.argv', ['run_agentic_bulk.py', '--csv', str(path),
                                     '--expected-count', '1']), \
             contextlib.redirect_stdout(io.StringIO()):
            run_agentic_bulk.main()
        self.assertEqual(len(observed), 1)
        self.assertEqual((ROOT / 'test_config.csv').read_bytes(), original)

    def test_all_python_readers_use_same_custom_snapshot(self):
        config = input_catalog.snapshot_config([self.row], self.directory)
        env = dict(os.environ, AGENTFLAKE_CSV=str(config))
        for relative in ['agentic/run_agentic.py', 'agentic/run_agentic_pass_at_k.py',
                         'LLM Scripts/assemble_llm_context.py']:
            code = ("import importlib.util,sys; "
                    f"sys.path.insert(0,{str(ROOT / 'agentic')!r}); "
                    f"s=importlib.util.spec_from_file_location('reader',{str(ROOT / relative)!r}); "
                    "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                    "assert m.load_csv_row('new-subject')['module']=='module'")
            result = subprocess.run([sys.executable, '-B', '-c', code],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_expected_count_stops_before_any_run(self):
        path = self.write_csv('config.csv', input_catalog.COLUMNS, [self.row])
        with mock.patch.object(run_agentic_bulk.subprocess, 'run') as child, \
             mock.patch('sys.argv', ['run_agentic_bulk.py', '--csv', str(path),
                                     '--expected-count', '164']), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                run_agentic_bulk.main()
        self.assertEqual(error.exception.code, 2)
        child.assert_not_called()


if __name__ == '__main__':
    unittest.main()
