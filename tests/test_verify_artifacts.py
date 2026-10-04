"""Acceptance logic fixtures never read historical runs or invoke a live model.

ZIP/XML and a minimal PNG header exercise verifier decisions only. PDF text is
mocked; real PDF rendering and visual review remain separate live acceptance.
"""
import copy
import json
from pathlib import Path
import runpy
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CHECKER = runpy.run_path(str(ROOT / 'bin/verify-artifacts'))
VERIFY = CHECKER['verify']
RUN_ID = '20261002T000000Z-01234567'
MARKER = CHECKER['MARKER']
TITLE = CHECKER['TITLE']
SHEET_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'


class ArtifactVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='harness-verifier-test-')
        self.root = Path(self.temporary.name).resolve()
        self.directory = self.root / '.runs' / RUN_ID
        self.output = self.directory / 'artifacts'
        self.output.mkdir(parents=True)
        self.write_json('command.json', {
            'argv': ['fcc-claude', '--model', CHECKER['MODEL']],
            'loaded_skills': [{'name': 'office-artifacts'}],
            'environment_overrides': {'CLAUDE_HARNESS_ARTIFACT_DIR': str(self.output)},
        })
        self.write_json('status.json', {'profile': 'artifacts'})
        self.write_json('result.json', {'status': 'completed'})
        (self.directory / 'loaded-skills.md').write_text('Disposable test workflow context.\n')
        with zipfile.ZipFile(self.output / 'harness-smoke.docx', 'w') as archive:
            archive.writestr('word/document.xml', f'<document><p>{TITLE}</p><p>Verification</p><p>{MARKER}</p></document>')
        with zipfile.ZipFile(self.output / 'harness-smoke.pptx', 'w') as archive:
            archive.writestr('ppt/slides/slide1.xml', f'<slide><title>{TITLE}</title><text>{MARKER}</text><text>Count: 37</text></slide>')
        self.write_workbook()
        (self.output / 'harness-smoke.pdf').write_bytes(b'%PDF-1.4\nDisposable fixture; extraction is mocked.\n')
        (self.output / 'harness-smoke-page.png').write_bytes(
            b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', 827, 1170))
        self.events = [{
            'type': 'system', 'subtype': 'init', 'model': CHECKER['MODEL'],
            'tools': sorted(CHECKER['TOOLS']),
            'mcp_servers': [{'name': 'artifacts', 'status': 'connected'}],
        }]
        for extension in ('pdf', 'docx', 'xlsx', 'pptx'):
            self.record_call('create-' + extension, 'artifact_create',
                             {'format': extension, 'filename': 'harness-smoke.' + extension})
            self.record_call('inspect-' + extension, 'artifact_inspect',
                             {'path': str(self.output / ('harness-smoke.' + extension))})
        self.record_call('read-sheet', 'artifact_sheet_read',
                         {'path': str(self.output / 'harness-smoke.xlsx'), 'sheet': 'Checks', 'range': 'A1:B3'})
        self.record_call('render-pdf', 'artifact_render_pdf',
                         {'path': str(self.output / 'harness-smoke.pdf'), 'page': 1, 'filename': 'harness-smoke-page.png'})

    def tearDown(self):
        self.temporary.cleanup()

    def write_json(self, name, value):
        (self.directory / name).write_text(json.dumps(value))

    def write_workbook(self, b3_kind='number'):
        def element(name):
            return '{' + SHEET_NS + '}' + name
        worksheet = ET.Element(element('worksheet'))
        data = ET.SubElement(worksheet, element('sheetData'))
        for row_number, values in enumerate((('Item', 'Value'), ('Marker', MARKER), ('Count', 37)), 1):
            row = ET.SubElement(data, element('row'), r=str(row_number))
            for column, value in zip(('A', 'B'), values):
                coordinate = column + str(row_number)
                is_number = coordinate == 'B3' and b3_kind != 'string'
                cell = ET.SubElement(row, element('c'), r=coordinate, t='n' if is_number else 'inlineStr')
                if is_number:
                    if b3_kind == 'formula':
                        ET.SubElement(cell, element('f')).text = '37'
                    ET.SubElement(cell, element('v')).text = '37'
                else:
                    inline = ET.SubElement(cell, element('is'))
                    ET.SubElement(inline, element('t')).text = str(value)
        workbook = ET.Element(element('workbook'))
        sheets = ET.SubElement(workbook, element('sheets'))
        ET.SubElement(sheets, element('sheet'), name='Checks', sheetId='1')
        with zipfile.ZipFile(self.output / 'harness-smoke.xlsx', 'w') as archive:
            archive.writestr('xl/worksheets/sheet1.xml', ET.tostring(worksheet))
            archive.writestr('xl/workbook.xml', ET.tostring(workbook))

    def record_call(self, identifier, name, arguments):
        self.events.append({'type': 'assistant', 'message': {'content': [{
            'type': 'tool_use', 'id': identifier, 'name': 'mcp__artifacts__' + name, 'input': arguments,
        }]}})
        self.events.append({'type': 'user', 'message': {'content': [{
            'type': 'tool_result', 'tool_use_id': identifier, 'is_error': False,
            'content': [{'type': 'text', 'text': 'Successful disposable fixture result'}],
        }]}})

    def block(self, kind, identifier):
        key = 'id' if kind == 'tool_use' else 'tool_use_id'
        return next(block for event in self.events for block in event.get('message', {}).get('content', [])
                    if block.get('type') == kind and block.get(key) == identifier)

    def verify(self):
        (self.directory / 'stdout.jsonl').write_text(''.join(json.dumps(event) + '\n' for event in self.events))
        with mock.patch.dict(VERIFY.__globals__, {'ROOT': self.root}), \
                mock.patch.object(VERIFY.__globals__['subprocess'], 'run',
                                  return_value=SimpleNamespace(stdout=TITLE + '\n' + MARKER)) as extract:
            report = VERIFY(RUN_ID)
        extract.assert_called_once()
        return report

    def test_valid_fixture_has_all_required_successful_operations(self):
        report = self.verify()
        self.assertTrue(report['accepted'])
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(sum(report['successful_tool_call_counts'].values()), 10)

    def test_numeric_looking_string_does_not_satisfy_numeric_literal(self):
        self.write_workbook('string')
        report = self.verify()
        self.assertTrue(report['checks']['xlsx_cells'], 'The visible value still matches the fixture')
        self.assertFalse(report['checks']['xlsx_numeric_literal'])
        self.assertFalse(report['accepted'])

    def test_reviewed_pinned_model_and_reporter_are_accepted(self):
        model = 'open_router/qwen/qwen3.8-27b:free'
        reporter = 'mcp__reporting__report_result'
        command = json.loads((self.directory / 'command.json').read_text())
        command['argv'][-1] = model
        command['control_tools'] = [reporter]
        self.write_json('command.json', command)
        self.write_json('status.json', {'profile': 'artifacts', 'model': model})
        self.events[0]['model'] = model
        self.events[0]['tools'].append(reporter)
        self.assertTrue(self.verify()['accepted'])
        self.events[0]['tools'].append('Bash')
        self.assertFalse(self.verify()['accepted'])

    def test_unreviewed_route_is_rejected_even_if_cli_echoes_it(self):
        model = 'open_router/unreviewed/model'
        command = json.loads((self.directory / 'command.json').read_text())
        command['argv'][-1] = model
        self.write_json('command.json', command)
        self.write_json('status.json', {'profile': 'artifacts', 'model': model})
        self.events[0]['model'] = model
        self.assertFalse(self.verify()['accepted'])

    def test_formula_with_matching_cache_does_not_satisfy_numeric_literal(self):
        self.write_workbook('formula')
        report = self.verify()
        self.assertTrue(report['checks']['xlsx_cells'], 'The saved formula cache deliberately matches 37')
        self.assertFalse(report['checks']['xlsx_numeric_literal'])
        self.assertFalse(report['accepted'])

    def test_failed_unmatched_and_empty_results_cannot_count_as_inspection(self):
        baseline = copy.deepcopy(self.events)
        for change in ({'is_error': True}, {'tool_use_id': 'unrelated-call'}, {'content': []}):
            with self.subTest(change=change):
                self.events = copy.deepcopy(baseline)
                self.block('tool_result', 'inspect-pdf').update(change)
                report = self.verify()
                tool = 'mcp__artifacts__artifact_inspect'
                self.assertEqual(report['tool_call_counts'][tool], 4)
                self.assertEqual(report['successful_tool_call_counts'][tool], 3)
                self.assertFalse(report['checks']['actual_required_tool_calls'])
                self.assertFalse(report['checks']['four_formats_created_and_inspected'])
                self.assertFalse(report['accepted'])

    def test_wrong_inspection_sheet_and_render_targets_are_rejected(self):
        baseline = copy.deepcopy(self.events)
        cases = [
            ('inspect-pdf', {'path': str(self.output / 'harness-smoke.docx')}, 'four_formats_created_and_inspected'),
            ('read-sheet', {'path': str(self.output / 'other.xlsx')}, 'expected_sheet_read'),
            ('read-sheet', {'range': 'A1:B4'}, 'expected_sheet_read'),
            ('render-pdf', {'path': str(self.output / 'other.pdf')}, 'expected_pdf_rendered'),
            ('render-pdf', {'page': 2}, 'expected_pdf_rendered'),
        ]
        for identifier, change, check in cases:
            with self.subTest(identifier=identifier, change=change):
                self.events = copy.deepcopy(baseline)
                self.block('tool_use', identifier)['input'].update(change)
                report = self.verify()
                self.assertTrue(report['checks']['actual_required_tool_calls'], 'Counts alone cannot prove correct targets')
                self.assertFalse(report['checks'][check])
                self.assertFalse(report['accepted'])


if __name__ == '__main__':
    unittest.main()
