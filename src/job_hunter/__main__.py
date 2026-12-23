"""Concurrent source scheduling and immediate vacancy delivery."""
import argparse
import json
import os
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path
from .data_boards import DataFetcher
from .data_roles import DataRoles, ORIGINS
from .http import HttpClient
from .models import utcnow
from .notify import deliver, send_test
from .posting_dates import publication_candidate
from .store import Store
from .social import ingest


def scan(company, client):
    started=utcnow()
    roles=DataRoles()
    fetcher=DataFetcher(client,roles,max_details=company['source'].get('max_details',80))
    result=fetcher.fetch(company)
    fetcher.date_lookups=0
    rows=[]
    for job in result.jobs:
        job.metadata.update(origin=company.get('origin'),adapter=result.adapter)
        if company.get('recommend_to_friend_pct') is not None:
            job.metadata['known_recommendation']=company['recommend_to_friend_pct']
        assessment=roles.evaluate(job)
        if assessment:
            if not publication_candidate(job,accept_employer_dates=True):
                fetcher.lookup_date(job)
            rows.append((job,assessment))
    summary=result.summary()
    summary['elapsed_with_screen_seconds']=(utcnow()-started).total_seconds()
    summary['matched_conditions']=len(rows)
    return started,summary,rows


def source_targets(companies,store):
    for company in companies:
        yield company
        for extra in company.get('additional_sources',[]):
            yield {**company,'source':extra['source'],'cadence_minutes':extra['cadence_minutes'],
                   'source_key':company['id']+'#'+extra['id'],'source_channel':extra.get('channel','official')}


def run(companies, store, *, force=False, workers=12, send=False, limit=None):
    now=utcnow()
    environment='cloud' if os.environ.get('GITHUB_ACTIONS')=='true' else 'local'
    run_id=os.environ.get('GITHUB_RUN_ID')
    if run_id:store.run_started(run_id,os.environ.get('GITHUB_EVENT_NAME','unknown'))
    due=[]
    for company in source_targets(companies,store):
        if company.get('origin') and company['origin'] not in ORIGINS:
            continue
        source_id=company.get('source_key',company['id'])
        previous=store.last_status(source_id,environment)
        last=store.last_check(source_id,environment)
        cadence=company.get('cadence_minutes',60)
        if previous and json.loads(previous['summary']).get('status') in {'blocked','rate_limited','robots_denied','robots_unavailable'}:
            cadence=max(cadence,60)
        if force or last is None or now-last >= timedelta(minutes=cadence):
            # Prioritize the longest overdue checks while distributing first-run sources.
            overdue=(now-last).total_seconds()-cadence*60 if last else 3600-company['rank']
            due.append((overdue,company))
    due.sort(key=lambda item:(-item[0],item[1]['rank']))
    due=[company for _,company in due[:limit]]
    client=HttpClient(timeout=8,retries=0,max_bytes=12_000_000)
    if send:
        deliver(store)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures={pool.submit(scan,c,client):(c,utcnow()) for c in due}
        for future in as_completed(futures):
            company,started=futures[future]
            source_id=company.get('source_key',company['id'])
            try:
                started,summary,rows=future.result()
                for job,assessment in rows:
                    store.observe(job,assessment,kind=company.get('source_channel','official'))
                    if send:
                        deliver(store)
            except Exception as error:
                summary={'status':'error','complete':False,'messages':[f'{type(error).__name__}: {error}']}
            summary['environment']=environment
            store.checked(source_id,started,summary)
            print(json.dumps({'company':company['name'],'source_id':source_id,**summary}),flush=True)
    store.prune_checks()
    if run_id:store.run_finished(run_id,len(due))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=Path('config/employers.json'))
    parser.add_argument('--state',default='state/hunter.sqlite3')
    parser.add_argument('--rank',type=int,action='append')
    parser.add_argument('--workers',type=int,default=12)
    parser.add_argument('--limit',type=int,default=None)
    parser.add_argument('--force',action='store_true')
    parser.add_argument('--send',action='store_true')
    parser.add_argument('--ingest',type=Path,help='Import a verified announcement from an authorized source')
    parser.add_argument('--inbox',type=Path,help='Process reviewed announcement JSON files before scanning')
    parser.add_argument('--inbox-only',action='store_true')
    parser.add_argument('--test-notification',action='store_true',
                        help='Publish one test alert to NTFY_TOPIC and exit')
    args=parser.parse_args()
    if args.test_notification:
        try:
            message_id=send_test()
        except RuntimeError as error:
            parser.error(str(error))
        print(json.dumps({'status':'published','message_id':message_id}))
        return
    companies=json.loads(args.config.read_text(encoding='utf-8-sig'))
    store=Store(args.state)
    if args.inbox:
        employers={c['id']:c for c in companies}
        for path in sorted(args.inbox.glob('*.json')):
            content=path.read_bytes();digest=sha256(content).hexdigest()
            if store.imported(digest):continue
            try:
                post=json.loads(content)
                company=employers.get(post.get('company_id'))
                identity=ingest(store,company,post) if company else None
                store.record_import(digest,'accepted' if identity else 'rejected')
                if identity and args.send:deliver(store)
            except (ValueError,TypeError,KeyError) as error:
                store.record_import(digest,'invalid')
                print(f'Announcement {path.name}: {type(error).__name__}',flush=True)
    if args.inbox_only:
        if args.send:deliver(store)
        return
    if args.ingest:
        post=json.loads(args.ingest.read_text(encoding='utf-8-sig'))
        company=next((x for x in companies if x['id']==post.get('company_id')),None)
        if company is None:
            parser.error('Announcement employer is outside the watchlist')
        if not ingest(store,company,post):
            parser.error('Announcement does not meet the author, vacancy, or relevance evidence checks')
        if args.send: deliver(store)
    else:
        if args.rank:
            companies=[c for c in companies if c['rank'] in args.rank]
        run(companies,store,force=args.force,workers=args.workers,send=args.send,limit=args.limit)


if __name__=='__main__':
    main()
