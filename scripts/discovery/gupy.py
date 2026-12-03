"""Discover remote openings in Gupy's public portal and verify employer pages."""
import json
import re
from urllib.parse import urlencode, urlsplit

from .common import fetch, local_date, tech_title


def streams():
    return ['remote']


def page(stream, cursor, since, today):
    offset = int(cursor or 0)
    params = dict(limit=100, offset=offset, workplaceType='remote', sortBy='publishedDate', sortOrder='desc')
    result = json.loads(fetch('https://portal.gupy.io/api/job-search/jobs?' + urlencode(params)))
    rows = result['data']
    leads = []
    for row in rows:
        if row['workplaceType'] != 'remote' or not tech_title(row['name']):
            continue
        if not since <= local_date(row['publishedDate']) <= today:
            continue
        host = urlsplit(row['jobUrl']).hostname or ''
        match = re.fullmatch(r'([a-z0-9-]+)\.gupy\.io', host)
        if not match or not str(row['id']).isdigit():
            continue
        uid = str(row['id'])
        leads.append(dict(source_key=f'gupy:{match[1]}:{uid}', source_url=f'https://{host}/jobs/{uid}',
                          job_title=row['name'], company=row['careerPageName'], board_url=f'https://{host}'))
    more = (len(rows) >= result['pagination']['limit']
            and local_date(rows[-1]['publishedDate']) >= since)
    return leads, str(offset + len(rows)) if more else None


def verify(lead, since, today):
    html = fetch(lead['source_url'])
    script = re.search(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not script:
        raise ValueError('Gupy page has no public job data')
    job = json.loads(script[1])['props']['pageProps'].get('job')
    if not job or job['status'] != 'published' or job['publicationType'] != 'external':
        return None
    posted = local_date(job['publishedAt'])
    if (str(job['id']) != lead['source_key'].rsplit(':', 1)[1] or not since <= posted <= today
            or job.get('jobType') == 'vacancy_type_talent_pool' or job['workplaceType'] != 'remote'
            or job.get('addressCountryShortName') != 'BR' or not tech_title(job['name'])):
        return None
    if job.get('registerEndDate') and job['registerEndDate'][:10] < today.isoformat():
        return None
    if not re.search(r'/candidates/applications/|Candidatar-se|Apply for (?:this|the) job', html, re.I):
        return None
    return dict(lead, job_title=job['name'], published_on=posted.isoformat(), location='Brazil')
