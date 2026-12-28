"""One evidence-based screen for official listings and hiring announcements."""
import os
import re
from itertools import combinations
from .htmlutil import norm
from .models import parse_date, utcnow
from .residence import foreign_posting_location, incompatible_residence

ORIGINS = {'LU','IS','CH','DK','NO','IE','BE','AT','NL','DE','GB','FI','SE','FR','ES','IT','PT'}
ROLE = re.compile(r'\b(?:data(?:base)?(?: [\w-]+){0,3} (?:engineer|architect)|analytics engineer|(?:lakehouse|etl|elt|pyspark|celonis|aws glue|big data|data integration|data pipeline) (?:developer|engineer|architect)|(?:cloud|solutions?|aws) architect|(?:engenheir[oa]|arquitet[oa]|programador[ae]?) (?:de |de integracao de )?dados)\b')
GENERIC = re.compile(r'\b(?:software|platform|infrastructure|integration|cloud|backend) engineer\b')
POST_DATA_SCOPE = re.compile(
    r'\b(?:analytics engineer|data engineer(?:ing)?|data (?:platforms?|pipelines?|'
    r'warehous(?:e|ing)|infrastructure|integration)|lakehouse|etl|elt|engenharia de dados|'
    r'plataforma de dados|pipelines? de dados)\b')
DELIVERY = re.compile(r'\b(?:build\w*|implement\w*|design\w*|develop\w*|maintain\w*|operat\w*|constru\w*|architect\w*|orchestrat\w*|transform\w*|desenvolv\w*)\b[^.\n]{0,160}\b(?:data (?:pipelines?|platforms?|infrastructure|integration|models?|warehouse)|etl|elt|lakehouse|data lakes?|pipelines? de dados)\b')
SKILLS = ('AWS Glue', 'Apache Iceberg', 'PySpark', 'AWS', 'Terraform', 'Athena', 'S3', 'Celonis', 'ETL', 'Python', 'SQL')
PT = r'\b(?:portugal|porto|lisbon|lisboa|braga|coimbra|aveiro)\b'
AMOUNT = r'\d{2,3}(?:[.,\s]\d{3}|\s?k)'
EUROS = r'(?:€|eur\b)'
MONEY = re.compile(rf'{EUROS}\s*({AMOUNT})|({AMOUNT})\s*{EUROS}', re.I)
SALARY_RANGE = re.compile(
    rf'(?:{EUROS}\s*)?({AMOUNT})\s*(?:{EUROS}\s*)?'
    rf'(?:[-–—]|\bto\b|\ba\b)\s*(?:{EUROS}\s*)?({AMOUNT})(?:\s*{EUROS})?', re.I)
SALARY = re.compile(r'\b(?:salary|salario|pay|base compensation|remuneracao)\b')
MIN_PORTUGAL_SALARY = 50_000
EXCLUDED_TITLE = re.compile(r'\b(?:manager|director|chief|head of|internship|intern|estagio|temporary|freelance|fixed.term|contractor|presales|pre.sales|talent pool|spontaneous application|speculative application|expression of interest)\b')
ONSITE_ONLY = re.compile(
    r'\b(?:on.?site only|(?:in[ -])?office(?:\s*/\s*site)? only|fully (?:on.?site|in[ -]office))\b')
ONSITE_MODES = {'onsite', 'on-site', 'on site', 'in-office', 'in office', 'office', 'site only'}


UNFAMILIAR_TOOLS = re.compile(
    r'\b(?:(?P<databricks>(?:azure )?databricks)|(?P<snowflake>snowflake)|'
    r'(?P<kafka>kafka)|(?P<dbt>dbt)|'
    r'(?P<gcp>gcp|google cloud(?: platform)?|bigquery|dataflow|dataproc|'
    r'cloud composer|cloud pub/sub|cloud spanner)|'
    r'(?P<azure>azure|data factory|adf|synapse(?: analytics)?|'
    r'azure data lake storage|adls|microsoft fabric|event hubs?)|'
    r'(?P<kubernetes>kubernetes|k8s)|(?P<ansible>ansible)|'
    r'(?P<docker>docker)|(?P<prometheus>prometheus)|'
    r'(?P<powercenter>powercenter|informatica[ -]+power[ -]?center))\b')
