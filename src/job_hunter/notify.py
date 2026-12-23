"""Immediate ntfy delivery. The topic is supplied through a private environment variable."""
import json
import os
import urllib.request
from uuid import uuid4
from .models import parse_date, utcnow


def notification(row):
    p = json.loads(row['payload'])
    a = p['assessment']
    published = parse_date(p['publication']['value'])
    detected = parse_date(row['detected_at'])
    lines = [p['title'] + ' — ' + p['company'], 'Source: ' + p['kind'],
             'Published: ' + published.isoformat(), 'Detected: ' + detected.isoformat(),
             f'Publication → detection: {(detected-published).total_seconds():.0f}s']
    if p.get('author'):
        lines.append('Author: ' + p['author'])
    lines.extend(['Assessment: ' + a['status'], 'Location: ' + (p['location'] or 'unconfirmed'),
                  'Portugal base: ' + (str(a['salary']) if a['salary'] else 'unconfirmed'),
                  'Confirmed: ' + (', '.join(a.get('confirmed',[])) or 'see listing'),
                  'Unconfirmed: ' + (', '.join(a['unknown']) or 'none'), p['link']])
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


def deliver(store, topic=None):
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        return []
    deliveries=[]
    pending=store.pending()
    if not pending:
        return deliveries
    try:
        request=urllib.request.Request(f'https://ntfy.sh/{topic}/json?poll=1&since=12h&_={uuid4().hex}',headers={'Cache-Control':'no-cache'})
        with urllib.request.urlopen(request,timeout=10) as response:
            previous={event.get('sequence_id'): event.get('id') for line in response if line.strip() for event in [json.loads(line)] if event.get('sequence_id')}
    except (OSError,ValueError):
        previous={}
    for row in pending:
        payload=json.loads(row['payload'])
        try:
            message_id=previous.get(row['id']) or publish(topic,notification(row),'Data engineering vacancy',payload['link'],sequence_id=row['id'])
        except (OSError,ValueError,KeyError) as error:
            print('Notification pending:',type(error).__name__,flush=True)
            break
        store.delivered(row['id'],message_id)
        deliveries.append({'id':row['id'],'delivery_seconds':(utcnow()-parse_date(row['detected_at'])).total_seconds()})
    return deliveries
