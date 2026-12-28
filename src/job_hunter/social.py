"""Import verified announcements from authorized or manually reviewed sources."""
import re
from urllib.parse import urlsplit
from .data_roles import DataRoles
from .htmlutil import norm
from .models import Job, parse_date

HIRING = re.compile(r"\b(?:hiring|join our team|open roles?|open positions?|job openings?|looking to hire|we are looking for|we're looking for|recruiting for|apply now|estamos a contratar|estamos a recrutar|procuramos|vaga|vagas|referral|refer candidates)\b")
SEEKING = re.compile(r"\b(?:open to work|looking for (?:a |my next )?(?:job|opportunity)|seeking (?:a )?(?:job|opportunity))\b")


CLOSED = re.compile(
    r"\b(?:(?:role|position|vacancy|opening|applications?) (?:is|are|has been|have been) "
    r"(?:now )?(?:closed|filled|no longer open)|applications? (?:has|have) (?:now )?closed|"
    r"candidaturas? encerradas?|"
    r"vaga (?:encerrada|preenchida))\b")


def linkedin(url,path):
    p=urlsplit(url or '')
    return p.scheme=='https' and bool(re.fullmatch(r'(?:www\.|[a-z]{2}\.)?linkedin\.com',p.hostname or '')) and bool(re.match(path,p.path))


def profile_key(url):
    p=urlsplit(url or '')
    return 'https://www.linkedin.com'+p.path.rstrip('/') if linkedin(url,r'^/in/[^/]+') else ''


def ingest(store,company,post):
    if not isinstance(post,dict):
        return None
    if not isinstance(post.get('role'),str) or not post['role'].strip():
        return None
    content = post.get('text','')
    if not isinstance(content,str):
        return None
    if post.get('application_links') is not None:
        if not isinstance(post['application_links'],list):
            return None
        for link in post['application_links']:
            if not isinstance(link,str) or urlsplit(link).scheme!='https' or not urlsplit(link).hostname:
                return None
    if post.get('publication_verified') is not True:
        post=dict(post)
        post['published_at']=None
        post['publication_evidence']=None
    published_at=post.get('published_at')
    publication_evidence=post.get('publication_evidence')
    published=parse_date(published_at) if published_at is not None else None
    timezone_evidence=bool(published_at and re.search(r'(?:Z|[+-]\d{2}:?\d{2})$',str(published_at).strip()))
    if not timezone_evidence or not isinstance(publication_evidence,str) or not publication_evidence.strip():
        published=None
    if published is not None and post.get('publication_verified') is not True:
        published=None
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
        text=norm(re.sub(r'([a-z])([A-Z])',r'\1 \2',content.replace('’',"'")))
        if not HIRING.search(text) or SEEKING.search(text) or CLOSED.search(text) or post.get('closed') is True:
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
    published=published if post.get('publication_verified') is True else None
    job=Job(company['id'],company['name'],post['role'],url,description=content,location=post.get('location',''),
            workplace=post.get('workplace','unknown'),posted_at=published.isoformat() if published else None,date_kind='published' if published else 'unknown',
            date_evidence=publication_evidence if published else '',metadata={
                'origin':company.get('origin'),'application_links':post.get('application_links',[]),'requisition_id':post.get('requisition_id'),
                'employment_type':post.get('employment_type'),'known_recommendation':company.get('recommend_to_friend_pct')})
    assessment=roles.evaluate(job,allow_keyword_scope=kind=='social')
    return store.observe(job,assessment,kind=kind,author=author) if assessment else None