OPTIONAL_TOOL = (
    r'optional(?:ly)?|preferred|preferably|nice to have|a plus|desirable|'
    r'bonus|opcional(?:mente)?|preferencial(?:mente)?|valorizad[oa]|desejavel')
TOOL_HEADINGS = {
    'optional': rf'(?:{OPTIONAL_TOOL}|preferred qualifications|requisitos preferenciais|diferenciais)',
    'required': r'(?:requirements|required(?: skills| qualifications)?|must.haves?|essential(?: skills)?|requisitos(?: obrigatorios)?|qualificacoes obrigatorias)',
    'duties': r'(?:responsibilities|key responsibilities|what you.ll do|responsabilidades|principais responsabilidades)',
    'other': r'(?:about us|about the role|our (?:tech )?stack|technology stack|benefits|o que oferecemos|sobre nos|application questions)',
}
EXPLICIT_TOOL_REQUIREMENT = re.compile(
    r'\b(?:must(?: have| know| bring)|mandatory|required|obrigatori[oa]s?|'
    r'exige(?:-se)?|requisito obrigatorio|(?:strong|solid|proven|hands-on) (?:experience|skills|knowledge)|'
    r'expert(?:ise)?|proficien\w*|fluency|experiencia (?:solida|comprovada))\b|'
    r'^(?:experience|experiencia|(?:working )?knowledge|conhecimento) (?:of|with|in|using|de|com|em)\b')
TOOL_DUTY = re.compile(
    r"^(?:(?:you will|you'll|responsible for|vais|ira) )?"
    r'(?:build|design|develop|implement|maintain|operate|administer|own|'
    r'architect|manage|work with|construir|desenhar|desenvolver|implementar|manter|operar|gerir)\b|'
    r'\b(?:primary focus|core responsibility|day.to.day responsibilities|foco principal)\b')
TOOL_ALTERNATIVE = re.compile(r'\b(?:or|ou|and/or|e/ou)\b|(?<=\w)/(?!sub\b)(?=\w)|\s/\s')
TOOL_CHOICE = re.compile(
    r'\b(?:(?P<two>more than one of|two of|2 of|dois dos|duas das)|'
    r'one of|any of|either of|um[ao]? d[eo]s?|qualquer um[ao]? d[eo]s?)\b')


def tool_options(clause):
    """Return possible sets instead of counting alternatives as simultaneous requirements."""
    def families(text):
        return frozenset(match.lastgroup for match in UNFAMILIAR_TOOLS.finditer(text))

    choice = TOOL_CHOICE.search(clause)
    if choice:
        alternatives = re.split(r',|\band\b|\be\b', clause[choice.end():])
        alternatives = [item for segment in alternatives for item in TOOL_ALTERNATIVE.split(segment)]
        choices = [families(item) for item in alternatives if item.strip()]
        count = 2 if choice['two'] else 1
        prefix = families(clause[:choice.start()])
        return {prefix | frozenset().union(*items) for items in combinations(choices, count)} or {prefix}

    options = {frozenset()}
    groups = re.split(r'(?<!/)\b(?:and|e)\b(?!/)', clause) if TOOL_ALTERNATIVE.search(clause) else [clause]
    for group in groups:
        alternatives = TOOL_ALTERNATIVE.split(group)
        if len(alternatives) > 1:
            alternatives = [item for segment in alternatives for item in segment.split(',')]
        choices = {families(item) for item in alternatives if item.strip()}
        if choices:
            options = {previous | choice for previous in options for choice in choices}
    return options


