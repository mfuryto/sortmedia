"""Durable incremental history must preserve every recovery boundary."""
import errno
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from sortmedia.fileops import copy_no_replace
from sortmedia.history import RunJournal, file_sha256, list_runs, undo_run
from sortmedia.journal_store import read


class TransactionalHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root/'source'
        self.source.write_bytes(b'original')
        self.target = self.root/'target'
        self.state = self.root/'.sortmedia'

    def test_intent_and_identity_are_committed_before_publication(self):
        journal = RunJournal(self.state,'copy')
        self.addCleanup(journal.close)
        def action(src,dst,before_publish,**kwargs):
            pending = read(journal.path)['entries'][0]
            self.assertEqual(pending['state'],'pending')
            self.assertIn('source_identity',pending)
            def publication(staged):
                before_publish(staged)
                entry = read(journal.path)['entries'][0]
                self.assertEqual(entry['state'],'pending')
                self.assertEqual(entry['destination_identity'],[staged.stat().st_dev,staged.stat().st_ino])
                self.assertFalse(dst.exists())
            return copy_no_replace(src,dst,before_publish=publication,**kwargs)
        journal.perform('copy',self.source,self.target,file_sha256(self.source),action)
        journal.finish()
        self.assertEqual(read(journal.path)['entries'][0]['state'],'applied')
        self.assertEqual(undo_run(self.state)[1],1)
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_only_changed_entry_is_saved_and_prior_entries_remain_intact(self):
        journal = RunJournal(self.state,'copy')
        self.addCleanup(journal.close)
        for index in range(50):
            target = self.root/f'target-{index}'
            copy_no_replace(self.source,target)
            journal.add('copy',self.source,target,file_sha256(self.source))
        connection = journal.data.connection
        before = connection.total_changes
        journal.data['entries'][25]['test_marker'] = 'changed'
        journal._save()
        self.assertEqual(connection.total_changes-before,1)
        values = read(journal.path)['entries']
        self.assertEqual(len(values),50)
        self.assertEqual([i for i,e in enumerate(values) if 'test_marker' in e],[25])
        self.assertLess(journal.data.last_payload_bytes,1000)
        self.assertEqual(connection.execute('PRAGMA synchronous').fetchone()[0],3)
        self.assertEqual(connection.execute('PRAGMA journal_mode').fetchone()[0],'delete')

    def test_sqlite_full_during_intent_blocks_action_and_rolls_back(self):
        journal = RunJournal(self.state,'copy')
        self.addCleanup(journal.close)
        connection = journal.data.connection
        pages = connection.execute('PRAGMA page_count').fetchone()[0]
        connection.execute(f'PRAGMA max_page_count={pages}')
        journal.data['padding'] = 'x'*100000
        action = Mock()
        with self.assertRaises(OSError) as raised:
            journal.perform('copy',self.source,self.target,file_sha256(self.source),action)
        self.assertEqual(raised.exception.errno,errno.ENOSPC)
        action.assert_not_called()
        self.assertEqual(read(journal.path)['entries'],[])
        self.assertNotIn('padding',read(journal.path))
        self.assertEqual(self.source.read_bytes(),b'original')
        self.assertFalse(self.target.exists())

    def test_failed_directory_sync_blocks_action_and_pending_intent_is_recoverable(self):
        journal = RunJournal(self.state,'copy')
        action = Mock()
        with patch('sortmedia.journal_store.sync_directory',side_effect=OSError('sync failed')):
            with self.assertRaisesRegex(OSError,'sync failed'):
                journal.perform('copy',self.source,self.target,file_sha256(self.source),action)
        action.assert_not_called()
        journal.close()
        self.assertEqual(undo_run(self.state)[1],0)
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_killed_uncommitted_transaction_recovers_last_durable_state(self):
        journal = RunJournal(self.state,'copy')
        journal.perform('copy',self.source,self.target,file_sha256(self.source),copy_no_replace)
        journal.finish()
        script = '''
import os,sqlite3,sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA synchronous=EXTRA')
connection.execute('PRAGMA cache_size=1')
connection.execute('BEGIN IMMEDIATE')
connection.execute('UPDATE entries SET payload=? WHERE id=0',('x'*1000000,))
os._exit(23)
'''
        result = subprocess.run([sys.executable,'-c',script,str(journal.path)],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,23,result.stderr)
        self.assertTrue(Path(str(journal.path)+'-journal').exists())
        recovered = read(journal.path)
        self.assertEqual(recovered['entries'][0]['state'],'applied')
        self.assertEqual(recovered['entries'][0]['sha256'],file_sha256(self.source))
        self.assertEqual(undo_run(self.state)[1],1)
        self.assertEqual(self.source.read_bytes(),b'original')
        self.assertFalse(self.target.exists())

    def test_legacy_json_and_new_runs_are_listed_and_undoable_together(self):
        journal = RunJournal(self.state,'copy')
        journal.perform('copy',self.source,self.target,file_sha256(self.source),copy_no_replace)
        journal.finish()
        legacy_target = self.root/'legacy-target'
        legacy_target.write_bytes(b'legacy')
        old = dict(run_id='0000-old',schema_version=2,status='complete',entries=[dict(operation='copy',source=str(self.source),destination=str(legacy_target),sha256=file_sha256(legacy_target),state='applied')])
        (self.state/'history/0000-old.json').write_text(json.dumps(old))
        self.assertEqual([r['run_id'] for r in list_runs(self.state)],[journal.run_id,'0000-old'])
        self.assertEqual(undo_run(self.state,'0000-old')[1],1)
        self.assertEqual(undo_run(self.state,journal.run_id)[1],1)
        self.assertFalse(legacy_target.exists())
        self.assertFalse(self.target.exists())

    def test_corrupt_database_fails_closed_without_undoing_older_run(self):
        journal = RunJournal(self.state,'copy')
        journal.perform('copy',self.source,self.target,file_sha256(self.source),copy_no_replace)
        journal.finish()
        (self.state/'history/zz-corrupt.sqlite3').write_bytes(b'not SQLite')
        with self.assertRaisesRegex(ValueError,'Invalid transactional run history'):
            undo_run(self.state)
        self.assertEqual(self.target.read_bytes(),b'original')
        self.assertEqual(read(journal.path)['entries'][0]['state'],'applied')
        self.assertEqual(undo_run(self.state,journal.run_id)[1],1)

    def test_python310_full_error_without_extended_code_is_reported_safely(self):
        journal = RunJournal(self.state,'copy')
        journal.close()
        with patch('sortmedia.journal_store.connect',side_effect=sqlite3.OperationalError('database or disk is full')):
            with self.assertRaises(OSError) as raised:
                journal._save()
        self.assertEqual(raised.exception.errno,errno.ENOSPC)

    def test_initial_save_failure_removes_only_uninitialized_owned_history(self):
        with patch('sortmedia.journal_store.sync_directory',side_effect=OSError('initial sync failed')):
            with self.assertRaisesRegex(OSError,'initial sync failed'):
                RunJournal(self.state,'copy')
        self.assertEqual(list_runs(self.state),[])
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_new_run_cannot_replace_existing_legacy_history(self):
        folder = self.state/'history'
        folder.mkdir(parents=True)
        path = folder/'legacy.json'
        path.write_text('{"run_id":"legacy","entries":[]}')
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            RunJournal(self.state,'copy',run_id='legacy')
        self.assertEqual(path.read_bytes(),original)
        self.assertFalse((folder/'legacy.sqlite3').exists())

    def test_short_history_reader_does_not_abort_durable_writer(self):
        journal = RunJournal(self.state,'copy')
        self.addCleanup(journal.close)
        ready, release = threading.Event(), threading.Event()
        errors = []
        def reader():
            try:
                with sqlite3.connect(journal.path) as connection:
                    connection.execute('BEGIN')
                    connection.execute('SELECT payload FROM metadata').fetchone()
                    ready.set()
                    release.wait(5)
            except BaseException as error:
                errors.append(error)
            finally:
                if 'connection' in locals():
                    connection.close()
        thread = threading.Thread(target=reader)
        thread.start()
        try:
            self.assertTrue(ready.wait(5))
            timer = threading.Timer(0.05,release.set)
            timer.start()
            journal.data['test_marker'] = 'committed'
            journal._save()
            timer.join(5)
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(errors,[])
        self.assertEqual(read(journal.path)['test_marker'],'committed')
