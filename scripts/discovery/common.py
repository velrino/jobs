"""Shared helpers for collecting public vacancy evidence."""
from datetime import date, datetime
import json
import re
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SAO_PAULO = ZoneInfo('America/Sao_Paulo')


def fetch(url):
    for attempt in range(3):
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; public job discovery)'})
            with urlopen(request, timeout=20) as response:
                return response.read().decode('utf-8')
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            wait = error.headers.get('Retry-After')
            if wait and (not wait.isdigit() or int(wait) > 60):
                raise
            time.sleep(int(wait) if wait else 2 ** attempt)
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def local_date(stamp):
    if len(stamp) == 10:
        return date.fromisoformat(stamp)
    timestamp = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    return timestamp.astimezone(SAO_PAULO).date() if timestamp.tzinfo else timestamp.date()


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))


def tech_title(title):
    title = normalize(title)
    if re.search(r'banco de talentos|talent pool|cadastro reserva', title):
        return False
    return bool(re.search(
        r'software|desenvolved|desarrollad|developer|programador|dados|\bdata\b|analytics|'
        r'\bbi\b|engenharia de sistemas|analista de sistemas|business analyst|'
        r'\b(?:ti|it|qa|ux|ui|sre|erp|sap|dba|noc|soc|crm|ai|ia)\b|'
        r'full.?stack|front.?end|back.?end|cloud|devops|devsecops|machine learning|'
        r'seguranca da informacao|ciberseguranca|cybersecurity|security engineer|'
        r'suporte tecnico|technical support|product (?:manager|designer|owner|engineer)|'
        r'infraestrutura de ti|tecnologia|mobile|salesforce|platform engineer|tech lead', title))


def state_json(page):
    _, marker, tail = page.partition('initialState: ')
    if not marker:
        raise ValueError('Workable page has no public search state')
    return json.JSONDecoder().raw_decode(tail)[0]
