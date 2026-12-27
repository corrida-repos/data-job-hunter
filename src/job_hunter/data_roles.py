"""One evidence-based screen for official listings and hiring announcements."""
import os
import re
from .htmlutil import norm
from .models import parse_date, utcnow
from .residence import foreign_posting_location, incompatible_residence

ORIGINS = {'LU','IS','CH','DK','NO','IE','BE','AT','NL','DE','GB','FI','SE','FR','ES','IT','PT'}
ROLE = re.compile(r'\b(?:data(?:base)?(?: [\w-]+){0,3} (?:engineer|architect)|analytics engineer|(?:lakehouse|etl|elt|pyspark|celonis|aws glue|big data|data integration|data pipeline) (?:developer|engineer|architect)|(?:cloud|solutions?|aws) architect|(?:engenheir[oa]|arquitet[oa]|programador[ae]?) (?:de |de integracao de )?dados)\b')
GENERIC = re.compile(r'\b(?:software|platform|infrastructure|integration|cloud|backend) engineer\b')
DELIVERY = re.compile(r'\b(?:build\w*|implement\w*|design\w*|develop\w*|maintain\w*|operat\w*|constru\w*|architect\w*|orchestrat\w*|transform\w*|desenvolv\w*)\b[^.\n]{0,160}\b(?:data (?:pipelines?|platforms?|infrastructure|integration|models?|warehouse)|etl|elt|lakehouse|data lakes?|pipelines? de dados)\b')
SKILLS = ('AWS Glue', 'Apache Iceberg', 'PySpark', 'AWS', 'Terraform', 'Athena', 'S3', 'Celonis', 'ETL', 'Python', 'SQL')
PT = r'\b(?:portugal|porto|lisbon|lisboa|braga|coimbra|aveiro)\b'
MONEY = r'(?:€\s*|EUR\s*)(\d{2,3}(?:[., ]\d{3}|\s?[kK]))'
BASE = re.compile(r'\b(?:annual base salary|base salary|salario base anual|base pay|base compensation|salario base)\b', re.I)
EXCLUDED_TITLE = re.compile(r'\b(?:manager|director|chief|head of|internship|intern|estagio|staff|principal|temporary|freelance|fixed.term|contractor|presales|pre.sales|talent pool|spontaneous application|speculative application|expression of interest)\b')


def local_salary(job):
    """Only use explicit annual base evidence attributable to the PT location."""
    country_codes={norm(value) for value in job.countries if value}
    loc=norm(job.location)
    location_is_pt=bool(re.fullmatch(r'(?:remote[, -]*)?(?:portugal|pt|prt|porto|lisboa|lisbon)(?:[ ,(-]*remote[)]?)?',loc))
    if country_codes:
        location_is_pt=country_codes <= {'pt','prt','portugal'}
    salary=job.salary if isinstance(job.salary,dict) else {}
    value=salary.get('value')
    if location_is_pt and salary.get('currency')=='EUR' and isinstance(value,dict) and value.get('unitText')=='YEAR':
        low=value.get('minValue',value.get('value'))
        high=value.get('maxValue',value.get('value'))
        if isinstance(low,(float,int)) and isinstance(high,(float,int)) and 0<low<=high:
            return low,high
    tiers=(job.metadata.get('compensation') or {}).get('compensationTiers') or []
    for tier in tiers:
        title=norm(tier.get('title') or '')
        if not (re.search(PT,title) or location_is_pt and len(tiers)==1):
            continue
        for component in tier.get('components',[]):
            low,high=component.get('minValue'),component.get('maxValue')
            if component.get('compensationType')=='Salary' and component.get('interval')=='1 YEAR' and component.get('currencyCode')=='EUR' and isinstance(low,(int,float)) and isinstance(high,(int,float)) and 0<low<=high:
                return low,high
    for line in job.description.splitlines():
        text=norm(line)
        if re.search(r'total (?:pay|compensation)|depending on (?:country|location)|\bote\b|on.target earnings',text):
            continue
        if not BASE.search(text) or not re.search(r'annual|per year|/year|anual|por ano',text):
            continue
        if not re.search(PT,text) and not location_is_pt:
            continue
        if re.search(r'global|worldwide|\b(?:us|uk|germany|spain)\b',text) and (not re.search(PT,text) or len(re.findall(MONEY,line,re.I))>2):
            continue
        amounts=re.findall(MONEY,line,re.I)
        if amounts:
            tail=re.search(MONEY+r'\s*(?:-|–|to)\s*(?:€|EUR)?\s*(\d{2,3}(?:[., ]\d{3}|\s?k))',line,re.I)
            values=[int(re.sub(r'[^0-9]','',a))*(1000 if 'k' in a.lower() else 1) for a in (tail.groups() if tail else amounts)]
            return (0,max(values)) if re.search(r'up to|maximum|ate',text) else (min(values),max(values))
    return None


