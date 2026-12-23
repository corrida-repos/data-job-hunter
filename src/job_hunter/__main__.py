"""Scan configured official sources concurrently and dispatch each qualifying detection."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path
from .data_boards import DataFetcher
from .data_roles import DataRoles
from .http import HttpClient
from .models import utcnow
from .notify import deliver
from .posting_dates import publication_candidate
from .store import Store

ORIGINS = {'LU','IS','CH','DK','NO','IE','BE','AT','NL','DE','GB','FI','SE','FR','ES','IT','PT'}


def scan(company, client):
    roles = DataRoles()
    fetcher=DataFetcher(client,roles,max_details=company['source'].get('max_details',80))
    result=fetcher.fetch(company)
    fetcher.date_lookups=0
    rows=[]
    for job in result.jobs:
        job.metadata.update(origin=company.get('origin'),standard_origin_verified=company.get('origin') in ORIGINS,adapter=result.adapter)
        if company.get('recommend_to_friend_pct') is not None:
            job.metadata['known_recommendation']=company['recommend_to_friend_pct']
        assessment=roles.evaluate(job)
        if assessment:
            if not publication_candidate(job,accept_employer_dates=True):
                fetcher.lookup_date(job)
            rows.append((job,assessment))
    return result.summary(),rows


def run(companies, store, *, force=False, workers=12, send=False, limit=None):
    now=utcnow()
    due=[]
    for company in companies:
        last=store.last_check(company['id'])
        if force or last is None or now-last >= timedelta(minutes=company.get('cadence_minutes',60)):
            # Prioritize the longest overdue checks while distributing first-run sources.
            overdue = (now-last).total_seconds() - company.get("cadence_minutes",60)*60 if last else 3600-company["rank"]
            due.append((overdue,company))
    due.sort(key=lambda item: (-item[0],item[1]["rank"]))
    due=[company for _,company in due[:limit]]
    client=HttpClient(timeout=8,retries=0,max_bytes=12_000_000)
    if send:
        deliver(store)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures={pool.submit(scan,c,client):(c,utcnow()) for c in due}
        for future in as_completed(futures):
            company,started=futures[future]
            try:
                summary,rows=future.result()
                for job,assessment in rows:
                    store.observe(job,assessment)
                    if send:
                        deliver(store)
            except Exception as error:
                summary={'status':'error','complete':False,'messages':[f'{type(error).__name__}: {error}']}
            store.checked(company['id'],started,summary)
            print(json.dumps({'company':company['name'],**summary}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=Path('config/employers.json'))
    parser.add_argument('--state',default='state/hunter.sqlite3')
    parser.add_argument('--rank',type=int,action='append')
    parser.add_argument('--workers',type=int,default=12)
    parser.add_argument('--limit',type=int,default=None)
    parser.add_argument('--force',action='store_true')
    parser.add_argument('--send',action='store_true')
    args=parser.parse_args()
    companies=json.loads(args.config.read_text(encoding='utf-8-sig'))
    if args.rank:
        companies=[c for c in companies if c['rank'] in args.rank]
    run(companies,Store(args.state),force=args.force,workers=args.workers,send=args.send,limit=args.limit)


if __name__=='__main__':
    main()
