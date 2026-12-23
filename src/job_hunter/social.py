"""Import verified hiring announcements from an authorized feed or manual capture."""
import re
from urllib.parse import urlsplit
from .data_roles import DataRoles
from .htmlutil import norm
from .models import Job, parse_date

HIRING = re.compile(r"\b(?:hiring|join our team|open role|open position|job opening|looking to hire|we are looking for|we're looking for|recruiting for|estamos a contratar|procuramos|vaga|vagas|referral|refer candidates)\b")
SEEKING = re.compile(r"\b(?:open to work|looking for (?:a |my next )?(?:job|opportunity)|seeking (?:a )?(?:job|opportunity))\b")


def ingest(store, company, post):
    roles=DataRoles()
    author=post.get('author')
    people=company.get('people',[])
    person=next((x for x in people if x.get('profile')==post.get('profile') and x.get('affiliation')=='verified'),None)
    url=post.get('url','')
    if not person or not author or urlsplit(url).hostname not in {'www.linkedin.com','linkedin.com','pt.linkedin.com'}:
        return None
    if not re.match(r'^/(?:posts/|feed/update/urn:li:)',urlsplit(url).path):
        return None
    text=norm(re.sub(r'([a-z])([A-Z])',r'\1 \2',post.get('text','')))
    if not HIRING.search(text) or SEEKING.search(text) or not roles.family(post.get('role','')):
        return None
    published=post.get('published_at') if post.get('publication_verified') and parse_date(post.get('published_at')) else None
    job=Job(company['id'],company['name'],post['role'],url,description=post['text'],
            posted_at=published,date_kind='published' if published else 'unknown',
            date_evidence='Verified LinkedIn post timestamp' if published else '',metadata={
                'origin':company.get('origin'),'standard_origin_verified':bool(company.get('origin')),
                'application_links':post.get('application_links',[]),'requisition_id':post.get('requisition_id'),
                'known_recommendation':company.get('recommend_to_friend_pct')})
    assessment=roles.evaluate(job)
    return store.observe(job,assessment,kind='social',author=author) if assessment else None
