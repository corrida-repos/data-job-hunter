"""Immediate ntfy delivery. The topic is supplied through a private environment variable."""
import json
import os
import re
import urllib.request
import urllib.error
from datetime import timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import uuid4
from .models import parse_date, utcnow


def notification(row):
    p = json.loads(row['payload'])
    a = p['assessment']
    candidate = p.get('publication') or {}
    published = parse_date(candidate.get('value'))
    publication = 'unverified'
    if published:
        publication = (published.date().isoformat()
                       if p.get('publication_precision') == 'day' else published.isoformat())
        qualifier = {
            'last_published': 'last published',
            'opened': 'listing opened',
            'released': 'listing released',
            'posting_start': 'posting start',
        }.get(candidate.get('kind'))
        if qualifier:
            publication += f' ({qualifier})'
    salary = 'unconfirmed'
    if a.get('salary'):
        low, high = a['salary']
        salary = f'€{high:,}'
        if not low:
            salary = 'up to ' + salary
        elif low != high:
            salary = f'€{low:,}–' + salary
    return '\n'.join([
        f"{p['title']} — {p['company']}",
        f"Source: {p['kind']}",
        f"First found: {row['first_seen']}",
        f"Publication date: {publication}",
        f"Assessment: {a['status']}",
        f"Location: {p.get('location') or 'unconfirmed'}",
        f"Portugal base: {salary}",
        p['link'],
    ])


LOGO_DIRECTORY = Path('assets/company-logos')
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RAW_REPOSITORY = 'https://raw.githubusercontent.com/corrida-repos/data-job-hunter'


def company_logo_url(company_id, *, preview=False):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', company_id):
        return None
    path = LOGO_DIRECTORY / f'{company_id}.png'
    if not (REPOSITORY_ROOT / path).is_file():
        return None
    preview_path = LOGO_DIRECTORY / 'previews' / path.name
    if preview and (REPOSITORY_ROOT / preview_path).is_file():
        path = preview_path
    revision = os.environ.get('GITHUB_SHA', '')
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        revision = 'main'
    return f'{RAW_REPOSITORY}/{revision}/{path.as_posix()}'


def publish(topic, message, title, link, sequence_id=None, *, logo_url=None, logo_attachment_url=None):
    payload = {'topic': topic, 'message': message, 'title': title, 'priority': 4}
    if link:
        payload['click'] = link
    if sequence_id:
        payload['sequence_id'] = sequence_id
    if logo_url:
        payload.update(attach=logo_attachment_url or logo_url, filename='company-logo.png', icon=logo_url)
    body = json.dumps(payload).encode()
    request = urllib.request.Request('https://ntfy.sh/',body,{'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=12) as response:
        return json.load(response)['id']


def send_test(topic=None, *, logo_employer=None):
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        raise RuntimeError('NTFY_TOPIC is not configured')
    logo_url = company_logo_url(logo_employer) if logo_employer else None
    if logo_employer and not logo_url:
        raise RuntimeError('No stored logo for the requested employer ID')
    message = (
        'Data Job Hunter test notification\n'
        'This confirms ntfy publishing is working.\n'
        'No vacancy alert was created.'
    )
    link = 'https://github.com/corrida-repos/data-job-hunter'
    if logo_url:
        message = 'Company logo preview.'
        link = None
    message_id = publish(
        topic,
        message,
        'Data Job Hunter test',
        link,
        sequence_id='data-job-hunter-test',
        logo_url=logo_url,
        logo_attachment_url=company_logo_url(logo_employer, preview=True) if logo_url else None,
    )
    return message_id


def retry_after_seconds(value):
    if value is not None:
        try:
            return int(value)
        except ValueError:
            try:
                return (parsedate_to_datetime(value)-utcnow()).total_seconds()
            except (TypeError, ValueError):
                pass
    return 300


def deliver(store, topic=None):
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        raise RuntimeError('NTFY_TOPIC is not configured')
    deliveries=[]
    discovery_acknowledgements=0
    pending=store.pending()
    if not pending:
        return deliveries
    try:
        request=urllib.request.Request(
            f'https://ntfy.sh/{topic}/json?poll=1&since=all&_={uuid4().hex}',
            headers={'Cache-Control':'no-cache'})
        previous={}
        with urllib.request.urlopen(request,timeout=10) as response:
            for line in response:
                if not line.strip():
                    continue
                event=json.loads(line)
                if event.get('event') == 'message' and event.get('sequence_id'):
                    previous[event['sequence_id']]=event['id']
    except (OSError,ValueError,KeyError,AttributeError) as error:
        retry_at=utcnow()+timedelta(minutes=5)
        for row in pending:
            store.retry(row['id'],retry_at,'history_unavailable')
        print('Notification history unavailable:',type(error).__name__,flush=True)
        return deliveries
    for row in pending:
        payload=json.loads(row['payload'])
        try:
            message_id=previous.get(row['id'])
            if not message_id:
                message_id=publish(topic,notification(row),'Data engineering vacancy',payload['link'],
                                   sequence_id=row['id'],logo_url=company_logo_url(row['company']))
        except urllib.error.HTTPError as error:
            if error.code==429:
                retry=retry_after_seconds(error.headers.get('Retry-After') if error.headers else None)
                store.retry(row['id'],utcnow()+timedelta(seconds=min(max(retry,30),3600)),'rate_limited')
            else:
                store.retry(row['id'],utcnow()+timedelta(minutes=5),'transient_http')
            continue
        except (urllib.error.URLError,TimeoutError,OSError) as error:
            store.retry(row['id'],utcnow()+timedelta(minutes=5),'ambiguous_timeout')
            continue
        except (ValueError,KeyError,TypeError) as error:
            print('Notification pending:',type(error).__name__,flush=True)
            store.retry(row['id'],utcnow()+timedelta(minutes=5),'permanent_item')
            continue
        store.delivered(row['id'],message_id)
        discovery_acknowledgements += payload.get('selection') == 'first_discovery'
        deliveries.append({'id':row['id'],'delivery_seconds':(utcnow()-parse_date(row['detected_at'])).total_seconds()})
    if deliveries:
        print(json.dumps({'vacancy_acknowledgements':len(deliveries),
                          'first_discovery_acknowledgements':discovery_acknowledgements}),flush=True)
    return deliveries
