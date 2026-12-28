"""Immediate ntfy delivery. The topic is supplied through a private environment variable."""
import json
import os
import urllib.request
import urllib.error
from datetime import timedelta
from email.utils import parsedate_to_datetime
from uuid import uuid4
from .models import parse_date, utcnow


def notification(row):
    p = json.loads(row['payload'])
    a = p['assessment']
    confirmed = a.get('confirmed', [])
    candidate = p.get('publication') or {}
    published = parse_date(candidate.get('value'))
    lines = [p['title'] + ' — ' + p['company'], 'Source: ' + p['kind']]
    if p.get('selection') == 'first_discovery':
        lines.append('First found: ' + row['first_seen'])
    else:
        lines.append('Detected: ' + row['detected_at'])
    if published:
        label = {
            'last_published': 'Last published',
            'opened': 'Listing opened',
            'released': 'Listing released',
            'posting_start': 'Posting start',
        }.get(candidate.get('kind'), 'Published')
        value = (published.date().isoformat() + ' (calendar date)'
                 if p.get('publication_precision') == 'day' else published.isoformat())
        lines.append(f'{label}: {value}')
    if p['kind'] == 'social' and p.get('author'):
        lines.append('Author: ' + p['author'])
    if p.get('location') and 'Portugal eligibility' in confirmed:
        lines.append('Location: ' + p['location'])
    if a.get('salary'):
        low, high = a['salary']
        amount = f'€{high:,}'
        if not low:
            amount = 'up to ' + amount
        elif low != high:
            amount = f'€{low:,}–' + amount
        lines.append('Portugal annual salary: ' + amount)
    if confirmed:
        lines.append('Confirmed: ' + ', '.join(confirmed))
    lines.append(p['link'])
    return '\n'.join(lines)


def publish(topic, message, title, link, sequence_id=None):
    body = json.dumps({'topic':topic,'message':message,'title':title,'click':link,'priority':4,**({'sequence_id':sequence_id} if sequence_id else {})}).encode()
    request = urllib.request.Request('https://ntfy.sh/',body,{'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=12) as response:
        return json.load(response)['id']


def send_test(topic=None):
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        raise RuntimeError('NTFY_TOPIC is not configured')
    message = (
        'Data Job Hunter test notification\n'
        'This confirms ntfy publishing is working.\n'
        'No vacancy alert was created.'
    )
    message_id = publish(
        topic,
        message,
        'Data Job Hunter test',
        'https://github.com/corrida-repos/data-job-hunter',
        sequence_id='data-job-hunter-test',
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
                message_id=publish(topic,notification(row),'Data engineering vacancy',payload['link'],sequence_id=row['id'])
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