EXPERIENCE_NUMBERS = {
    word: count
    for words in (
        'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty',
        'um dois tres quatro cinco seis sete oito nove dez onze doze treze catorze quinze dezasseis dezassete dezoito dezanove vinte',
    )
    for count, word in enumerate(words.split(), 1)
}
EXPERIENCE_NUMBERS.update(uma=1, duas=2, quatorze=14, dezesseis=16, dezessete=17, dezenove=19)
EXPERIENCE_AMOUNT = r'(?:\d{1,2}|' + '|'.join(EXPERIENCE_NUMBERS) + ')'


def experience_requirement(description):
    """Extract clearly expressed minimums, avoiding explicit optional experience."""
    values=[]
    optional_section=False
    amount=EXPERIENCE_AMOUNT
    for original in re.split(r'[\n;.!?]+',description):
        line=norm(original)
        if re.search(r'^(?:nice to have|preferred qualifications|desirable|optional|a plus|requisitos preferenciais)\s*(?::|$)',line):
            optional_section=True
        elif re.search(r'^(?:required|requirements|minimum(?: qualifications)?|must have|essential|mandatory|requisitos|minimo)\s*(?::|$)',line):
            optional_section=False
        if optional_section or re.search(
                r'\b(?:prefer(?:red)?|preferably|preference|desired?|desirable|nice to have|a plus|ideally|optional|preferencial(?:mente)?|valorizad[oa]|desej[a]?vel|opcional|de preferencia)\b',line):
            continue
        line=re.sub(
            rf'\b(?:up to|at most|maximum(?: of)?|no more than|ate|no maximo|maximo(?: de)?|quando muito)\s*{amount}\s*(?:years?|anos?)\b',
            '',line)
        range_end=rf'\s*(?:[-–—]|to|a)\s*{amount}\s*(?:years?|anos?)\b'
        matches=re.findall(rf'\b({amount}){range_end}',line)
        without_ranges=re.sub(rf'\b{amount}{range_end}','',line)
        matches+=re.findall(rf'\b({amount})\s*\+?\s*(?:years?|anos?)\s*(?:of |de )?(?:hands.on |professional |relevant |commercial |data engineering )?(?:experience|experiencia)\b',without_ranges)
        matches+=re.findall(rf'\b(?:minimum(?: of)?|at least|requires?|minimo(?: de)?|pelo menos)\s*({amount})\s*\+?\s*(?:years?|anos?)\b',without_ranges)
        values.extend(int(value) if value.isdecimal() else EXPERIENCE_NUMBERS[value] for value in matches)
    return max(values) if values else None


