"""Concurrent source scheduling and immediate vacancy delivery."""
import argparse
import json
import os
from collections import Counter
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path
from .data_boards import DataFetcher
from .data_roles import DataRoles, ORIGINS
from .http import HttpClient
from .models import parse_date, utcnow
from .notify import deliver, send_test
from .posting_dates import publication_candidate
from .store import Store
from .social import ingest


def scan(company, client, *, date_cursor=0):
    started=utcnow()
    roles=DataRoles()
    fetcher=DataFetcher(client,roles,max_details=company['source'].get('max_details',80))
    result=fetcher.fetch(company)
    fetcher.date_lookups=0
    rows=[]
    rejected={}
    potential=0
    confirmed=0
    parse_errors=0
    for job in result.jobs:
        try:
            job.metadata.update(origin=company.get('origin'),adapter=result.adapter)
            if company.get('recommend_to_friend_pct') is not None:
                job.metadata['known_recommendation']=company['recommend_to_friend_pct']
            assessment=roles.evaluate(job)
            if assessment:
                for reason in roles.evaluate_with_reasons(job).get('reasons',[]) :
                    rejected[reason]=rejected.get(reason,0)+1
                potential += assessment['status']=='potential'
                confirmed += assessment['status']=='confirmed'
                rows.append((job,assessment))
            else:
                for reason in getattr(roles,'last_reasons',[]):
                    rejected[reason]=rejected.get(reason,0)+1
        except Exception as error:
            parse_errors+=1
            rejected['parse-error']=rejected.get('parse-error',0)+1
            job.metadata['screen_error']=type(error).__name__
    undated=sorted((job for job,_ in rows if not job.metadata.get('date_page_checked')
                    and not publication_candidate(job,accept_employer_dates=True)),
                   key=lambda job:job.key)
    lookup_counts=Counter()
    if undated:
        start=date_cursor % len(undated)
        for job in undated[start:]+undated[:start]:
            try:
                outcome=fetcher.lookup_date(job)
            except Exception:
                parse_errors+=1
                rejected['parse-error']=rejected.get('parse-error',0)+1
                outcome=False
            if outcome is None:
                break
            lookup_counts['attempted'] += 1
            if not outcome:
                lookup_counts['failed'] += 1
            elif publication_candidate(job,accept_employer_dates=True):
                lookup_counts['resolved'] += 1
        lookup_counts['deferred']=len(undated)-lookup_counts['attempted']
    summary=result.summary()
    summary['elapsed_with_screen_seconds']=(utcnow()-started).total_seconds()
    summary['matched_conditions']=len(rows)
    checked_at=utcnow()
    dates=Counter()
    for job,_ in rows:
        candidate=publication_candidate(job,accept_employer_dates=True)
        publication=parse_date(candidate['value']) if candidate else None
        if publication is None:
            dates['unverified'] += 1
        elif publication > checked_at:
            dates['future'] += 1
        elif publication < checked_at-timedelta(hours=48):
            dates['outside_window'] += 1
        else:
            dates['within_window'] += 1
    summary['publication_evidence']=dict(dates)
    if lookup_counts:
        summary['publication_lookups']=dict(lookup_counts)
    summary['rejected_by_reason']=rejected
    summary['potential']=potential
    summary['confirmed']=confirmed
    summary['parse_errors']=parse_errors
    if parse_errors:
        summary['complete']=False
        summary.setdefault('messages',[]).append('Some vacancies could not be screened safely')
        if summary['status']=='ok':
            summary['status']='partial'
    return started,summary,rows


def source_targets(companies,store):
    for company in companies:
        yield company
        for extra in company.get('additional_sources',[]):
            yield {**company,'source':extra['source'],'cadence_minutes':extra['cadence_minutes'],
                   'source_key':company['id']+'#'+extra['id'],'source_channel':extra.get('channel','official')}


