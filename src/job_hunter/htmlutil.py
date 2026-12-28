import html as html_std
import json
import re
import unicodedata
from urllib.parse import urljoin
from lxml import html, etree
from .models import Job, parse_date

ONSITE_ONLY = re.compile(
    r'\b(?:on.?site only|(?:in[ -])?office(?:\s*/\s*site)? only|fully (?:on.?site|in[ -]office))\b')
ONSITE_MODES = {'onsite', 'on-site', 'on site', 'in-office', 'in office', 'office', 'site only', 'presencial'}
WORK_MODE_LABELS = {
    'work mode', 'workplace type', 'work arrangement', 'work model',
    'modalidade de trabalho', 'regime de trabalho',
}

def norm(s):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c)).lower().split())

def workplace_mode(value):
    value = norm(value)
    if value in ONSITE_MODES or ONSITE_ONLY.fullmatch(value):
        return 'onsite'
    if value in {'remote', 'fully remote', 'remote only', '100% remote', 'remoto', '100% remoto'}:
        return 'remote'
    if value in {'hybrid', 'hibrido', 'hybrid (remote/office)'}:
        return 'hybrid'
    return None

def apply_visible_workplace(job, doc):
    """Read an unambiguous work-mode field in the section belonging to this role."""
    title = norm(job.title)
    headings = [node for node in doc.xpath('//h1|//h2|//h3|//h4|//*[@itemprop="title"]')
                if norm(node.text_content()) == title]
    if not title or len(headings) != 1 or workplace_mode(job.workplace) == 'onsite':
        return
    sections = headings[0].xpath('ancestor::*[self::article or self::section or self::main or @role="main"][1]')
    if not sections:
        return
    modes = set()
    fields = sections[0].xpath('.//dt|.//th|.//td|.//p|.//span|.//strong|.//b|.//div[not(.//div)]')
    for field in fields:
        label, _, value = field.text_content().partition(':')
        if norm(label) not in WORK_MODE_LABELS:
            continue
        if field.xpath('ancestor-or-self::*[self::aside or self::nav or self::footer or self::a or '
                       '@hidden or @aria-hidden="true"] | .//*[@hidden or @aria-hidden="true"]'):
            continue
        value = value.strip() or (field.tail or '').strip(' :\t\r\n')
        if not value:
            siblings = field.xpath('following-sibling::*[1][not(@hidden or @aria-hidden="true")]')
            value = siblings[0].text_content() if siblings else ''
        mode = workplace_mode(value)
        if mode:
            modes.add(mode)
    if len(modes) == 1:
        job.workplace = modes.pop()

def document(body):
    try:
        return html.fromstring(body or "<html></html>")
    except (etree.ParserError, ValueError):
        return html.fromstring("<html></html>")

def plain(body):
    d = document(body)
    for e in d.xpath("//script|//style|//noscript|//nav|//footer"):
        e.drop_tree()
    for e in d.xpath("//p|//li|//h1|//h2|//h3|//div|//br|//section|//summary|//details"):
        e.tail = "\n" + (e.tail or "")
    return "\n".join(" ".join(line.split()) for line in d.text_content().splitlines() if line.strip())

def jsonld_nodes(body):
    d = document(body)
    found = []
    def walk(x):
        if isinstance(x, list):
            for y in x: walk(y)
        elif isinstance(x, dict):
            kinds = x.get("@type", [])
            if kinds == "JobPosting" or isinstance(kinds, list) and "JobPosting" in kinds:
                found.append(x)
            for k, y in x.items():
                if k != "description" and isinstance(y, (dict, list)): walk(y)
    for script in d.xpath('//script[contains(@type,"ld+json")]/text()'):
        try: walk(json.loads(script.strip()))
        except (ValueError, TypeError):
            try: walk(json.loads(html_std.unescape(script.strip())))
            except (ValueError, TypeError): pass
    return found

def schema_location(j):
    locations, countries = [], []
    locs = j.get("jobLocation", [])
    for loc in locs if isinstance(locs, list) else [locs]:
        if not isinstance(loc, dict): continue
        address = loc.get("address", {})
        if isinstance(address, str):
            locations.append(address); continue
        if isinstance(address, dict):
            country = address.get("addressCountry", "")
            if isinstance(country, dict): country = country.get("name", "")
            if country: countries.append(str(country))
            locations.append(", ".join(str(address.get(k, "")) for k in ["addressLocality", "addressRegion"] if address.get(k)) + (", " + str(country) if country else ""))
    eligible = j.get("applicantLocationRequirements", [])
    for loc in eligible if isinstance(eligible, list) else [eligible]:
        if isinstance(loc, dict) and loc.get("name"):
            countries.append(loc["name"])
    return "; ".join(x.strip(", ") for x in locations if x.strip(", ")), list(dict.fromkeys(countries))

