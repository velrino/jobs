#!/usr/bin/env python3
"""Collect recent remote technology leads for human review."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError

from discovery import gupy, workable
from discovery.common import SAO_PAULO, normalize
from jobs import ROOT, repository_issues

PROVIDERS = {'gupy': gupy, 'workable': workable}
SOURCE_ERROR = (URLError, TimeoutError, ValueError, KeyError, TypeError, ConnectionError)


def save(path, value):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False, encoding='utf-8') as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write('\n')
    Path(file.name).replace(path)


def cached(directory, identity, resume, collect):
    name = sha256(json.dumps(identity).encode()).hexdigest()
    path = directory / name
    if resume and path.exists():
        return json.loads(path.read_text()), True
    value = collect()
    save(path, value)
    return value, False


def identifiers(key, url):
    values = {key, url.rstrip('/')} - {''}
    match = re.match(r'https://jobs\.workable\.com/view/([a-zA-Z0-9]+)(?:/|$)', url)
    if match:
        values.add('workable/view/' + match[1])
    return values


def existing(repo):
    remote, local, titles = set(), set(), set()
    for issue in repository_issues(repo):
        body = issue['body'] or ''
        remote.update(re.findall(r'<!--\s*job-source:\s*([^\s]+)\s*-->', body))
        for url in re.findall(r'https://[^\s<>)\]]+', body):
            remote.update(identifiers('', url.split('?')[0]))
        title = re.match(r'\[(.+?)\] (.+) — ', issue['title'])
        if title:
            titles.add((normalize(title[1]), normalize(title[2])))
    for path in (ROOT / 'jobs').glob('*.json'):
        job = json.loads(path.read_text())
        local.update(identifiers(job['source_key'], job['source_url']))
        titles.add((normalize(job['company']), normalize(job['job_title'])))
    return remote, local, titles


def review_order(candidate):
    title = normalize(candidate['job_title'])
    levels = (r'\b(?:estagi\w*|intern|internship|trainee|new grad|entry.level)\b',
              r'\b(?:junior|jr)\b', r'\b(?:pleno|plena|pl|mid.level)\b')
    rank = next((i for i, pattern in enumerate(levels) if re.search(pattern, title)), len(levels))
    return rank, normalize(candidate['company']), title


def collect_source(name, streams, run, since, today, resume, max_pages, index):
    provider = PROVIDERS[name]
    remote, local, previous_titles = index
    counts = Counter()
    leads, boards, pending, review = {}, {}, [], []
    for stream in streams:
        cursor, seen, fetched = None, set(), 0
        while cursor not in seen:
            if max_pages and fetched >= max_pages:
                pending.append(dict(stream=stream, cursor=cursor, reason='page budget'))
                break
            seen.add(cursor)
            try:
                (rows, next_cursor), hit = cached(
                    run / 'cache', [name, stream, cursor], resume,
                    lambda: provider.page(stream, cursor, since, today))
            except SOURCE_ERROR as error:
                pending.append(dict(stream=stream, cursor=cursor, reason=str(error)))
                break
            fetched += int(not hit)
            counts['pages'] += 1
            for row in rows:
                leads[row['source_key']] = row
                boards[row['board_url']] = row['company']
            if next_cursor is None:
                break
            cursor = next_cursor
        else:
            pending.append(dict(stream=stream, cursor=cursor, reason='repeated cursor'))

    counts['unique_leads'] = len(leads)
    seen_ids = set()
    for lead in leads.values():
        ids = identifiers(lead['source_key'], lead['source_url'])
        if ids & seen_ids:
            continue
        seen_ids.update(ids)
        if ids & remote:
            counts['already_on_github'] += 1
            continue
        if ids & local:
            counts['already_local_only'] += 1
            continue
        try:
            candidate, _ = cached(run / 'cache', ['detail', lead['source_key']], resume,
                                  lambda: provider.verify(lead, since, today))
        except SOURCE_ERROR as error:
            if isinstance(error, HTTPError) and error.code in (404, 410):
                counts['closed_or_excluded'] += 1
            else:
                pending.append(dict(source_url=lead['source_url'], reason=str(error)))
            continue
        if candidate:
            review.append(candidate)
        else:
            counts['closed_or_excluded'] += 1
    title_counts = Counter((normalize(j['company']), normalize(j['job_title'])) for j in review)
    for candidate in review:
        title = normalize(candidate['company']), normalize(candidate['job_title'])
        candidate['review_similar_title'] = title_counts[title] > 1 or title in previous_titles
    counts['new_for_review'] = len(review)
    return dict(counts=dict(counts), boards=boards, pending=pending, candidates=sorted(review, key=review_order))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', default='velrino/jobs')
    parser.add_argument('--source', action='append', choices=PROVIDERS)
    parser.add_argument('--max-pages', type=int, default=5, help='New pages per search per invocation; 0 for unlimited')
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument('--output-root', type=Path, default=ROOT / '.local/discovery')
    dest.add_argument('--resume', type=Path, help='Resume the printed run directory on the same São Paulo date')
    args = parser.parse_args()
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', args.repo) or args.max_pages < 0:
        parser.error('Expected owner/repo and a nonnegative page budget')
    today = datetime.now(SAO_PAULO).date()
    sources = list(dict.fromkeys(args.source or PROVIDERS))
    settings = dict(repo=args.repo, date=today.isoformat(), sources=sources)
    if args.resume:
        run = args.resume.resolve()
        saved = json.loads((run / 'run.json').read_text())
        if args.source is None:
            sources = settings['sources'] = saved['sources']
        if settings != saved:
            parser.error('Resume requires the same repository, sources and São Paulo date')
    else:
        args.output_root.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix=f'{today}-', dir=args.output_root)).resolve()
        (run / 'cache').mkdir()
        save(run / 'run.json', settings)
    print(f'Run directory: {run}', flush=True)
    index = existing(args.repo)
    report = dict(settings, since=(today - timedelta(days=7)).isoformat(), sources={})
    failed = False
    for name in sources:
        result = collect_source(name, PROVIDERS[name].streams(), run, date.fromisoformat(report['since']),
                                today, bool(args.resume), args.max_pages, index)
        report['sources'][name] = result
        failed |= any(item['reason'] != 'page budget' for item in result['pending'])
        save(run / 'review.json', report)
        print(f"{name}: {result['counts']}, pending: {len(result['pending'])}", flush=True)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
