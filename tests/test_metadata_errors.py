import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.cleanup import scan_live_photo_videos
from sortmedia.cli import interactive_menu, main
from sortmedia.config import JobConfig
from sortmedia.core import metadata_for, recorded_date, run_job
from sortmedia.metadata import MetadataError, metadata_for_files
from sortmedia.normalize import plan_filename_normalization
from sortmedia.reporting import QuietReporter


def response(records, stderr=''):
    return subprocess.CompletedProcess(['exiftool'], 0, json.dumps(records), stderr)


class MetadataErrorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.photo = self.source / 'IMG_20240102_030405.jpg'
        self.photo.write_bytes(b'fixture')
        self.config = JobConfig(self.source, self.root / 'out', operation='move')
        self.state = self.root / '.sortmedia'

    def record(self, **values):
        return {'SourceFile': str(self.photo), **values}

    def assert_untouched(self):
        self.assertEqual(self.photo.read_bytes(), b'fixture')
        self.assertFalse((self.root / 'out').exists())
        self.assertFalse(self.state.exists())

    def test_empty_batch_does_not_invoke_exiftool(self):
        with patch('sortmedia.metadata.subprocess.run') as run:
            self.assertEqual(metadata_for_files([]), {})
        run.assert_not_called()

    def test_success_without_capture_date_allows_filename_fallback(self):
        with patch('sortmedia.metadata.subprocess.run', return_value=response([self.record()])):
            date, source = recorded_date(self.photo, 'UTC')
        self.assertEqual(source, 'filename')
        self.assertEqual(date.isoformat(), '2024-01-02T03:04:05')

    def test_success_without_metadata_date_allows_filesystem_fallback(self):
        other = self.source / 'holiday.jpg'
        other.write_bytes(b'fixture')
        with patch('sortmedia.metadata.subprocess.run', return_value=response([{'SourceFile': str(other)}])):
            _, source = recorded_date(other, 'UTC')
        self.assertIn(source, {'filesystem-created', 'filesystem-modified'})

    def test_successful_records_may_arrive_out_of_order(self):
        other = self.source / 'video.mov'
        other.write_bytes(b'fixture')
        records = [{'SourceFile': str(other)}, self.record(DateTimeOriginal='2025:06:07 08:09:10')]
        with patch('sortmedia.metadata.subprocess.run', return_value=response(records)):
            metadata = metadata_for_files([self.photo, other])
        self.assertEqual(set(metadata), {self.photo, other})
        self.assertEqual(metadata[self.photo]['DateTimeOriginal'], '2025:06:07 08:09:10')

    def test_process_failure_preserves_status_stderr_and_file_error(self):
        error = subprocess.CalledProcessError(1, ['exiftool'], output=json.dumps([self.record(Error='File is corrupt')]), stderr='Read failed')
        with patch('sortmedia.metadata.subprocess.run', side_effect=error):
            with self.assertRaises(MetadataError) as raised:
                recorded_date(self.photo, 'UTC')
        for text in ('exit status 1', str(self.photo), 'File is corrupt', 'Read failed', 'fallback was not used'):
            self.assertIn(text, str(raised.exception))

    def test_nonzero_exit_does_not_accept_partial_valid_metadata(self):
        error = subprocess.CalledProcessError(2, ['exiftool'], output=json.dumps([self.record(DateTimeOriginal='2025:06:07 08:09:10')]))
        with patch('sortmedia.metadata.subprocess.run', side_effect=error):
            with self.assertRaisesRegex(MetadataError, 'exit status 2'):
                metadata_for(self.photo)

    def test_missing_executable_and_launch_errors_have_context(self):
        for error, message in ((FileNotFoundError(), 'not installed'), (PermissionError('cannot execute'), 'cannot execute'), (UnicodeError('invalid encoding'), 'invalid encoding')):
            with self.subTest(error=error), patch('sortmedia.metadata.subprocess.run', side_effect=error):
                with self.assertRaisesRegex(MetadataError, message) as raised:
                    metadata_for_files([self.photo])
                self.assertIn(str(self.photo), str(raised.exception))

    def test_errors_and_warnings_in_success_response_stop_fallback(self):
        for diagnostic in ('Error', 'Warning', 'ExifTool:Error', 'ExifTool:Warning'):
            with self.subTest(diagnostic=diagnostic), patch('sortmedia.metadata.subprocess.run', return_value=response([self.record(**{diagnostic: 'Truncated metadata'})])):
                with self.assertRaisesRegex(MetadataError, 'Truncated metadata'):
                    recorded_date(self.photo, 'UTC')

    def test_stderr_warning_on_success_is_not_silently_ignored(self):
        with patch('sortmedia.metadata.subprocess.run', return_value=response([self.record()], stderr='Warning: incomplete metadata')):
            with self.assertRaisesRegex(MetadataError, 'incomplete metadata'):
                metadata_for_files([self.photo])

    def test_malformed_or_incomplete_responses_stop_the_job(self):
        invalid = ['{', '', '{}', 'null', '42', '[null]', '[[]]', '[{}]', '[{"SourceFile":null}]', '[{"SourceFile":12}]', '[]', json.dumps([self.record(), self.record()]), json.dumps([{'SourceFile': str(self.root / 'unexpected.jpg')}])]
        for output in invalid:
            with self.subTest(output=output), patch('sortmedia.metadata.subprocess.run', return_value=subprocess.CompletedProcess(['exiftool'], 0, output, '')):
                with self.assertRaises(MetadataError):
                    run_job(self.config, self.state, QuietReporter())
                self.assert_untouched()

    def test_omitted_requested_file_is_not_treated_as_missing_date(self):
        other = self.source / 'other.jpg'
        other.write_bytes(b'fixture')
        with patch('sortmedia.metadata.subprocess.run', return_value=response([self.record()])):
            with self.assertRaisesRegex(MetadataError, 'missing file records') as raised:
                metadata_for_files([self.photo, other])
        self.assertIn(str(other), str(raised.exception))

    def test_line_break_in_source_name_cannot_inject_exiftool_arguments(self):
        bad = self.source / 'image\n-ignoreMinorErrors.jpg'
        with patch('sortmedia.metadata.subprocess.run') as run:
            with self.assertRaisesRegex(MetadataError, 'line breaks'):
                metadata_for_files([bad])
        run.assert_not_called()

    def test_late_batch_failure_stops_sorting_normalization_and_cleanup(self):
        for index in range(250):
            (self.source / f'photo-{index}.jpg').write_bytes(b'fixture')
        operations = (
            lambda: run_job(self.config, self.state, QuietReporter()),
            lambda: plan_filename_normalization(self.source, self.config),
            lambda: scan_live_photo_videos(self.source),
        )
        for operation in operations:
            batches = []
            def read(*args, **kwargs):
                paths = kwargs['input'].splitlines()
                batches.append(paths)
                if len(batches) == 2:
                    raise subprocess.CalledProcessError(1, ['exiftool'], stderr='Last batch could not be read')
                return response([{'SourceFile': path} for path in paths])
            with self.subTest(operation=operation), patch('sortmedia.metadata.subprocess.run', side_effect=read):
                with self.assertRaisesRegex(MetadataError, 'Last batch could not be read'):
                    operation()
            self.assertEqual([len(batch) for batch in batches], [250, 1])
            self.assertEqual(len(list(self.source.iterdir())), 251)
            self.assert_untouched()

    def test_cli_reports_metadata_failure_as_error_in_text_and_json(self):
        for json_mode in (False, True):
            output, errors = io.StringIO(), io.StringIO()
            args = ['--folder', str(self.source), '--move', '--destination', str(self.root / 'out')]
            if json_mode:
                args.append('--json')
            with self.subTest(json=json_mode), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), patch('sortmedia.metadata.subprocess.run', return_value=response([self.record(Error='Unreadable metadata')])):
                self.assertEqual(main(args), 1)
            if json_mode:
                records = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertEqual(records[-1]['event'], 'error')
                self.assertIn('Unreadable metadata', records[-1]['message'])
                self.assertFalse(any(record['event'] == 'summary' for record in records))
            else:
                self.assertIn('Unreadable metadata', errors.getvalue())
                self.assertNotIn('Done:', output.getvalue())
            self.assert_untouched()
            self.assertFalse((self.source / '.sortmedia').exists())

    def test_maintenance_menu_reports_metadata_error_without_apply_prompt(self):
        # Without a config, choices 2 and 6 are cleanup and normalization.
        for choice in ('2', '6'):
            answers = iter([choice, '', '', ''])
            output, errors = io.StringIO(), io.StringIO()
            with self.subTest(choice=choice), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), patch('sortmedia.metadata.subprocess.run', return_value=response([self.record(Error='Cannot read this file')])):
                status = interactive_menu(self.source, lambda _: next(answers))
            self.assertEqual(status, 1)
            self.assertIn('Cannot read this file', errors.getvalue())
            self.assertNotIn('Type RENAME', output.getvalue())
            self.assertNotIn('No confirmed', output.getvalue())
            self.assertFalse((self.source / '.sortmedia').exists())

    def test_successful_batch_count_is_informational_but_warnings_still_fail(self):
        other = self.source / 'other.jpg'
        other.write_bytes(b'fixture')
        records = [self.record(), {'SourceFile': str(other)}]
        for stderr in ('    2 image files read\n', '    2 image files read\nWarning: truncated metadata\n'):
            with self.subTest(stderr=stderr), patch('sortmedia.metadata.subprocess.run', return_value=response(records, stderr)):
                if 'Warning' in stderr:
                    with self.assertRaisesRegex(MetadataError, 'truncated metadata'):
                        metadata_for_files([self.photo, other])
                else:
                    self.assertEqual(set(metadata_for_files([self.photo, other])), {self.photo, other})
        with patch('sortmedia.metadata.subprocess.run', return_value=response([self.record()], '    2 image files read\n')):
            with self.assertRaisesRegex(MetadataError, 'missing file records'):
                metadata_for_files([self.photo, other])
