"""Publish observed employer/source coverage and maintenance review queues."""
import argparse
import json
from collections import Counter
from datetime import timedelta
from pathlib import Path
from statistics import median
from .models import parse_date, utcnow
from .store import Store


STATUS_COVERED='covered'
STATUS_UNTRACKED='untracked, with a path to coverage'
STATUS_NONE='no viable coverage'


def round_minutes(seconds):
    return round(seconds/60,1)


def report(companies,store):
    now=utcnow()
    cutoff=(now-timedelta(days=7)).isoformat()
    checks={}
    for row in store.db.execute('SELECT * FROM source_checks WHERE finished_at>=? ORDER BY finished_at',(cutoff,)):
        checks.setdefault(row['source_id'],[]).append(row)
    coverage=[]
    for c in companies:
        sources=[]
        configured=[(c['id'],c['source']['adapter'],c.get('cadence_minutes',60))]
        configured += [(c['id']+'#'+s['id'],s['source']['adapter'],s['cadence_minutes']) for s in c.get('additional_sources',[])]
        for key,adapter,target in configured:
            history=checks.get(key,[])
            latest=history[-1] if history else store.last_status(key)
            cloud_attempts=[]
            cloud_successes=[]
            for row in history:
                summary=json.loads(row['summary'])
                if summary.get('environment')!='cloud':
                    continue
                finished=parse_date(row['finished_at'])
                cloud_attempts.append(finished)
                if summary.get('complete') and summary.get('status')=='ok':
                    cloud_successes.append(finished)
            gaps=[round_minutes((b-a).total_seconds()) for a,b in zip(cloud_attempts,cloud_attempts[1:])]
            success_gaps=[(b-a).total_seconds() for a,b in zip(cloud_successes,cloud_successes[1:])]
            current=json.loads(latest['summary']) if latest else {}
            sources.append({'source_id':key,'adapter':adapter,'target_minutes':target,'last_check':latest['finished_at'] if latest else None,
                            'status':current.get('status','not_checked'),'complete':bool(current.get('complete')),'checks_last_7_days':len(history),
                            'successful_checks_last_7_days':len(cloud_successes),'cloud_checks_last_7_days':len(cloud_attempts),'median_interval_minutes':median(gaps) if gaps else None,'max_interval_minutes':max(gaps) if gaps else None,
                            'last_cloud_success':cloud_successes[-1].isoformat() if cloud_successes else None,
                            'max_success_interval_minutes':round_minutes(max(success_gaps)) if success_gaps else None,
                            'success_intervals':len(success_gaps),
                            'success_intervals_within_hour':sum(gap<=3600 for gap in success_gaps),
                            'last_source_seconds':current.get('elapsed_seconds'),'last_inventory':current.get('discovered'),
                            'gaps':current.get('messages',[])[:3]})
        successful=any(s['successful_checks_last_7_days']>=2 for s in sources)
        # An intermittent outage does not erase demonstrated coverage. A single
        # successful pilot is explicitly preliminary until the next check.
        status=STATUS_COVERED if successful else STATUS_NONE if c.get('coverage')=='no viable coverage' and c.get('coverage_evidence') else STATUS_UNTRACKED
        coverage.append({'rank':c['rank'],'company':c['name'],'coverage':status,'sources':sources,
                         'linkedin_jobs':c.get('linkedin_jobs',{'status':'not mapped'}),
                         'people_count':len(c.get('people',[])),'verified_people':sum(p.get('affiliation')=='verified' for p in c.get('people',[])),
                         'follow_up':c.get('coverage_next_action'),'fit_review_due':c.get('fit_review_due')})
    counts=Counter(c['coverage'] for c in coverage)
    priority=[c['sources'][0] for c in coverage if c['rank']<=40]
    hour_ago=(now-timedelta(hours=1)).isoformat()
    priority_cadence={
        'sources':len(priority),
        'attempted_in_window':sum(s['cloud_checks_last_7_days']>0 for s in priority),
        'completed_in_window':sum(s['successful_checks_last_7_days']>0 for s in priority),
        'completed_in_last_hour':sum((s['last_cloud_success'] or '')>=hour_ago for s in priority),
        'success_intervals':sum(s['success_intervals'] for s in priority),
        'success_intervals_within_hour':sum(s['success_intervals_within_hour'] for s in priority),
    }
    # Publication-to-detection and detection-to-delivery use separate timestamps.
    detections=[]
    deliveries=[]
    outbox={'awaiting_delivery':0,'retry_scheduled':0,'terminal':0}
    discoveries={'queued':0,'delivered':0}
    for row in store.db.execute('SELECT * FROM vacancies WHERE detected_at IS NOT NULL'):
        if not row['delivered_at']:
            retry_at=parse_date(row['next_retry_at'])
            if row['terminal_reason']:
                outbox['terminal']+=1
            elif retry_at and retry_at>now:
                outbox['retry_scheduled']+=1
            else:
                outbox['awaiting_delivery']+=1
        detected=parse_date(row['detected_at'])
        data=json.loads(row['payload'])
        if data.get('selection')=='first_discovery':
            discoveries['queued']+=1
            if row['delivered_at']:
                discoveries['delivered']+=1
        publication=parse_date((data.get('publication') or {}).get('value'))
        if publication and publication<=detected and data.get("publication_precision","timestamp")=="timestamp":
            detections.append(round((detected-publication).total_seconds(),2))
        if row['delivered_at']:
            deliveries.append(round((parse_date(row['delivered_at'])-detected).total_seconds(),2))
    runs=list(store.db.execute(
        'SELECT event,started_at,finished_at FROM runner_runs WHERE started_at>=? ORDER BY started_at',
        (cutoff,)))
    completed=[row for row in runs if row['finished_at']]
    completed_by_event=Counter(row['event'] for row in completed)
    scheduled=[parse_date(row['started_at']) for row in completed if row['event']=='schedule']
    all_starts=[parse_date(row['started_at']) for row in completed]
    scheduler_gaps=[round_minutes((b-a).total_seconds()) for a,b in zip(scheduled,scheduled[1:])]
    completed_gaps=[round_minutes((b-a).total_seconds()) for a,b in zip(all_starts,all_starts[1:])]
    runner={
        'recent_runs':len(runs),
        'scheduled_runs':sum(row['event']=='schedule' for row in runs),
        'completed_by_event':dict(sorted(completed_by_event.items())),
        'median_scheduled_interval_minutes':median(scheduler_gaps) if scheduler_gaps else None,
        'max_scheduled_interval_minutes':max(scheduler_gaps) if scheduler_gaps else None,
        'median_completed_interval_minutes':median(completed_gaps) if completed_gaps else None,
        'max_completed_interval_minutes':max(completed_gaps) if completed_gaps else None,
    }
    return {'priority_cadence':priority_cadence,'runner':runner,'outbox':outbox,'discoveries':discoveries,'as_of':now.isoformat(),'pool_size':len(companies),'coverage_counts':{k:counts[k] for k in (STATUS_COVERED,STATUS_UNTRACKED,STATUS_NONE)},
            'unfilled_slots':max(0,200-len(companies)),'publication_to_detection_seconds':{'samples':len(detections),'median':median(detections) if detections else None},
            'detection_to_delivery_seconds':{'samples':len(deliveries),'median':median(deliveries) if deliveries else None},'employers':coverage}