def select_due_sources(companies, store, now=None, *, force=False, limit=None,
                       environment='local', bootstrap_slots=10):
    """Choose due sources fairly without mutating source or application state."""
    now=now or utcnow()
    never_attempted=[]
    due=[]
    for company in source_targets(companies, store):
        if company.get('origin') and company['origin'] not in ORIGINS:
            continue
        source_id=company.get('source_key',company['id'])
        previous=store.last_status(source_id,environment)
        last=parse_date(previous['finished_at']) if previous else None
        cadence=company.get('cadence_minutes',60)
        hourly_cloud=environment=='cloud' and cadence==60
        # Leave one scheduler tick of headroom for hourly sources. Actual
        # scan completion times and delayed workflow starts otherwise push
        # nominal 60-minute checks beyond an hour.
        if hourly_cloud:
            cadence=50
        if previous:
            try:
                summary=json.loads(previous['summary'])
            except (TypeError,ValueError):
                summary={}
            old_status=summary.get('status')
            if hourly_cloud and old_status=='ok' and summary.get('complete'):
                # Measure cadence between starts so scan duration cannot delay the next tick.
                last=parse_date(previous['started_at']) or last
            if old_status in {'blocked','rate_limited','robots_denied','robots_unavailable'}:
                cadence=max(cadence,60)
        state=store.source_state(source_id,environment) if hasattr(store,'source_state') else None
        first_due=parse_due=getattr(state,'get',lambda _:_)( 'first_due_at') if state else None
        if hasattr(store,'source_state') and not force:
            store.ensure_source_state(source_id,environment,now)
        if force:
            eligible=True
        elif last is None:
            eligible=True
        else:
            eligible=now-last >= timedelta(minutes=cadence)
        if eligible:
            if last is None:
                never_attempted.append(company)
            else:
                overdue=(now-last).total_seconds()-cadence*60
                due.append((overdue,company['rank'],source_id,company))
    never_attempted.sort(key=lambda c:(c['rank'],c.get('source_key',c['id']),c['name']))
    due.sort(key=lambda item:(-item[0],item[1],item[2]))
    selected=never_attempted[:bootstrap_slots] if not force else never_attempted.copy()
    selected_ids={c.get('source_key',c['id']) for c in selected}
    for _,_,source_id,company in due:
        if len(selected) >= (limit or 10**9):
            break
        if source_id not in selected_ids:
            selected.append(company)
    # The bounded bootstrap reservation is only for a real bootstrap. Once the
    # bootstrap has consumed its slots, overdue sources fill any spare slots.
    for company in never_attempted:
        if limit is not None and len(selected)>=limit:
            break
        source_id=company.get('source_key',company['id'])
        if source_id not in selected_ids:
            selected.append(company)
            selected_ids.add(source_id)
    if limit is not None:
        selected=selected[:limit]
    return selected


def run(companies, store, *, force=False, workers=12, send=False, limit=None):
    now=utcnow()
    environment='cloud' if os.environ.get('GITHUB_ACTIONS')=='true' else 'local'
    run_id=os.environ.get('GITHUB_RUN_ID')
    if run_id:store.run_started(run_id,os.environ.get('GITHUB_EVENT_NAME','unknown'))
    due=select_due_sources(companies,store,now,force=force,limit=limit,environment=environment)
    client=HttpClient(
        timeout=8,retries=1,max_bytes=12_000_000,
        cooldown_callback=lambda host, deadline: store.save_host_cooldown(
            environment, host, deadline))
    client.restore_host_cooldowns(store.load_host_cooldowns(environment))
    try:
        if send:
            deliver(store)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures={}
            for company in due:
                source_id=company.get('source_key',company['id'])
                cursor=store.lookup_cursor(source_id,environment)['cursor']
                future=pool.submit(scan,company,client,date_cursor=cursor)
                futures[future]=company,utcnow()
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
    finally:
        store.save_host_cooldowns(environment,client.active_host_cooldowns())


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
                if not isinstance(post,dict):
                    store.record_import(digest,'invalid')
                    print(f'Announcement {path.name}: invalid JSON shape',flush=True)
                    continue
                company=employers.get(post.get('company_id'))
                identity=ingest(store,company,post) if company else None
                store.record_import(digest,'accepted' if identity else 'rejected')
                if identity and args.send:deliver(store)
            except (ValueError,TypeError,KeyError,AttributeError) as error:
                store.record_import(digest,'invalid')
                print(f'Announcement {path.name}: {type(error).__name__}',flush=True)
    if args.inbox_only:
        if args.send:deliver(store)
        return
    if args.ingest:
        post=json.loads(args.ingest.read_text(encoding='utf-8-sig'))
        if not isinstance(post,dict):
            parser.error('Announcement JSON must be an object')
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
