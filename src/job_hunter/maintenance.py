"""Apply dated watchlist review decisions after evidence is collected."""
import argparse
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from .data_roles import ORIGINS


PRIORITY={'high':0,'medium':1,'lower':2}
CHANNELS={'official','linkedin_jobs','people','third_party'}


def require_evidence(evidence):
    if not isinstance(evidence,dict) or not evidence.get('supports') or urlsplit(evidence.get('source','')).scheme!='https':
        raise ValueError('Review requires an HTTPS source, date and concrete evidence')
    date.fromisoformat(evidence['date'])
    if date.fromisoformat(evidence['date'])>date.today():
        raise ValueError('Evidence date cannot be in the future')


def qualified(row,excluded):
    return (not any(x.get('id')==row['id'] or x['name'].casefold()==row['name'].casefold() for x in excluded)
            and (not row.get('origin') or row['origin'] in ORIGINS) and row.get('recommend_to_friend_pct',100)>40
            and bool(row.get('fit_evidence')) and bool(row.get('source')))


def require_remote_fit(company, findings, status):
    origin=company.get('origin')
    if not origin:
        raise ValueError('Establish the employer home country before replacing a watchlist entry')
    criteria=['remote_anywhere']
    if origin!='PT':
        criteria.append('remote_abroad')
    for criterion in criteria:
        finding=findings.get(criterion,{})
        require_evidence(finding)
        if finding.get('status')!=status:
            raise ValueError(f'{criterion} needs documented evidence with status {status}')


def apply_review(active,shortlist,excluded,changes,event):
    company=next((x for x in active if x['id']==event['company_id']),None)
    if company is None:
        raise ValueError('Employer is outside the active pool')
    evidence=event['evidence'];require_evidence(evidence)
    action=event['action']
    logged={'date':evidence['date'],'action':action,'company':company['name'],'source':evidence['source'],'reason':evidence['supports']}
    if action=='review_person':
        profile=event['profile']
        if urlsplit(profile).hostname not in {'www.linkedin.com','linkedin.com'} or not urlsplit(profile).path.startswith('/in/'):
            raise ValueError('Use a canonical LinkedIn personal profile')
        affiliation=event['affiliation']
        if affiliation not in {'verified','uncertain','retired'}:
            raise ValueError('Unknown affiliation status')
        person=next((x for x in company.setdefault('people',[]) if x.get('profile')==profile),None)
        if person is None:
            person={'profile':profile};company['people'].append(person)
        logged['previous_affiliation']=person.get('affiliation')
        person.update(name=event['name'],role=event['role'],affiliation=affiliation,evidence_url=evidence['source'],evidence_date=evidence['date'],next_review=event['next_review'])
        logged.update(profile=profile,affiliation=affiliation)
    elif action=='change_source':
        source=event['source']
        if not source.get('adapter') or source.get('wwr_fallback'):
            raise ValueError('Source must be a mapped employer-operated adapter')
        logged['previous_source']=company['source']
        company['source']=source
        company['coverage']='untracked'
        company['coverage_next_action']='Validate recovered source and publication evidence.'
    elif action=='reassess_fit':
        company.setdefault('fit_evidence',[]).append(evidence)
        if 'recommend_to_friend_pct' in event:
            value=event['recommend_to_friend_pct']
            if not isinstance(value,(int,float)) or not 0<=value<=100:
                raise ValueError('Recommendation percent out of range')
            if event.get('review_count',0)<5 or event.get('conflicting_reviews'):
                company['recommendation_uncertain']=True
            else:
                company['recommend_to_friend_pct']=value
                company.pop('recommendation_uncertain',None)
        if 'new_rank' in event:
            rank=event['new_rank']
            if not isinstance(rank,int) or not 1<=rank<=len(active):
                raise ValueError('New rank outside active watchlist')
            logged['previous_rank']=company['rank'];logged['new_rank']=rank
            active.remove(company);active.insert(rank-1,company)
        company['fit_review_due']=event['next_review']
    elif action=='replace_untrackable':
        findings=event.get('channel_evidence',{})
        if set(findings)!=CHANNELS:
            raise ValueError('No viable coverage requires evidence for all four source channels')
        for finding in findings.values():
            require_evidence(finding)
            if finding.get('status')!='no viable coverage':
                raise ValueError('A temporary failure or unverified avenue is insufficient for replacement')
        eligible=sorted((x for x in shortlist if qualified(x,excluded)),key=lambda x:PRIORITY.get(x.get('fit_priority'),3))
        if not eligible:
            raise ValueError('No qualified replacement; report an unfilled slot for review')
        replacement=eligible[0]
        company.update(coverage='no viable coverage',coverage_evidence=findings,exclusion_reason=evidence['supports'],exclusion_date=evidence['date'],reconsider_date=event['next_review'])
        position=active.index(company);active[position]=replacement
        shortlist.remove(replacement);excluded.append(company)
        logged['replacement']=replacement['name'];logged['previous_rank']=position+1
    elif action=='replace_remote_fit':
        findings=event.get('remote_fit',{})
        require_remote_fit(company,findings,'unlikely')
        replacement=next((x for x in shortlist if x['id']==event['replacement_id']),None)
        if replacement is None or not qualified(replacement,excluded):
            raise ValueError('Replacement must be a qualified shortlist employer')
        if any(x['id']==replacement['id'] or x['name'].casefold()==replacement['name'].casefold() for x in active):
            raise ValueError('Replacement must be outside the active watchlist')
        require_remote_fit(replacement,replacement.get('remote_fit',{}),'plausible')
        position=active.index(company)
        company.update(remote_fit=findings,exclusion_reason=evidence['supports'],
                       exclusion_date=evidence['date'],reconsider_date=event['next_review'])
        active[position]=replacement
        shortlist.remove(replacement);excluded.append(company)
        logged.update(replacement=replacement['name'],previous_rank=position+1)
    else:
        raise ValueError('Unsupported maintenance action')
    for i,row in enumerate(active,1):row['rank']=i
    if len({x['id'] for x in active})!=len(active):
        raise ValueError('Duplicate active employer identity')
    changes.append(logged)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=Path('config'))
    p.add_argument('--event',type=Path,required=True)
    args=p.parse_args()
    names=('employers','shortlist','excluded','changes')
    rows=[json.loads((args.config/(n+'.json')).read_text(encoding='utf-8-sig')) for n in names]
    apply_review(*rows,json.loads(args.event.read_text(encoding='utf-8-sig')))
    for name,value in zip(names,rows):
        path=args.config/(name+'.json')
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temp.replace(path)


if __name__=='__main__':main()
