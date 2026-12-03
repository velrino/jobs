from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import discover
from discovery import gupy, workable


TODAY = date(2026, 12, 3)
SINCE = date(2026, 11, 26)


class DiscoveryTests(unittest.TestCase):
    def test_gupy_full_page_with_capped_total_still_advances(self):
        row = dict(id=42, name='Analista de Dados', workplaceType='remote',
                   publishedDate='2026-12-01T12:00:00Z', careerPageName='Example',
                   jobUrl='https://example.gupy.io/job/token?tracking=true')
        data = dict(data=[row], pagination=dict(limit=1, total=1))
        with patch.object(gupy, 'fetch', return_value=json.dumps(data)):
            rows, cursor = gupy.page('remote', None, SINCE, TODAY)
        self.assertEqual(cursor, '1')
        self.assertEqual(rows[0]['source_url'], 'https://example.gupy.io/jobs/42')

    def test_workable_uses_original_date_and_applicant_country_list(self):
        lead = dict(source_url='https://jobs.workable.com/view/A/role', job_title='Data Engineer')
        job = dict(url=lead['source_url'], title=lead['job_title'], state='published', workplace='remote')
        node = {'@type': 'JobPosting', 'title': job['title'], 'directApply': True,
                'jobLocationType': 'TELECOMMUTE', 'datePosted': '2026-11-26',
                'applicantLocationRequirements': [{'name': 'Argentina'}, {'name': 'Brazil'}]}
        for regions, posted, accepted in [
            (node['applicantLocationRequirements'], '2026-11-26', True),
            ({'name': 'Chile'}, '2026-12-03', False), ({'name': 'Brazil'}, '2026-11-25', False)]:
            with self.subTest(regions=regions, posted=posted):
                node.update(applicantLocationRequirements=regions, datePosted=posted)
                html = ('initialState: ' + json.dumps({'detail': {'data': job}}) +
                        '<script type="application/ld+json">' + json.dumps(node) + '</script>')
                with patch.object(workable, 'fetch', return_value=html):
                    self.assertEqual(bool(workable.verify(lead, SINCE, TODAY)), accepted)

    def test_resume_keeps_successes_retries_failure_and_rechecks_existing(self):
        rows = [dict(source_key=f'gupy:test:{i}', source_url=f'https://test.gupy.io/jobs/{i}',
                     job_title='Software Engineer', company='Test', board_url='https://test.gupy.io')
                for i in range(4)]
        known = {rows[0]['source_key']}
        index = known, set(), set()
        with TemporaryDirectory() as folder:
            run = Path(folder)
            (run / 'cache').mkdir()
            def collect(resume, limit=0):
                return discover.collect_source('gupy', ['remote'], run, SINCE, TODAY, resume, limit, index)
            with patch.object(gupy, 'page', return_value=(rows[:2], 'next')), \
                 patch.object(gupy, 'verify', return_value=rows[1]):
                first = collect(False, 1)
                self.assertEqual(first['pending'][0]['cursor'], 'next')
            with patch.object(gupy, 'page', side_effect=TimeoutError('temporary')) as page, \
                 patch.object(gupy, 'verify') as verify:
                second = collect(True)
                self.assertEqual(second['pending'][0]['reason'], 'temporary')
                page.assert_called_once_with('remote', 'next', SINCE, TODAY)
                verify.assert_not_called()
            known.add(rows[1]['source_url'])
            with patch.object(gupy, 'page', return_value=(rows[2:], None)), \
                 patch.object(gupy, 'verify', side_effect=lambda lead, *_: lead):
                last = collect(True)
            self.assertFalse(last['pending'])
            self.assertEqual(last['counts']['already_on_github'], 2)
            self.assertEqual(len(last['candidates']), 2)
            self.assertTrue(all(j['review_similar_title'] for j in last['candidates']))