class DataRoles:
    def _reject(self, code):
        self.last_reasons=[code]
        return None

    def evaluate_with_reasons(self, job):
        assessment=self.evaluate(job)
        return {'assessment':assessment,'reasons':getattr(self,'last_reasons',[])}

    def family(self,title):
        title=norm(title)
        return not EXCLUDED_TITLE.search(title) and bool(ROLE.search(title) or GENERIC.search(title))

    def evaluate(self,job):
        self.last_reasons=[]
        title,text,loc=map(norm,(job.title,job.description,job.location))
        questions=job.metadata.get('application_questions',[])
        required_questions='\n'.join(q.get('label','')+' '+(q.get('description') or '') for q in questions if q.get('required'))
        text += ' '+norm(required_questions)
        origin=job.metadata.get('origin')
        if origin and origin not in ORIGINS:
            return self._reject('out-of-origin')
        if not self.family(title):
            return self._reject('role-not-family')
        if job.metadata.get('known_recommendation') is not None and job.metadata['known_recommendation']<=40:
            return self._reject('recommendation-low')
        needs_scope=not ROLE.search(title) or bool(re.search(r'analytics engineer|solutions? architect|cloud architect|aws architect',title))
        substantive=bool(DELIVERY.search(text))
        if needs_scope and not substantive and (job.detail_ok or GENERIC.search(title)):
            return self._reject('role-scope')
        if re.search(r'\b(?:main focus|primary responsibility)\b.{0,50}(?:dashboards|reporting)',text):
            return self._reject('role-scope')
        employment=norm(str(job.metadata.get('employment_type') or ''))
        employment_excluded=re.search(r'\b(?:contractor|freelance|temporary|fixed.term|part.?time|internship)\b|^intern$',employment)
        if re.search(r'(?:not remote|no remote work|cannot work remotely|requires? relocation|must relocate|fixed.term(?: contract| role| employment)|temporary project|independent contractor|contrato de prestacao de servicos|contrato a termo certo|freelance only|b2b only)',text) or employment_excluded:
            return self._reject('employment-exclusion')
        if re.search(r'\b(?:on.?site only|fully on.?site|part.time only|part.time position|part.time employment|tempo parcial)\b',text+' '+loc) or norm(job.workplace) in ('onsite','on-site'):
            return self._reject('workplace-exclusion')
        expiry=parse_date(job.valid_through)
        if expiry and expiry<=utcnow():
            return self._reject('expired')
        countries={norm(c) for c in job.countries if c}
        eligible_codes={'pt','prt','portugal'}
        portugal=bool(countries&eligible_codes or loc in eligible_codes or re.search(PT,loc) or re.search(r'remote (?:from|within|in) portugal|based in portugal|resid\w* in portugal',text))
        broad={'eu','eea','europe','european union','european economic area','worldwide','global','emea'}
        if countries and not countries & (eligible_codes|broad) or not portugal and foreign_posting_location(loc):
            return self._reject('portugal-location-exclusion')
        allowed=['Portugal',*filter(None,os.environ.get('HUNTER_ALLOWED_RESIDENCE','').split(','))]
        if incompatible_residence(job.description+'\n'+required_questions,allowed) or re.search(r'excluding portugal|except portugal|cannot hire in portugal|not eligible.*portugal',text):
            return self._reject('residence-exclusion')
        for q in questions:
            if q.get('required') and re.search(r'\b(?:do you (?:live|reside)|are you (?:based|located|resident|living)) (?:in|near|local to) (?:lisbon|lisboa)\b',norm(q.get('label',''))) and not any(norm(place) in {'lisbon','lisboa'} for place in allowed):
                return self._reject('residence-exclusion')
        minimum=experience_requirement(job.description+'\n'+required_questions)
        if minimum is not None and minimum>4:
            return self._reject('experience-over-maximum')
        if re.search(r'(?:(?:fluent|proficient|native|fluency|proficiency) (?:in )?(?:german|french|dutch)|(?:german|french|dutch) (?:language )?(?:is )?(?:mandatory|required)|(?:alemao|frances|neerlandes) (?:obrigatorio|obrigatoria))',text):
            return self._reject('language-exclusion')
        office_clause=bool(re.search(r'(?:office|on.site).{0,30}(?:every week|weekly|[1-5] days? (?:a|per) week)|(?:[1-5] days? (?:a|per) week).{0,30}(?:office|on.site)',text))
        office_negated=bool(re.search(r'no (?:mandatory |required )?office (?:attendance|visits?|days?)',text))
        oncall_clause=bool(re.search(r'(?:mandatory|required) on.call rotation|participat\w* in (?:an? )?on.call rotation',text))
        oncall_negated=bool(re.search(r'no (?:routine |mandatory |required )?on.call(?: rotation)?|on.call (?:is )?not required',text))
        if (office_clause and not office_negated) or (oncall_clause and not oncall_negated):
            return self._reject('attendance-or-oncall-exclusion')
        if re.search(r'\b(?:[5-9]|[1-9]\d) weeks (?:of )?(?:business )?travel per year|\b(?:[1-9]\d?|100)% travel required',text):
            return self._reject('travel-exclusion')
        salary=local_salary(job)
        if salary and salary[1]<55000:
            return self._reject('salary-below-base')
        remote=bool(norm(job.workplace)=='remote' or re.search(r'\b(?:fully remote|remote)\b',loc) or re.search(r'fully remote|remote (?:from|within|in) portugal',text))
        permanent=bool(re.search(r'permanent\s*[-–]?\s*(?:employment|contract|role|position|full.time)|indefinite (?:employment|contract)|contrato sem termo|contrato indeterminado',text) or 'permanent' in employment or 'indefinite' in employment)
        full_time=bool(re.search(r'full.?time|tempo inteiro',text+' '+employment))
        checks={
            'role scope':bool(ROLE.search(title) and not needs_scope or substantive),
            'full requirements':bool(job.detail_ok and job.metadata.get('application_requirements_checked') is not False),
            'Portugal eligibility':portugal,
            'remote arrangement':remote,
            'indefinite employment':permanent,
            'experience ceiling':minimum is not None and minimum<=4,
            'Portugal base salary':bool(salary and salary[0]>=55000),
            'full-time':full_time,
            'health insurance':bool(re.search(r'health insurance|medical insurance|private healthcare|seguro de saude|seguro medico',text)),
            'office attendance':bool(re.search(r'no (?:mandatory |required )?office (?:visits|attendance|days)|no office attendance required|office.*optional',text)),
            'business travel':bool(re.search(r'no (?:business )?travel (?:is )?required|up to (?:four|[1-4]) weeks (?:of )?travel per year',text)),
            'team time zone':bool(re.search(r'(?:team|working hours).{0,35}(?:\b(?:cet|cest|wet|west)\b|utc[+-][012]\b)',text)),
            'routine on-call':bool(re.search(r'no (?:routine |mandatory )?on.call|on.call (?:is )?not required',text)),
            'routine overtime/out-of-hours':bool(re.search(r'no (?:routine |mandatory )?(?:overtime|out.of.hours)',text)),
            'flexible hours':bool(re.search(r'flexible (?:working )?hours|flexitime|horario flexivel',text)),
            'autonomy':bool(re.search(r'\bautonomy|autonomia|self.directed|self.managed\b',text)),
            'uninterrupted leave':bool(re.search(r'uninterrupted (?:leave|holidays)|disconnect (?:during|on) (?:leave|holiday)',text)),
            'employer origin':origin in ORIGINS,
        }
        if re.search(r'\b(?:[1-5] days? (?:per|a) month|monthly office|mandatory office visits)\b',text):
            checks['office attendance']=False
        confirmed=[label for label,value in checks.items() if value]
        unknown=[label for label,value in checks.items() if not value]
        skills=[s for s in SKILLS if re.search(r'\b'+re.escape(s)+r'\b',job.description,re.I)]
        return {'unknown':unknown,'confirmed':confirmed,'status':'potential' if unknown else 'confirmed','skills':skills,'salary':salary,'minimum_years':minimum}