def markdown(result):
    priority=result['priority_cadence']
    runner=result['runner']
    completed_by_event=', '.join(f'{name} {count}' for name,count in runner['completed_by_event'].items())
    lines=['# Data Job Hunter coverage','',f'Updated {result["as_of"]}. Recent measurements cover seven days.','',
           f'Active pool **{result["pool_size"]} / 200**. Unfilled slots: {result["unfilled_slots"]}.','',
           *[f'- {key}: {value}' for key,value in result['coverage_counts'].items()],'',
           'Covered means at least two successful recent checks of one configured source. LinkedIn personal timelines are a distinct unresolved automated channel.','',
           '## Cloud scheduler','',
           f'Scanner runs started in seven days: {runner["recent_runs"]}. '
           f'Completed scanner runs by trigger: {completed_by_event or "none"}.','',
           f'Median start gap between completed scans: {runner["median_completed_interval_minutes"] if runner["median_completed_interval_minutes"] is not None else "unmeasured"} minutes. '
           f'Median start gap for scheduled scans alone: {runner["median_scheduled_interval_minutes"] if runner["median_scheduled_interval_minutes"] is not None else "unmeasured"} minutes.','',
           'Source intervals use cloud completions from the last seven days. Complete source scans require an OK result and a complete inventory.','',
           f'Priority primary sources (ranks 1–40): {priority["attempted_in_window"]}/{priority["sources"]} attempted in seven days, '
           f'{priority["completed_in_window"]}/{priority["sources"]} completed in seven days, '
           f'{priority["completed_in_last_hour"]}/{priority["sources"]} completed in the last hour. '
           f'{priority["success_intervals_within_hour"]}/{priority["success_intervals"]} observed gaps between complete scans were at most 60 minutes.','',
           '## Delivery metrics','',
           f'First-discovery picks recorded: {result["discoveries"]["queued"]}; '
           f'acknowledged by ntfy: {result["discoveries"]["delivered"]}.','',
           f'Undelivered detections: {result["outbox"]["awaiting_delivery"]} awaiting delivery, '
           f'{result["outbox"]["retry_scheduled"]} scheduled for retry, '
           f'{result["outbox"]["terminal"]} terminal.','',
           *[f'- {key.replace("_"," ")}: {value["median"] if value["median"] is not None else "unmeasured"} seconds ({value["samples"]} samples)' for key,value in result.items() if key.endswith('_seconds')],'',
           '## Employer sources','','| Rank | Employer | Coverage | Source | Status | Target (min) | Attempt median/max (min) | Complete max gap (min) | Last complete cloud scan UTC | Last check UTC |','|---:|---|---|---|---|---:|---|---|---|---|']
    for row in result['employers']:
        for source in row['sources']:
            actual='/'.join(str(source[key]) if source[key] is not None else '—' for key in ('median_interval_minutes','max_interval_minutes'))
            maximum=source['max_success_interval_minutes']
            lines.append(f'| {row["rank"]} | {row["company"]} | {row["coverage"]} | {source["adapter"]} | {source["status"]} | {source["target_minutes"]} | {actual} | {maximum if maximum is not None else "—"} | {source["last_cloud_success"] or "—"} | {source["last_check"] or "—"} |')
    lines.extend(['','## Coverage backlog',''])
    for row in result['employers']:
        if row['coverage']!=STATUS_COVERED or any(s['status']!='ok' for s in row['sources']):
            messages='; '.join(message for source in row['sources'] for message in source['gaps'])
            lines.append(f'- **{row["rank"]}. {row["company"]}** — {row["follow_up"] or "Review configured source"}. {messages}')
    return '\n'.join(lines)+'\n'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=Path('config/employers.json'))
    p.add_argument('--state',default='state/hunter.sqlite3')
    p.add_argument('--output',type=Path,default=Path('state/coverage.md'))
    args=p.parse_args()
    companies=json.loads(args.config.read_text(encoding='utf-8-sig'))
    result=report(companies,Store(args.state))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(markdown(result),encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key!='employers'},ensure_ascii=False))


if __name__=='__main__':main()