def requires_multiple_unfamiliar_tools(title, description, required_questions):
    """Check whether every plausible reading requires at least two tool families."""
    possibilities = tool_options(norm(title))
    section = 'other'
    evidence = description + '\nApplication questions:\n' + required_questions
    for line in re.split(r'[\n;!?]+|\.(?:\s+|$)', evidence):
        line = norm(line).strip(' *•–-')
        for label, heading in TOOL_HEADINGS.items():
            match = re.match(rf'^{heading}\s*(?::|$)', line)
            if match:
                section = label
                line = line[match.end():].strip()
                break
        if not UNFAMILIAR_TOOLS.search(line):
            continue
        if section == 'optional':
            continue
        # A clearly marked optional tail does not make the preceding requirements optional.
        line = re.split(
            rf'\s*(?:,|\band\b|\be\b)\s*(?:(?:{OPTIONAL_TOOL})\b|'
            rf'[^,]{{1,45}}?\b(?:is|e)\s+(?:{OPTIONAL_TOOL})\b\s*$)', line, maxsplit=1)[0]
        if re.search(rf'\b(?:{OPTIONAL_TOOL}|not required|nao (?:e )?obrigatorio|'
                     r'no experience required|no experience (?:with|in)|'
                     r'willing(?:ness)? to learn|training provided)\b', line):
            continue
        required = section == 'required' or EXPLICIT_TOOL_REQUIREMENT.search(line)
        core_duty = TOOL_DUTY.search(line) or (
            section == 'duties' and re.search(r'\b(?:building|designing|operating|maintaining)\b', line))
        if not (required or core_duty):
            continue
        possibilities = {previous | option for previous in possibilities for option in tool_options(line)}
        if min(map(len, possibilities)) > 1:
            return True
    return min(map(len, possibilities)) > 1


def local_salary(job):
    """Only use explicit annual salary evidence attributable to the PT location."""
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
        if re.search(r'total (?:pay|compensation|salary)|depending on (?:country|location)|\bote\b|on.target earnings|salary (?:expectations?|history)',text):
            continue
        if not SALARY.search(text) or not re.search(r'annual|per year|/\s*year|anual|por ano',text):
            continue
        if not re.search(PT,text) and not location_is_pt:
            continue
        line = re.split(r'\s*(?:\+|\bplus\b|\bmais\b)\s*(?=(?:annual |anual )?(?:bonus|equity|stock|premio)\b)',
                        line, maxsplit=1, flags=re.I)[0]
        amounts = [prefix or suffix for prefix, suffix in MONEY.findall(line)]
        if re.search(r'global|worldwide|\b(?:us|uk|germany|spain)\b',text) and (not re.search(PT,text) or len(amounts)>2):
            continue
        if amounts:
            tail=next((match for match in SALARY_RANGE.finditer(line)
                       if re.search(EUROS,match[0],re.I)),None)
            values=[int(re.sub(r'[^0-9]','',a))*(1000 if 'k' in a.lower() else 1) for a in (tail.groups() if tail else amounts)]
            if re.search(r'\b(?:up to|maximum|ate)\b',text) and not tail:
                return 0,max(values)
            if len(values)==1 and (re.search(r'\b(?:from|starting at|at least|minimum|a partir de|minimo|desde)\b',text)
                                   or re.search(r'\d\s*\+|k\s*\+|€\s*\+',line,re.I)):
                continue
            return min(values),max(values)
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
        matches+=re.findall(
            rf'^(?:[-–•]\s*)?(?:you (?:have|bring) )?({amount})\s*\+?\s*'
            r'(?:years? (?:of )?working (?:in|as|on|with)|anos? (?:a trabalhar|trabalhando) (?:em|com|como))\b',
            without_ranges)
        values.extend(int(value) if value.isdecimal() else EXPERIENCE_NUMBERS[value] for value in matches)
    return max(values) if values else None


EXCLUDED_LANGUAGE = (
    r'(?:german|french|dutch|alemao|frances|neerlandes|holandes|'
    r'(?:deutsch|franzosisch|niederlandisch)(?:kenntnisse|sprachkenntnisse)?|'
    r'allemand|francais|neerlandais|duits|frans|nederlands)')
ALLOWED_LANGUAGE = (
    r'(?:english|portuguese|englisch(?:kenntnisse)?|portugiesisch|ingles|'
    r'portugues|anglais|engels|portugees)')
CEFR_LEVEL = r'(?:[abc][12])'
LANGUAGE_MANDATORY = (
    r'(?:mandatory|required|essential|obrigatori[oa]s?|exigid[oa]s?|'
    r'erforderlich|vorausgesetzt|zwingend|obligatoire|exigee?|vereist)')
