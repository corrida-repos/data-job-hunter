"""Import verified announcements from authorized or manually reviewed sources."""
import re
from urllib.parse import urlsplit
from .data_roles import DataRoles
from .htmlutil import norm
from .models import Job, parse_date, canonical_url

HIRING = re.compile(r"\b(?:hiring|join our team|open role|open position|job opening|looking to hire|we are looking for|we're looking for|recruiting for|estamos a contratar|procuramos|vaga|vagas|referral|refer candidates)\b")
SEEKING = re.compile(r"\b(?:open to work|looking for (?:a |my next )?(?:job|opportunity)|seeking (?:a )?(?:job|opportunity))\b")


def linkedin(url,path):
    p=urlsplit(url or '')
    return p.scheme=='https' and bool(re.fullmatch(r'(?:www\.|[a-z]{2}\.)?linkedin\.com',p.hostname or '')) and bool(re.match(path,p.path))


def profile_key(url):
    p=urlsplit(url or '')
    return 'https://www.linkedin.com'+p.path.rstrip('/') if linkedin(url,r'^/in/[^/]+') else ''


def ingest(store,company,post):
    roles=DataRoles()
    kind=post.get('kind','social')
    author=post.get('author')
    url=post.get('url','')
    if urlsplit(url).scheme!='https' or not post.get('role'):
        return None
    if kind=='social':
        people=company.get('people',[])
        person=next((x for x in people if profile_key(x.get('profile')) and profile_key(x.get('profile'))==profile_key(post.get('profile')) and x.get('affiliation')=='verified'),None)
        if not person or not author or norm(person.get('name',author))!=norm(author) or not linkedin(url,r'^/(?:posts/|feed/update/urn:li:)'):
            return None
        text=norm(re.sub(r'([a-z])([A-Z])',r'\1 \2',post.get('text','')))
        if not HIRING.search(text) or SEEKING.search(text):
            return None
    elif kind=='official_linkedin_job':
        # A reviewed employer-operated job tab listing has a distinct source kind.
        if not linkedin(url,r'^/jobs/view/') or not company.get('linkedin_jobs',{}).get('url') or not post.get('target_company_verified'):
            return None
    elif kind=='third_party':
        allowed=company.get('trusted_recruiter_sources',[])
        source=next((x for x in allowed if x.get('host')==urlsplit(url).hostname and x.get('primary_sources_insufficient')),None)
        if not source or not post.get('target_company_verified') or not post.get('target_company_evidence'):
            return None
    else:
        return None
    if not roles.family(post['role']):
        return None
    published=post.get('published_at') if post.get('publication_verified') and parse_date(post.get('published_at')) else None
    job=Job(company['id'],company['name'],post['role'],url,description=post.get('text',''),location=post.get('location',''),
            workplace=post.get('workplace','unknown'),posted_at=published,date_kind='published' if published else 'unknown',
            date_evidence=post.get('publication_evidence','Verified publication timestamp') if published else '',metadata={
                'origin':company.get('origin'),'application_links':post.get('application_links',[]),'requisition_id':post.get('requisition_id'),
                'employment_type':post.get('employment_type'),'known_recommendation':company.get('recommend_to_friend_pct')})
    assessment=roles.evaluate(job)
    return store.observe(job,assessment,kind=kind,author=author) if assessment else None