def from_schema(c, j, url):
    location, countries = schema_location(j)
    identifier = j.get("identifier", {})
    if isinstance(identifier, list): identifier = identifier[0] if identifier else {}
    sid = identifier.get("value", "") if isinstance(identifier, dict) else str(identifier)
    workplace = "remote" if "TELECOMMUTE" in str(j.get("jobLocationType", "")).upper() else "unknown"
    posted = j.get("datePosted")
    return Job(c["id"], c["name"], html_std.unescape(str(j.get("title", ""))), urljoin(url, j.get("url") or url), str(sid or ""), location, countries,
               workplace, plain(j.get("description", "")), str(posted) if posted else None,
               "original_posted" if parse_date(posted) else "unknown", "JobPosting.datePosted" if posted else "", valid_through=j.get("validThrough"), detail_ok=bool(j.get("description")),
               evidence=[url], salary=j.get("baseSalary") or {}, metadata={"employment_type":j.get("employmentType"),"requisition_id":str(sid) if sid else None})

def enrich_job(job, body, url, body_xpath=None):
    schemas = jsonld_nodes(body)
    if schemas:
        # On a detail page, prefer title/identifier match instead of first unrelated card.
        node = next((x for x in schemas if len(norm(x.get("title", "")).split()) >= 2 and (norm(x.get("title", "")) == norm(job.title) or norm(x.get("title", "")) in norm(job.title) or norm(job.title) in norm(x.get("title", "")))), None)
        if node:
            parsed = from_schema({"id":job.company_id,"name":job.company}, node, url)
            if parsed.title: job.title = parsed.title
            if parsed.description: job.description = parsed.description
            if parsed.location: job.location = parsed.location
            if parsed.countries: job.countries = parsed.countries
            if parsed.workplace != "unknown": job.workplace = parsed.workplace
            if parsed.valid_through: job.valid_through = parsed.valid_through
            if parsed.salary: job.salary = parsed.salary
            if parsed.metadata.get("employment_type"): job.metadata["employment_type"] = parsed.metadata["employment_type"]
            if parsed.metadata.get("requisition_id"): job.metadata.setdefault("requisition_id",parsed.metadata["requisition_id"])
            if not job.source_id and parsed.source_id: job.source_id = parsed.source_id
            job.detail_ok = bool(job.description)
    d = document(body)
    scopes=d.xpath('//*[@itemscope and contains(@itemtype,"JobPosting")]')
    micro_root=scopes[0] if len(scopes) == 1 else None
    def micro(prop):
        nodes = micro_root.xpath('.//*[@itemprop="'+prop+'"]') if micro_root is not None else []
        return (nodes[0].get('content') or nodes[0].get('datetime') or nodes[0].text_content()).strip() if nodes else ''
    # Namecheap renders its current posting as escaped JSON on a Vue component.
    components=d.xpath('//job-details-component')
    if components:
        try:
            x=json.loads(components[0].get(':job','{}'))
            if x.get('description'):
                job.description=plain(x['description']);job.detail_ok=len(job.description)>60
            if x.get('title'):job.title=x['title']
            if x.get('country'):job.location=str(x['country']);job.countries=[str(x['country'])]
            # created_at/updated_at are database timestamps, not original publication.
        except (ValueError,TypeError):pass
    desc_nodes=micro_root.xpath('.//*[@itemprop="description"]') if micro_root is not None else []
    if desc_nodes:
        job.description=plain(html.tostring(desc_nodes[0],encoding="unicode"));job.detail_ok=len(job.description)>60
        if micro('title'):job.title=micro('title')
        if micro('validThrough'):job.valid_through=micro('validThrough')
        loc=', '.join(filter(None,[micro('addressLocality'),micro('addressRegion'),micro('addressCountry')])) or micro('streetAddress')
        if loc:job.location=loc
        if micro('addressCountry'):job.countries=[micro('addressCountry')]
    if not job.description:
        nodes = d.xpath(body_xpath) if body_xpath else d.xpath("//main|//article|//*[contains(@class,'job-description')]|//*[contains(@class,'jobDescription')]|//*[contains(@class,'jobdescription')]")
        if nodes:
            job.description = plain(html.tostring(nodes[0], encoding="unicode"))
            job.detail_ok = len(job.description) > 100
    apply_visible_workplace(job, d)
    if url not in job.evidence: job.evidence.append(url)
    from .posting_dates import enrich_dates
    enrich_dates(job, body, url)
    return job