LANGUAGE_PROFICIENCY = (
    r'(?:fluent|proficient|native|fluency|proficiency|fluente|fluencia|'
    r'(?:sehr )?gut\w*|flie(?:ss|ß)end\w*|verhandlungssicher\w*|'
    r'muttersprachlich\w*)')
LANGUAGE_SEPARATOR = r'[\s‐‑–—-]+'
SPEAKER_SUFFIX = rf'(?:{LANGUAGE_SEPARATOR}speak(?:ers?|ing))?'
LANGUAGE_REQUIREMENT = re.compile(
    rf'\bfrench{LANGUAGE_SEPARATOR}speakers?\b|'
    rf'\bfrench{LANGUAGE_SEPARATOR}speaking\b(?:\s+(?:candidates?|applicants?|'
    rf'(?:(?:senior|staff|principal) )?(?:data|analytics|etl|platform) (?:engineers?|architects?|developers?))\b'
    rf'|(?=\s*(?:$|[)\]|,/–—-])))|'
    r'\(\s*francophones?\s*\)|'
    rf'\b{LANGUAGE_PROFICIENCY}\s+(?:(?:in|em|en)\s+)?{EXCLUDED_LANGUAGE}\b|'
    rf'\b{EXCLUDED_LANGUAGE}(?:\s+(?:language|skills|proficiency|fluency|kenntnisse))?'
    rf'\s+(?:(?:is|are|e|ist|sind|est)\s+)?{LANGUAGE_MANDATORY}\b|'
    rf'\b(?:must (?:speak|know|have)|requires?|{LANGUAGE_MANDATORY})\s+'
    rf'(?:(?:in|em|en|to speak)\s+)?{EXCLUDED_LANGUAGE}\b|'
    rf'\b{EXCLUDED_LANGUAGE}(?:\s+(?:language|skills|proficiency|kenntnisse))?'
    rf'\s*[:(,/-]?\s*(?:(?:at least|minimum|mindestens|minimo|pelo menos|'
    rf'(?:auf )?niveau|(?:at )?level|nivel)\s*(?:de|of)?\s*)?{CEFR_LEVEL}\b|'
    rf'\b{CEFR_LEVEL}(?:\s*[-–])?\s*(?:(?:level|niveau)\s+)?'
    rf'(?:(?:in|em|en)\s+)?{EXCLUDED_LANGUAGE}\b|'
    rf'\b{EXCLUDED_LANGUAGE}\s+(?:auf\s+)?(?:muttersprachlich\w*|verhandlungssicher\w*)\b')
OPTIONAL_LANGUAGE = re.compile(
    r'\b(?:preferred|preferably|optional|a plus|nice to have|desirable|'
    r'opcional|preferencial(?:mente)?|desejavel|valorizad[oa]|'
    r'wunschenswert|von vorteil|kein muss|nice.to.have|souhaite|facultatif|'
    r'not (?:required|mandatory)|nicht erforderlich|nao (?:e )?obrigatorio)\b|'
    rf'\b(?:no|keine?|sem)\s+{EXCLUDED_LANGUAGE}\b')


