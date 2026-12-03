"""Regression tests use temporary vaults/DBs; never generate live reports."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts/earnings'
sys.path.insert(0, str(SCRIPTS))
import earnings_calendar as calendar
import registry
import safe_sync
import verify_completion as completion


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage, self.vault = self.root / 'stage', self.root / 'vault'
        self.stage.mkdir(); self.vault.mkdir()

    def test_conflict_blocks_entire_batch_and_keeps_both_versions(self):
        (self.stage / 'UMAC.md').write_text('建立試單')
        (self.vault / 'UMAC.md').write_text('觀望不進場')
        (self.stage / 'new.md').write_text('new')
        result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'conflict')
        self.assertEqual((self.vault / 'UMAC.md').read_text(), '觀望不進場')
        self.assertFalse((self.vault / 'new.md').exists())
        self.assertEqual(len(list(self.stage.iterdir())), 2)

    def test_same_size_same_mtime_still_detects_conflict(self):
        for root, content in [(self.stage, 'old'), (self.vault, 'new')]:
            (root / 'note.md').write_text(content)
            os.utime(root / 'note.md', (100, 100))
        self.assertEqual(safe_sync.sync(self.stage, self.vault)['status'], 'conflict')

    def test_identical_and_new_files_verified_then_cleaned(self):
        (self.stage / 'note.md').write_text('same')
        (self.vault / 'note.md').write_text('same')
        (self.stage / 'chart.png').write_bytes(b'image')
        result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'synced')
        self.assertEqual(result['copied'], 1)
        self.assertEqual(result['identical'], 1)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual((self.vault / 'chart.png').read_bytes(), b'image')

    def test_dry_run_changes_no_files(self):
        (self.stage / 'note.md').write_text('new')
        result = safe_sync.sync(self.stage, self.vault, dry_run=True)
        self.assertEqual(result['would_copy'], 1)
        self.assertTrue((self.stage / 'note.md').exists())
        self.assertFalse((self.vault / 'note.md').exists())

    def test_destination_created_during_copy_is_not_overwritten(self):
        (self.stage / 'note.md').write_text('new')
        link = os.link
        def raced(src, dst):
            Path(dst).write_text('user edit')
            return link(src, dst)
        with patch.object(safe_sync.os, 'link', side_effect=raced):
            result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'error')
        self.assertEqual((self.vault / 'note.md').read_text(), 'user edit')
        self.assertTrue((self.stage / 'note.md').exists())

    def test_changed_source_is_retained(self):
        (self.stage / 'note.md').write_text('new')
        copy = safe_sync.shutil.copy2
        def changed(src, dst):
            copy(src, dst)
            Path(src).write_text('edited during copy')
        with patch.object(safe_sync.shutil, 'copy2', side_effect=changed):
            result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'error')
        self.assertTrue((self.stage / 'note.md').exists())

    def test_destination_symlink_is_rejected(self):
        (self.stage / 'note.md').write_text('new')
        outside = self.root / 'outside'; outside.write_text('keep')
        (self.vault / 'note.md').symlink_to(outside)
        self.assertIn(safe_sync.sync(self.stage, self.vault)['status'], ('error', 'conflict'))
        self.assertEqual(outside.read_text(), 'keep')

    def test_invalid_note_is_not_published_or_deleted(self):
        note = self.stage / '2026-11-05 UMAC 財報筆記.md'
        note.write_text('---\nformat: analyst-v2\neditorial: synthesis-v2\n---\n# UMAC：缺少成長分析')
        (self.stage / 'other.txt').write_text('keep staged too')
        result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'invalid')
        self.assertTrue(note.exists())
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_missing_attachment_blocks_publishing(self):
        note = self.stage / '2026-11-05 UMAC 財報筆記.md'
        note.write_text('![[missing.png]]')
        with patch.object(completion.lint_note_format, 'lint', return_value={'status': 'PASS'}):
            result = safe_sync.sync(self.stage, self.vault)
        self.assertEqual(result['status'], 'invalid')
        self.assertTrue(note.exists())
        self.assertFalse((self.vault / note.name).exists())


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for obj, name, value in [(registry, 'DB', self.root / 'registry.db'),
                                  (completion, 'ROOTS', [self.root / 'stage']),
                                  (completion, 'BASE', self.root / 'mirror-base')]:
            patcher = patch.object(obj, name, value); patcher.start(); self.addCleanup(patcher.stop)
        registry.upsert_company('TSM', cik=1046179)
        self.rel = '投資/財報筆記/半導體/TSM/2026_Q3/note.md'
        self.note = self.root / 'stage' / self.rel
        self.note.parent.mkdir(parents=True)
        self.note.write_text('---\nticker: TSM\nquarter: 2026Q3\nreport_date: 2026-10-15\nreport_timing: 盤後\nreaction_date: 2026-10-16\n---\n# TSM：本季正式財報\n![[chart.png]]\n')
        (self.note.parent / 'chart.png').write_bytes(b'image')
        registry.record_event('TSM', '2026Q3', report_date='2026-10-15', note_path=self.rel)
        self.lint = patch.object(completion.lint_note_format, 'lint', return_value={'status': 'PASS'})
        self.lint.start(); self.addCleanup(self.lint.stop)

    def info(self):
        return {'accession': 'test-acc', 'filing_date': '2026-11-13',
                'event_type': 'supplementary', 'period_end': '2026-09-30'}

    def test_statutory_report_uses_latest_comparative_period(self):
        info = calendar.classify_release("Nine Months Ended September 30, 2026 and 2025 Independent Auditors' Review Report")
        self.assertEqual(info['period_end'], '2026-09-30')
        self.assertEqual(info['event_type'], 'supplementary')
        self.assertEqual(calendar.covered_supplement('TSM', info), self.rel)

    def test_real_release_not_suppressed_by_same_period(self):
        info = calendar.classify_release("TSM reports third quarter results. Nine months ended September 30, 2026. Independent Auditors' Review Report")
        self.assertEqual(info['event_type'], 'results')
        self.assertIsNone(calendar.covered_supplement('TSM', info))

    def test_new_period_and_unknown_period_remain_runnable(self):
        info = self.info(); info['period_end'] = '2026-12-31'
        self.assertIsNone(calendar.covered_supplement('TSM', info))
        info['period_end'] = None
        self.assertIsNone(calendar.covered_supplement('TSM', info))

    def test_preliminary_note_does_not_satisfy_final_supplement(self):
        self.note.write_text(self.note.read_text().replace('本季正式財報', '營收預告'))
        self.assertIsNone(calendar.covered_supplement('TSM', self.info()))

    def test_missing_note_does_not_suppress_supplement(self):
        self.note.unlink()
        self.assertIsNone(calendar.covered_supplement('TSM', self.info()))

    def test_valid_artifact_and_registry_required(self):
        result = completion.verify('TSM', '2026-10-16', [])
        self.assertEqual(result['status'], 'generated')
        (self.note.parent / 'chart.png').unlink()
        self.assertEqual(completion.verify('TSM', '2026-10-16', [])['status'], 'failed')

    def test_long_explanation_without_artifact_is_failure(self):
        self.note.write_text('No note was written. ' * 100)
        self.assertEqual(completion.verify('TSM', '2026-10-16', [])['status'], 'failed')

    def test_lint_failure_rejected(self):
        with patch.object(completion.lint_note_format, 'lint', return_value={'status': 'FAIL'}):
            self.assertEqual(completion.verify('TSM', '2026-10-16', [])['status'], 'failed')

    def test_old_note_cannot_satisfy_new_filing(self):
        before = completion.snapshot('TSM')
        self.assertEqual(completion.verify('TSM', '2026-10-16', before)['status'], 'failed')
        self.assertEqual(completion.verify('TSM', '2026-10-15', before)['status'], 'already_exists')

    def test_after_close_same_day_reaction_rejected(self):
        self.note.write_text(self.note.read_text().replace('reaction_date: 2026-10-16', 'reaction_date: 2026-10-15'))
        self.assertEqual(completion.verify('TSM', '2026-10-15', [])['status'], 'failed')

    def test_pending_persists_supplement_reason(self):
        import datetime
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 11, 15, tzinfo=tz)
        with patch.object(calendar.dt, 'datetime', Clock), patch.object(calendar, 'latest_earnings_8k', return_value=self.info()), contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(calendar.pending(2, 6), 0)
        self.assertEqual(out.getvalue(), '')
        with calendar.connect() as con:
            row = con.execute('SELECT * FROM earnings_filings').fetchone()
        self.assertEqual(row['status'], 'already_covered')
        self.assertEqual(row['period_end'], '2026-09-30')

    def test_invalid_registry_artifact_does_not_block_retry(self):
        self.assertTrue(calendar.note_exists('TSM', '2026-10-15'))
        (self.note.parent / 'chart.png').unlink()
        self.assertFalse(calendar.note_exists('TSM', '2026-10-15'))

    def test_verbose_quarter_uses_canonical_identity(self):
        self.note.write_text(self.note.read_text().replace('quarter: 2026Q3',
            'quarter: 2026 Q3（2026-09-30 止，日曆年）'))
        self.assertEqual(completion.verify('TSM', '2026-10-15', [])['status'], 'generated')

    def test_pending_no_record_leaves_filing_rows_unchanged(self):
        calendar.connect().close()
        import datetime
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 11, 15, tzinfo=tz)
        with patch.object(calendar.dt, 'datetime', Clock), patch.object(calendar, 'latest_earnings_8k', return_value=self.info()), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            calendar.pending(2, 6, record=False)
        with calendar.connect() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM earnings_filings').fetchone()[0], 0)

    def test_network_error_is_not_an_empty_queue_success(self):
        with patch.object(calendar, 'latest_earnings_8k', side_effect=TimeoutError('SEC timeout')), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(calendar.pending(2, 6), 1)

    def test_new_cron_artifact_requires_editorial_profile(self):
        self.assertEqual(completion.verify('TSM', '2026-10-15', [], require_editorial=True)['status'], 'failed')
        self.note.write_text(self.note.read_text().replace('ticker: TSM', 'ticker: TSM\neditorial: synthesis-v2'))
        self.assertEqual(completion.verify('TSM', '2026-10-15', [], require_editorial=True)['status'], 'generated')


class EditorialLintTests(unittest.TestCase):
    def run_lint(self, body='', profile=True):
        header = '---\nformat: analyst-v2\nreport_date: 2026-11-05\n'
        if profile:
            header += 'editorial: synthesis-v1\n'
        header += '---\n'
        base = '# UMAC 2026Q3：毛利率持續回升，收款進度仍待驗證\n\n'
        for title in ['1. 本季成績單', '2. 基本面分析', '3. 論點檢視',
                      '4. 估值', '5. 部位與操作建議', '6. 投資風險與論點追蹤']:
            base += '## ' + title + '\n\n'
        base += '圖 1｜官方損益表：本季獲利與前期比較\n\n![[UMAC 官方損益表.png]]\n\n'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'note.md'
            path.write_text(header + base + body)
            return completion.lint_note_format.lint(path)

    def test_synthesis_allows_short_narrative_paragraphs(self):
        body = '\n\n'.join(['營收增加尚未帶來現金回收，後續應追蹤收款進度。'] * 12)
        self.assertEqual(self.run_lint(body)['status'], 'PASS')
        self.assertIn('R1', {i['rule'] for i in self.run_lint(body, profile=False)['issues']})

    def test_synthesis_rejects_excessive_bullets(self):
        body = '\n'.join(['- 本季判斷：營收增加尚未帶來現金回收。'] * 26)
        self.assertIn('R2', {i['rule'] for i in self.run_lint(body)['issues']})

    def test_synthesis_rejects_excessive_tables(self):
        body = ('| 指標 | 本季 |\n|---|---|\n| 營收 | 10 |\n\n') * 4
        self.assertIn('R2', {i['rule'] for i in self.run_lint(body)['issues']})

    def test_synthesis_rejects_excessive_main_text(self):
        body = '\n\n'.join(['營收增加仍需核對現金回收。' * 5] * 60)
        self.assertIn('R2', {i['rule'] for i in self.run_lint(body)['issues']})

    def test_source_links_do_not_use_main_text_bullet_budget(self):
        body = '## 相關筆記與資料來源\n' + '\n'.join(['- [官方來源](https://example.com)'] * 30)
        self.assertNotIn('R2', {i['rule'] for i in self.run_lint(body)['issues']})


class ComprehensiveCoverageTests(unittest.TestCase):
    TEXT = '本季營收增加但現金回收仍未跟上，應與過去各季的獲利和存貨變化比較，確認成長能否持續。來源不足的數字需要標明缺口，以及缺口對結論的影響。'

    def note(self):
        parts = ['---\nformat: analyst-v2\neditorial: synthesis-v2\nreport_date: 2026-11-05\n---',
                 '# UMAC 2026Q3：營收成長仍需核對獲利與現金回收', '## 1. 本季成績單',
                 '### 歷史趨勢', self.TEXT, '## 2. 基本面分析']
        for heading in ['2.1 成長來源與商業模式', '2.2 獲利品質與規模效應', '2.3 現金流與資金需求',
                        '2.4 展望與催化事件', '2.5 競爭與執行條件']:
            parts += ['### ' + heading, self.TEXT]
        for heading in ['3. 論點檢視', '4. 估值', '5. 部位與操作建議', '6. 投資風險與論點追蹤']:
            parts += ['## ' + heading, self.TEXT]
        parts += ['圖 1｜官方損益表：本季營收與獲利比較', '![[UMAC 官方損益表.png]]']
        return '\n\n'.join(parts) + '\n'

    def lint(self, text):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'note.md'; path.write_text(text)
            return completion.lint_note_format.lint(path)

    def test_all_ten_topics_are_reported(self):
        result = self.lint(self.note())
        self.assertEqual(len(result['structural_coverage']), 10)
        self.assertTrue(all(t['status'] == 'present' for t in result['structural_coverage']))
        self.assertEqual(result['status'], 'PASS')

    def test_missing_growth_is_rejected_even_if_report_is_long(self):
        text = self.note().replace('### 2.1 成長來源與商業模式', '### 2.1 其他資料')
        result = self.lint(text + ('\n\n' + self.TEXT) * 50)
        self.assertTrue(any(i['rule'] == 'C2' and '成長' in i['msg'] for i in result['issues']))

    def test_empty_heading_and_source_checklist_cannot_satisfy_topic(self):
        text = self.note().replace('### 2.4 展望與催化事件\n\n' + self.TEXT,
                                   '### 2.4 展望與催化事件\n\n待補')
        text += '\n## 資料來源\n### 2.4 展望與催化事件\n' + self.TEXT
        self.assertTrue(any(i['rule'] == 'C2' and '展望' in i['msg'] for i in self.lint(text)['issues']))

    def test_longer_analysis_and_four_tables_are_not_hard_failures(self):
        text = self.note() + ('\n\n' + self.TEXT) * 50
        text += ('\n\n| 指標 | 本季 |\n|---|---|\n| 營收 | 10 |\n') * 4
        result = self.lint(text)
        self.assertEqual(result['status'], 'PASS')
        self.assertNotIn('R2', {i['rule'] for i in result['issues']})

    def test_extreme_length_is_warning_not_a_reason_to_drop_coverage(self):
        result = self.lint(self.note() + ('\n\n' + self.TEXT) * 110)
        self.assertEqual(result['status'], 'PASS')
        self.assertTrue(any(i['rule'] == 'R3' and i['severity'] == 'WARN' for i in result['issues']))

    def test_analysis_in_child_subsection_counts_for_its_topic(self):
        text = self.note().replace('### 2.1 成長來源與商業模式\n\n' + self.TEXT,
                                   '### 2.1 成長來源與商業模式\n\n#### 已實現成長\n\n' + self.TEXT)
        result = self.lint(text)
        self.assertEqual(next(t for t in result['structural_coverage'] if t['id'] == 'growth')['status'], 'present')

    def test_v2_narrative_layout_gets_bullet_preference_warning(self):
        result = self.lint(self.note())
        self.assertTrue(any(i['rule'] == 'R4' and '列點佔比' in i['msg'] for i in result['issues']))
        self.assertEqual(result['status'], 'PASS')

    def test_nested_evidence_is_not_counted_as_primary_item_overload(self):
        groups = '\n\n'.join('- **分析主題**\n  - ' + self.TEXT + '\n  - ' + self.TEXT for _ in range(24))
        result = self.lint(self.note() + '\n\n' + groups)
        self.assertFalse(any(i['rule'] == 'R3' and '條列' in i['msg'] for i in result['issues']))
        self.assertFalse(any(i['rule'] == 'R4' and '超過兩層' in i['msg'] for i in result['issues']))

    def test_quoted_passage_alone_cannot_satisfy_analysis(self):
        text = self.note().replace('### 2.5 競爭與執行條件\n\n' + self.TEXT,
                                   '### 2.5 競爭與執行條件\n\n> ' + self.TEXT)
        self.assertTrue(any(i['rule'] == 'C2' and '競爭' in i['msg'] for i in self.lint(text)['issues']))


class CronTests(unittest.TestCase):
    def test_partial_batch_and_sync_failure_are_visible(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            er = home / 'Projects/Arthur_App/stock-radar/scripts/earnings'
            er.mkdir(parents=True)
            (er / 'earnings_cron.sh').write_text((SCRIPTS / 'earnings_cron.sh').read_text())
            (er / 'EDITORIAL.md').write_text((SCRIPTS / 'EDITORIAL.md').read_text())
            (er / 'sync_staged.sh').write_text('#!/usr/bin/env bash\nexit 3\n')
            (er / 'sync_staged.sh').chmod(0o755)
            bin_dir = home / 'bin'; bin_dir.mkdir()
            python = bin_dir / 'python3'
            python.write_text('''#!/usr/bin/env bash
case "$(basename "$1")" in
  earnings_calendar.py) [[ "$2" = pending ]] && printf 'GOOD 2026-11-13\\nBAD 2026-11-13\\n'; exit 0 ;;
  verify_completion.py) [[ "$2" = snapshot ]] && exit 0; [[ "$3" = GOOD ]] && exit 0; exit 1 ;;
esac
exit 2
'''); python.chmod(0o755)
            claude = bin_dir / 'claude'; claude.write_text('#!/usr/bin/env bash\nprintf "No note was written: this long explanation is not success.\\n"\n'); claude.chmod(0o755)
            env = {**os.environ, 'HOME': str(home), 'EARNINGS_LOCKED': '1', 'CLAUDE_BIN': str(claude), 'PATH': str(bin_dir) + ':' + os.environ['PATH']}
            run = subprocess.run(['/usr/bin/env', 'bash', str(er / 'earnings_cron.sh')], env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stderr)
            state = home / '.arthur-digest/earnings_notes/state'
            self.assertTrue((state / 'GOOD_2026-11-13').exists())
            self.assertFalse((state / 'BAD_2026-11-13').exists())
            log = (home / 'Projects/Arthur_App/logs/earnings_cron.log').read_text()
            self.assertIn('sync failed', log)
            self.assertIn('failed=1', log)


if __name__ == '__main__':
    unittest.main()
