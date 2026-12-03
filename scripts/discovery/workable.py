"""Search Workable and corroborate discovery metadata on the public posting."""
import json
import re
from urllib.parse import urlencode, urlsplit

from .common import fetch, local_date, normalize, state_json, tech_title


def streams():
    return [f'{place}/{term}' for place in ('Brazil', 'Latin America', 'Worldwide')
            for term in ('software', 'data', 'product', 'technical support', 'engineering')]


def places(value):
    if isinstance(value, list):
        return [place for item in value for place in places(item)]
    if isinstance(value, dict):
        return places(value.get('name') or value.get('countryName') or '')
    return [value] if isinstance(value, str) and value.strip() else []


def eligible(locations):
    return any(re.search(r'\b(?:brazil|brasil|br|latam|latin america|south america|'
                         r'america latina|america do sul|worldwide|anywhere in the world)\b',
                         normalize(place)) for place in locations)


def page(stream, cursor, since, today):
    location, term = stream.split('/', 1)
    params = {'query': term, 'location': location}
    if cursor:
        params['pageToken'] = cursor
    state = state_json(fetch('https://jobs.workable.com/search?' + urlencode(params)))
    result = state['api/v1/jobs']['data']
    leads = []
    for job in result['jobs']:
        if job['state'] != 'published' or job['workplace'] != 'remote' or not tech_title(job['title']):
            continue
        # Creation is only a search hint. The posting's datePosted decides acceptance.
        if local_date(job['created']) < since:
            continue
        regions = places(job.get('location')) + places(job.get('locations'))
        if not eligible(regions) and any(place.lower() not in ('telecommute', 'remote') for place in regions):
            continue
        url = urlsplit(job['url'])
        match = re.fullmatch(r'/view/([a-zA-Z0-9]+)(?:/[^/]*)?/?', url.path)
        if not match or url.netloc != 'jobs.workable.com' or url.scheme != 'https':
            continue
        company = job['company']['title']
        slug = re.sub(r'[^a-z0-9]+', '-', normalize(company)).strip('-') or 'company'
        leads.append(dict(source_key=f'workable:{slug}:{match[1]}', source_url='https://jobs.workable.com' + url.path,
                          job_title=job['title'], company=company, board_url=job['company']['url']))
    return leads, result.get('nextPageToken') or None


def verify(lead, since, today):
    html = fetch(lead['source_url'])
    state = state_json(html)
    job = next((entry['data'] for entry in state.values() if isinstance(entry, dict)
                and isinstance(entry.get('data'), dict) and 'workplace' in entry['data']
                and entry['data'].get('url') == lead['source_url']), None)
    if not job:
        raise ValueError('Workable page has no matching vacancy')
    if job['state'] != 'published' or job['workplace'] != 'remote':
        return None
    for script in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        data = json.loads(script)
        nodes = data if isinstance(data, list) else data.get('@graph', [data])
        for node in nodes:
            if node.get('@type') != 'JobPosting' or node.get('title') != job['title']:
                continue
            regions = places(node.get('applicantLocationRequirements'))
            posted = local_date(node['datePosted'])
            if (eligible(regions) and since <= posted <= today and node.get('jobLocationType') == 'TELECOMMUTE'
                    and (not node.get('validThrough') or local_date(node['validThrough']) >= today)
                    and node.get('directApply') is True):
                return dict(lead, job_title=job['title'], published_on=posted.isoformat(), location=', '.join(regions))
            return None
    raise ValueError('Workable page has no matching JobPosting')
