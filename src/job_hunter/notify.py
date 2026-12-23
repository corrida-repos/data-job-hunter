"""Immediate ntfy delivery. The topic is supplied through a private environment variable."""
import json
import os
import urllib.request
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
                  'Unconfirmed: ' + (', '.join(a['unknown']) or 'none'), p['link']])
    return '\n'.join(lines)


def publish(topic, message, title, link):
    body = json.dumps({'topic':topic,'message':message,'title':title,'click':link,'priority':4}).encode()
    request = urllib.request.Request('https://ntfy.sh/',body,{'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=12) as response:
        return json.load(response)['id']


def deliver(store, topic=None):
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        return []
    deliveries=[]
    for row in store.pending():
        payload=json.loads(row['payload'])
        try:
            message_id=publish(topic,notification(row),'Data engineering vacancy',payload['link'])
        except (OSError,ValueError,KeyError) as error:
            print('Notification pending:',type(error).__name__,flush=True)
            break
        store.delivered(row['id'],message_id)
        deliveries.append({'id':row['id'],'delivery_seconds':(utcnow()-parse_date(row['detected_at'])).total_seconds()})
    return deliveries