def has_excluded_language_requirement(description):
    description = re.sub(r'\b(?:min|mind)\.(?=\s*[abc][12]\b)', 'minimum ', description, flags=re.I)
    for clause in re.split(r'[\n;!?]+|\.(?:\s+|$)', description):
        # A separate English/Portuguese qualification should not change
        # whether the preceding German/French/Dutch requirement is optional.
        lines = re.split(rf'(?:,|\b(?:and|und|e)\b)\s+'
                         rf'(?=(?:good |gute |fluent )?{ALLOWED_LANGUAGE}\b)', norm(clause))
        for line in lines:
            if not LANGUAGE_REQUIREMENT.search(line) or OPTIONAL_LANGUAGE.search(line):
                continue
            alternative = r'(?:or|oder|ou|of)'
            if re.search(rf'\b(?:{EXCLUDED_LANGUAGE}{SPEAKER_SUFFIX}\s+{alternative}\s+{ALLOWED_LANGUAGE}|'
                         rf'{ALLOWED_LANGUAGE}{SPEAKER_SUFFIX}\s+{alternative}\s+{EXCLUDED_LANGUAGE})\b', line):
                continue
            return True
    return False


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

    def evaluate(self,job,*,allow_keyword_scope=False):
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
        if has_excluded_language_requirement('\n'.join((job.title, job.description, required_questions))):
            return self._reject('language-exclusion')
        if job.metadata.get('require_full_details') and not job.detail_ok:
            return self._reject('requirements-incomplete')
        needs_scope=not ROLE.search(title) or bool(re.search(r'analytics engineer|solutions? architect|cloud architect|aws architect',title))
        substantive=bool(DELIVERY.search(text))
        if needs_scope and not substantive and not (allow_keyword_scope and POST_DATA_SCOPE.search(title+' '+text)):
            return self._reject('role-scope')
        if re.search(r'\b(?:main focus|primary responsibility)\b.{0,50}(?:dashboards|reporting)',text):
            return self._reject('role-scope')
        employment=norm(str(job.metadata.get('employment_type') or ''))
        employment_excluded=re.search(r'\b(?:contractor|freelance|temporary|fixed.term|part.?time|internship)\b|^intern$',employment)
        if re.search(r'(?:not remote|no remote work|cannot work remotely|requires? relocation|must relocate|fixed.term(?: contract| role| employment)|temporary project|independent contractor|contrato de prestacao de servicos|contrato a termo certo|freelance only|b2b only)',text) or employment_excluded:
            return self._reject('employment-exclusion')
        workplace = norm(job.workplace)
        if (workplace in ONSITE_MODES or ONSITE_ONLY.search(' '.join((workplace, text, loc)))
                or re.search(r'\b(?:part.time only|part.time position|part.time employment|tempo parcial)\b', text+' '+loc)):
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
        if requires_multiple_unfamiliar_tools(job.title,job.description,required_questions):
            return self._reject('multiple-unfamiliar-tools')
        office_clause=bool(re.search(r'(?:office|on.site).{0,30}(?:every week|weekly|[1-5] days? (?:a|per) week)|(?:[1-5] days? (?:a|per) week).{0,30}(?:office|on.site)',text))
        office_negated=bool(re.search(r'no (?:mandatory |required )?office (?:attendance|visits?|days?)',text))
        oncall_clause=bool(re.search(r'(?:mandatory|required) on.call rotation|participat\w* in (?:an? )?on.call rotation',text))
        oncall_negated=bool(re.search(r'no (?:routine |mandatory |required )?on.call(?: rotation)?|on.call (?:is )?not required',text))
        if (office_clause and not office_negated) or (oncall_clause and not oncall_negated):
            return self._reject('attendance-or-oncall-exclusion')
        if re.search(r'\b(?:[5-9]|[1-9]\d) weeks (?:of )?(?:business )?travel per year|\b(?:[1-9]\d?|100)% travel required',text):
            return self._reject('travel-exclusion')
        salary=local_salary(job)
        if salary and salary[1]<MIN_PORTUGAL_SALARY:
            return self._reject('salary-below-base')
        remote=bool(workplace=='remote' or re.search(r'\b(?:fully remote|remote)\b',loc) or re.search(r'fully remote|remote (?:from|within|in) portugal',text))
        permanent=bool(re.search(r'permanent\s*[-–]?\s*(?:employment|contract|role|position|full.time)|indefinite (?:employment|contract)|contrato sem termo|contrato indeterminado',text) or 'permanent' in employment or 'indefinite' in employment)
        full_time=bool(re.search(r'full.?time|tempo inteiro',text+' '+employment))
        checks={
            'role scope':bool(ROLE.search(title) and not needs_scope or substantive),
            'full requirements':bool(job.detail_ok and job.metadata.get('application_requirements_checked') is not False),
            'Portugal eligibility':portugal,
            'remote arrangement':remote,
            'indefinite employment':permanent,
            'experience ceiling':minimum is not None and minimum<=4,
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
        if salary and salary[0]>=MIN_PORTUGAL_SALARY:
            confirmed.append('Portugal base salary')
        unknown=[label for label,value in checks.items() if not value]
        skills=[s for s in SKILLS if re.search(r'\b'+re.escape(s)+r'\b',job.description,re.I)]
        return {'unknown':unknown,'confirmed':confirmed,'status':'potential' if unknown else 'confirmed','skills':skills,'salary':salary,'minimum_years':minimum}
