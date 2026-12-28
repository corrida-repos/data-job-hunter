import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sqlite3
from unittest.mock import patch
from job_hunter.maintenance import apply_review
from job_hunter.__main__ import run, scan, select_due_sources
from datetime import datetime, timezone
from job_hunter.data_boards import DataFetcher
from job_hunter.data_roles import DataRoles, experience_requirement
from job_hunter.http import FetchError
from job_hunter.models import FetchResult, Job, utcnow
from job_hunter.notify import notification, send_test
from job_hunter.posting_dates import add_evidence, enrich_dates, publication_candidate
from job_hunter.social import ingest
from job_hunter.store import Store
from job_hunter.snapshot import validate_sqlite


class Pilot(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/'state.sqlite3')
        self.company={'id':'pilot','name':'Pilot','origin':'PT','people':[{'profile':'https://www.linkedin.com/in/pilot','affiliation':'verified'}]}
        self.role=DataRoles()
        self.url='https://careers.example.com/jobs/123'

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def job(self, **kw):
        return Job('pilot','Pilot',kw.pop('title','Data Engineer'),self.url,description=kw.pop('description','Build data pipelines. Remote in Portugal.'),**kw)

    def test_social_first_and_official_duplicate(self):
        post={'profile':self.company['people'][0]['profile'],'author':'Pilot Recruiter','url':'https://www.linkedin.com/posts/pilot_activity-123','text':'We are hiring a Data Engineer. Remote in Portugal.','role':'Data Engineer','publication_verified':True,'published_at':utcnow().isoformat(),'publication_evidence':'Reviewed LinkedIn post timestamp','application_links':[self.url+'?utm_source=linkedin']}
        identity=ingest(self.store,self.company,post)
        self.assertIsNotNone(identity)
        self.assertEqual(len(self.store.pending()),1)
        self.store.delivered(identity,'pilot-message')
        job=self.job(posted_at=utcnow().isoformat(),date_kind='original_posted')
        self.assertEqual(identity,self.store.observe(job,self.role.evaluate(job)))
        self.assertEqual(len(self.store.pending()),0)
        self.assertEqual(self.store.db.execute('select count(*) from observations').fetchone()[0],2)

    def test_sparse_linkedin_hiring_post_can_alert_without_an_application_link(self):
        post = {'kind':'social','profile':self.company['people'][0]['profile'],
                'author':'Pilot Recruiter','url':'https://www.linkedin.com/posts/pilot_activity-241',
                'role':'Analytics Engineer','text':'We’re looking for an Analytics Engineer.'}
        identity = ingest(self.store,self.company,post)
        self.assertIsNotNone(identity)
        self.assertEqual(ingest(self.store,self.company,post),identity)
        row, = self.store.pending()
        payload = json.loads(row['payload'])
        self.assertEqual(payload['link'],post['url'])
        self.assertIsNone(payload['publication'])
        self.assertEqual(payload['assessment']['status'],'potential')
        self.assertIn('role scope',payload['assessment']['unknown'])
        self.assertIsNone(self.role.evaluate(self.job(title=post['role'],description=post['text'])))

    def test_linkedin_hiring_posts_keep_explicit_exclusions_and_require_data_keywords(self):
        post = {'kind':'social','profile':self.company['people'][0]['profile'],
                'author':'Pilot Recruiter','url':'https://www.linkedin.com/posts/pilot_activity-242',
                'role':'Analytics Engineer','text':'Hiring an Analytics Engineer.'}
        for exclusion in (
            'German C2 required.',
            'French-speaker required.',
            'Strong experience with Informatica PowerCenter and Kafka.',
            '5 years working in a data related role.',
            'Independent contractor.',
            'Main focus is dashboards.',
            'The position is now filled.',
        ):
            with self.subTest(exclusion=exclusion):
                self.assertIsNone(ingest(self.store,self.company,dict(post,text=post['text']+' '+exclusion)))
        generic = dict(post,role='Software Engineer',text='Hiring a Software Engineer.')
        self.assertIsNone(ingest(self.store,self.company,generic))
        generic['text'] += ' Data platform team.'
        self.assertIsNotNone(ingest(self.store,self.company,generic))

    def test_verified_stale_or_future_linkedin_posts_do_not_alert(self):
        now = datetime(2026,1,3,12,tzinfo=timezone.utc)
        with patch('job_hunter.store.utcnow',return_value=now):
            for n,date in enumerate((now-timedelta(hours=49),now+timedelta(hours=1))):
                post = {'kind':'social','profile':self.company['people'][0]['profile'],
                        'author':'Pilot Recruiter','url':f'https://www.linkedin.com/posts/pilot_activity-24{n}',
                        'role':'Analytics Engineer','text':'Hiring an Analytics Engineer.',
                        'published_at':date.isoformat(),'publication_verified':True,
                        'publication_evidence':'Reviewed source timestamp'}
                ingest(self.store,self.company,post)
            self.assertEqual(self.store.pending(),[])

    def test_malformed_reviewed_import_shapes_are_isolated(self):
        for post in ([],None,{}, {'role':'Data Engineer','url':'javascript:x'},
                     {'role':'Data Engineer','url':'https://example.com/post','publication_verified':'false',
                      'application_links':['https://example.com']}):
            self.assertIsNone(ingest(self.store,self.company,post))
        valid={'profile':self.company['people'][0]['profile'],'author':'Pilot Recruiter',
               'url':'https://www.linkedin.com/posts/pilot_activity-456',
               'text':'Estamos a recrutar para um Data Engineer em Portugal.',
               'role':'Data Engineer','publication_verified':True,
               'published_at':utcnow().isoformat(),'publication_evidence':'Reviewed timestamp',
               'application_links':[self.url+'?job_id=456']}
        self.assertIsNotNone(ingest(self.store,self.company,valid))

    def test_time_window(self):
        for date,kind in [(utcnow()-timedelta(hours=49),'published'),(utcnow()+timedelta(minutes=1),'published'),(utcnow(),'updated')]:
            job=self.job(posted_at=date.isoformat(),date_kind=kind)
            self.store.observe(job,self.role.evaluate(job))
        self.assertEqual(len(self.store.pending()),0)

    def test_discovery_queues_undated_and_boundary_dates_but_keeps_known_old_out(self):
        now=datetime(2026,1,3,12,tzinfo=timezone.utc)
        with patch('job_hunter.store.utcnow',return_value=now):
            baseline=self.job()
            prior=self.store.observe(baseline,None)
            self.assertEqual(self.store.observe(baseline,self.role.evaluate(baseline)),prior)
            cases=[
                ('?job_id=2', None, 'unknown', True),
                ('?job_id=3', '2026-01-01', 'original_posted', True),
                ('?job_id=4', '2026-01-01T11:59:59Z', 'original_posted', False),
                ('?job_id=5', '2025-12-31', 'original_posted', False),
            ]
            expected={prior}
            for query, date, kind, eligible in cases:
                job=self.job(posted_at=date,date_kind=kind)
                job.url+=query
                identity=self.store.observe(job,self.role.evaluate(job))
                if eligible:
                    expected.add(identity)
                self.assertEqual(self.store.observe(job,self.role.evaluate(job)),identity)
            self.assertEqual({row['id'] for row in self.store.pending()},expected)

    def test_rediscovery_can_queue_an_unalerted_job_without_using_first_seen_as_age(self):
        now=datetime(2026,1,3,12,tzinfo=timezone.utc)
        seen_at=now-timedelta(days=5)
        with patch('job_hunter.store.utcnow',return_value=seen_at):
            jobs = {}
            for requisition, status in enumerate(('undelivered','expired','delivered','closed'),start=1):
                job=self.job()
                job.url+=f'?job_id={requisition}'
                identity=self.store.observe(job,self.role.evaluate(job))
                jobs[status]=(job,identity)
            self.store.terminal(jobs['expired'][1],'expired')
            self.store.delivered(jobs['delivered'][1],'prior-server-ack')
            self.store.terminal(jobs['closed'][1],'closed_or_superseded')
        with patch('job_hunter.store.utcnow',return_value=now):
            for job, identity in jobs.values():
                self.assertEqual(self.store.observe(job,self.role.evaluate(job)),identity)
            pending={row['id']:row for row in self.store.pending()}
        self.assertEqual(set(pending),{jobs['undelivered'][1],jobs['expired'][1]})
        self.assertTrue(all(row['first_seen']==seen_at.isoformat() for row in pending.values()))

    def test_undated_pick_expires_at_its_official_closing_time(self):
        now=datetime(2026,1,3,12,tzinfo=timezone.utc)
        closing=now+timedelta(days=3)
        job=self.job(valid_through=closing.isoformat())
        with patch('job_hunter.store.utcnow',return_value=now), \
                patch('job_hunter.data_roles.utcnow',return_value=now):
            identity=self.store.observe(job,self.role.evaluate(job))
            self.assertEqual([row['id'] for row in self.store.pending()],[identity])
        with patch('job_hunter.store.utcnow',return_value=closing):
            self.assertEqual(self.store.pending(),[])
            self.assertEqual(self.store.db.execute(
                'SELECT terminal_reason FROM vacancies WHERE id=?',(identity,)).fetchone()[0],
                'closed_or_superseded')

    def test_run_reconciles_publication_before_sending_discoveries(self):
        company=dict(self.company,rank=1,source={'adapter':'pilot'})
        rows=[]
        for requisition, kind in enumerate(('original_posted','published'),start=1):
            undated=self.job()
            expired=self.job(posted_at=(utcnow()-timedelta(days=3)).isoformat(),date_kind=kind)
            for job in (undated,expired):
                job.url+=f'?job_id={requisition}'
                rows.append((job,self.role.evaluate(job)))
        with patch('job_hunter.__main__.scan',return_value=(utcnow(),{'status':'ok'},rows)), \
                patch('job_hunter.__main__.deliver',side_effect=lambda store: store.pending()) as outbox:
            run([company],self.store,force=True,send=True)
        outbox.assert_called_once_with(self.store)
        self.assertEqual(self.store.pending(),[])

    def test_scan_reports_publication_evidence_for_screened_vacancies(self):
        now=datetime(2026,1,1,tzinfo=timezone.utc)
        jobs=[
            self.job(posted_at=(now+elapsed).isoformat(),date_kind=kind)
            for elapsed,kind in [
                (-timedelta(hours=48),'original_posted'),
                (-timedelta(hours=49),'original_posted'),
                (timedelta(minutes=1),'original_posted'),
                (-timedelta(minutes=5),'updated'),
            ]
        ]
        company=dict(self.company,source={'adapter':'pilot'})
        result=FetchResult('pilot','Pilot','pilot',jobs=jobs)
        with patch('job_hunter.__main__.utcnow',return_value=now), \
                patch('job_hunter.data_boards.DataFetcher.fetch',return_value=result), \
                patch('job_hunter.data_boards.DataFetcher.lookup_date'):
            _,summary,rows=scan(company,None)
        self.assertEqual(len(rows),4)
        self.assertEqual(summary['publication_evidence'],{
            'within_window':1,'outside_window':1,'future':1,'unverified':1})

    def test_framer_remote_listing_label_reaches_notification(self):
        config = Path(__file__).resolve().parents[1] / 'config' / 'employers.json'
        company = next(row for row in json.loads(config.read_text()) if row['id'] == 'data-framer')
        listing = """
            <a href="./analytics-engineer">
                <div data-framer-name="Role"><p>Analytics Engineer</p></div>
                <div data-framer-name="Team"><p>Growth</p></div>
                <div data-framer-name="Location"><p>Remote</p></div>
            </a>
        """
        detail = """
            <main><h1>Analytics Engineer</h1>
              <p>Build and maintain data pipelines and data models used by several teams.</p>
              <p>Take ownership of data quality and partner with teams on their reporting needs.</p>
            </main>
        """
        fetcher = DataFetcher(None, self.role)
        with patch.object(fetcher, 'read', side_effect=[listing, detail]):
            result = fetcher.fetch(company)
        self.assertTrue(result.complete)
        job, = result.jobs
        assessment = self.role.evaluate(job)
        self.assertIsNotNone(assessment)
        self.assertIn('remote arrangement', assessment['confirmed'])
        self.assertIn('Portugal eligibility', assessment['unknown'])
        self.store.observe(job, assessment)
        row, = self.store.pending()
        self.assertIn('\nLocation: Remote\n', notification(row))

    def test_date_lookup_rotation_reaches_later_vacancies_after_reopen(self):
        company=dict(self.company,rank=1,source={'adapter':'pilot'})
        urls=[self.url+'?job_id='+str(index) for index in range(12)]
        def inventory(fetcher,company):
            result=FetchResult('pilot','Pilot','pilot',jobs=[
                Job('pilot','Pilot','Data Engineer',url,
                    description='Build data pipelines. Remote in Portugal.') for url in urls])
            fetcher.r=result
            fetcher.details=0
            fetcher.deadline=float('inf')
            return result
        read_urls=[]
        def read(fetcher,url):
            read_urls.append(url)
            return '<html>No publication date</html>'
        with patch('job_hunter.data_boards.DataFetcher.fetch',inventory), \
                patch('job_hunter.data_boards.DataFetcher.read',read), \
                patch('builtins.print'):
            run([company],self.store,force=True,workers=1)
            self.assertEqual(len(read_urls),8)
            self.assertEqual(self.store.lookup_cursor('pilot')['cursor'],8)
            reopened=Store(Path(self.temp.name)/'state.sqlite3')
            try:
                run([company],reopened,force=True,workers=1)
                self.assertEqual(reopened.lookup_cursor('pilot')['cursor'],16)
                self.assertEqual(reopened.lookup_cursor('pilot','cloud')['cursor'],0)
            finally:
                reopened.db.close()
        self.assertEqual(len(read_urls),16)
        self.assertEqual(set(read_urls),set(urls))

    def test_gone_detail_closes_a_pending_vacancy(self):
        company=dict(self.company,source={'adapter':'career_site'})
        job=self.job(posted_at=utcnow().isoformat(),date_kind='original_posted')
        assessment=self.role.evaluate(job)
        identity=self.store.observe(job,assessment)
        self.assertEqual(len(self.store.pending()),1)

        fetcher=DataFetcher(None,self.role)
        with patch.object(fetcher,'read',return_value='<html></html>'):
            fetcher.fetch(company)
        with patch.object(fetcher,'read',side_effect=FetchError('gone','not_found',status_code=410)):
            fetcher.detail(job)
        self.assertTrue(job.metadata['date_page_checked'])
        self.assertEqual(self.store.observe(job,assessment),identity)
        self.assertEqual(self.store.pending(),[])

    def test_publication_requires_job_specific_evidence(self):
        job=self.job(source_id='123')
        body='''<html><h1>Data Engineer</h1><script type="application/ld+json">
        {"@type":"JobPosting","title":"Data Engineer","url":"https://careers.example.com/jobs/999",
        "datePosted":"2026-12-26T10:00:00Z"}</script></html>'''
        enrich_dates(job,body,self.url)
        self.assertIsNone(publication_candidate(job,accept_employer_dates=True))
        add_evidence(job,'2026-12-26T10:00:00Z','updated','Modified date',self.url)
        self.assertIsNone(publication_candidate(job,accept_employer_dates=True))
        body=body.replace('/999','/123')
        enrich_dates(job,body,self.url)
        add_evidence(job,'2026-12-26T12:00:00Z','last_published','Refreshed listing',self.url)
        self.assertEqual(publication_candidate(job,accept_employer_dates=True)['value'],
                         '2026-12-26T10:00:00Z')

    def test_labeled_relative_publication_uses_exact_time_attribute(self):
        stamp='2026-12-26T10:00:00Z'
        for label,valid in [('Published:',True),('Last updated:',False),('',False)]:
            with self.subTest(label=label):
                job=self.job(metadata={'collect_visible_posting_labels':True})
                body=f'<h1>Data Engineer</h1><p>{label} <time datetime="{stamp}">yesterday</time></p>'
                enrich_dates(job,body,self.url)
                candidate=publication_candidate(job,accept_employer_dates=True)
                self.assertEqual(candidate['value'] if candidate else None, stamp if valid else None)

    def test_reused_url_with_distinct_requisitions(self):
        def observe(req):
            job=self.job(posted_at=utcnow().isoformat(),date_kind='original_posted',
                         metadata={'requisition_id':req})
            return self.store.observe(job,self.role.evaluate(job))
        first=observe('REQ-1')
        self.store.delivered(first,'mock-message')
        second=observe('REQ-2')
        self.assertNotEqual(first,second)
        self.assertEqual(observe('REQ-2'),second)
        self.assertEqual(observe('REQ-1'),first)
        self.assertEqual([r['id'] for r in self.store.pending()],[second])

    def test_high_salary_does_not_override_conditions(self):
        for condition in ['Mandatory weekly office attendance. Office every week.','Mandatory on-call rotation.','At least 5 years of experience.','German is mandatory.','Fixed-term contract.']:
            job=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. '+condition)
            self.assertIsNone(self.role.evaluate(job),condition)
        job=self.job(description='Portugal annual base salary €45k per year. Remote in Portugal.')
        self.assertIsNone(self.role.evaluate(job))

    def test_experience_ceiling_applies_to_spelled_out_minimums(self):
        for clause in ('At least five years of experience.',
                       'Pelo menos cinco anos de experiência.',
                       'Five to seven years of experience.'):
            with self.subTest(clause=clause):
                job=self.job(description='Build data pipelines. Remote in Portugal. '+clause)
                result=self.role.evaluate_with_reasons(job)
                self.assertIsNone(result['assessment'])
                self.assertEqual(result['reasons'],['experience-over-maximum'])
        self.assertEqual(experience_requirement('Three to six years of experience.'),3)
        self.assertIsNone(experience_requirement('Nice to have: five years of experience.'))
        self.assertEqual(experience_requirement(
            'Requisitos preferenciais: cinco anos. Requisitos: três anos de experiência.'),3)

    def test_optional_six_year_experience_clauses_are_not_minimums(self):
        for clause in (
            'Up to six years of experience.',
            'We prefer six years of experience.',
            'Six years of experience is preferred.',
            'Até seis anos de experiência.',
            'Preferencialmente seis anos de experiência.',
        ):
            with self.subTest(clause=clause):
                self.assertIsNone(experience_requirement(clause))
                job=self.job(description='Build data pipelines. Remote in Portugal. '+clause)
                self.assertIsNotNone(self.role.evaluate(job))

        self.assertEqual(experience_requirement(
            'Up to six years of experience. Minimum: three years of experience.'),3)
        self.assertEqual(experience_requirement(
            'Até seis anos de experiência. Requisitos: pelo menos três anos de experiência.'),3)

    def test_years_working_in_a_role_counts_as_required_experience(self):
        requirement = '5 years working in a data related role, particularly around Data Quality monitoring.'
        job = self.job(title='Data Quality Engineer',description=requirement,location='Porto')
        self.assertEqual(experience_requirement(requirement), 5)
        self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['experience-over-maximum'])
        self.assertIsNone(experience_requirement('Preferred qualifications:\n'+requirement))
        self.assertIsNone(experience_requirement('Our team has spent 5 years working in Porto.'))

    def test_optional_experience_section_resets_at_required_heading(self):
        for description in (
            'Preferred qualifications:\nSix years of experience.\nRequirements:\nThree years of experience.',
            'Requisitos preferenciais:\nSeis anos de experiência.\nRequisitos:\nTrês anos de experiência.',
        ):
            with self.subTest(description=description):
                self.assertEqual(experience_requirement(description),3)
        self.assertIsNone(experience_requirement(
            'Requirements: up to six years of experience.'))

    def test_pay_excludes_only_an_explicit_upper_limit_below_50000(self):
        for salary in ('Annual salary in Portugal: €49k.','Portugal annual base salary: €38k–€49k.',
                       'Annual salary in Portugal: up to €49k.',
                       'Salário anual em Portugal: 40.000 a 49.000 €.',
                       'Annual base salary in Portugal: €49k + bonus.'):
            with self.subTest(salary=salary):
                result=self.role.evaluate_with_reasons(self.job(description=salary))
                self.assertEqual(result['reasons'],['salary-below-base'])

        for salary in ('','Portugal annual base salary: €50k.',
                       'Portugal annual base salary: €45k–€50k.',
                       'Annual salary in Portugal starting from €45k.',
                       'Annual total compensation in Portugal: €45k.'):
            with self.subTest(salary=salary):
                result=self.role.evaluate(self.job(description=salary))
                self.assertIsNotNone(result)
                self.assertNotIn('Portugal base salary',result['unknown'])

    def test_unfamiliar_tool_filter_counts_distinct_required_families(self):
        for clause in (
            'Strong experience with Databricks and Kafka.',
            'Requirements:\nBigQuery and dbt.',
            'Requisitos obrigatórios:\nAzure Data Factory e Google Cloud Dataflow.',
            'Build data pipelines with Databricks and operate Kafka integrations.',
            'Experience with at least two of Snowflake, Kafka, or dbt.',
            'Kafka is required. Experience with Databricks or Snowflake.',
            'Kafka is required. Snowflake and dbt are required, and Kafka is optional.',
            'Requirements: Databricks and Snowflake, dbt is optional.',
            'Requirements: Docker and Apache Kafka.',
            'Strong experience with Kubernetes and Prometheus.',
            'Requisitos obrigatórios: Ansible e K8s.',
            'Requirements: Informatica Power Center and dbt.',
            'Strong experience with PowerCenter and Kafka.',
        ):
            with self.subTest(clause=clause):
                job=self.job(description='Remote in Portugal. '+clause)
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'],
                                 ['multiple-unfamiliar-tools'])

    def test_unfamiliar_tool_filter_allows_optional_and_alternative_tools(self):
        for clause in (
            'Databricks or Snowflake is required.',
            'Requirements: Kafka and familiarity with AWS or Azure.',
            'Requirements: Kafka and experience with AWS, Azure or GCP.',
            'Experience with one of Databricks, Snowflake, and Kafka is required.',
            'Kafka is required. Experience with Databricks, Kafka, or dbt.',
            'Databricks is required. Nice to have:\nKafka and dbt.',
            'Databricks is required. Our stack:\nKafka, Snowflake and dbt.',
            'Experience with Databricks and preferably Snowflake.',
            'Experience with Databricks, Snowflake and Kafka preferred.',
            'Requirements: GCP, BigQuery, Dataflow and Cloud Pub/Sub.',
            'Requirements: Azure, Azure Data Factory and Synapse.',
            'Requirements: Azure Databricks.',
            'Requirements: Kubernetes (K8s). Nice to have: Docker and Prometheus.',
            'Requirements: Ansible or Docker.',
            'Requirements: Informatica PowerCenter and PowerCenter workflows.',
            'Informatica PowerCenter is required. Kafka is preferred.',
            'Experience with Informatica Power-Center or Snowflake is required.',
            'Informatica is required. Kafka is required.',
            'Our other teams use Databricks, Snowflake and dbt.',
        ):
            with self.subTest(clause=clause):
                job=self.job(description='Remote in Portugal. '+clause)
                self.assertIsNotNone(self.role.evaluate(job))

    def test_staff_and_principal_titles_still_use_vacancy_requirements(self):
        for title in ('Staff Data Engineer','Principal Data Engineer'):
            with self.subTest(title=title):
                self.assertIsNotNone(self.role.evaluate(self.job(title=title)))
                job=self.job(title=title,description='At least 5 years of experience.')
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'],
                                 ['experience-over-maximum'])

    def test_adjacent_architect_role_requires_evidence_of_data_delivery(self):
        title='Hamburg Consultant Solution Architect Cloud Native & Automation'
        job=self.job(title=title,description='',detail_ok=False)
        self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'],['role-scope'])
        job=self.job(title='Cloud Solution Architect',
                     description='Design data pipelines. Work remotely from Portugal.')
        self.assertIsNotNone(self.role.evaluate(job))

    def test_explicit_c2_german_excludes_the_reported_bechtle_listing(self):
        job = self.job(title='Hamburg Consultant Solution Architect Cloud Native & Automation',
                       description='Sehr gute Deutschkenntnisse (mindestens C2), gute Englischkenntnisse')
        self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['language-exclusion'])

    def test_language_requirement_supports_levels_and_optional_wording(self):
        for requirement in (
            'German (minimum C2).',
            'C2 level in German required.',
            'Deutschkenntnisse auf Niveau C2.',
            'Deutschkenntnisse (mind. C2).',
            'Deutsch ist erforderlich.',
            'German C2 required, English preferred.',
            'Alemão (nível C2).',
            'French is mandatory.',
        ):
            with self.subTest(requirement=requirement):
                job = self.job(description=requirement)
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['language-exclusion'])
        for requirement in (
            'German C2 preferred.',
            'Deutschkenntnisse auf Niveau C2 sind von Vorteil.',
            'No German required.',
            'Fluent German or English.',
            'English C2 required.',
            'Build data pipelines for German customers.',
        ):
            with self.subTest(requirement=requirement):
                self.assertIsNotNone(self.role.evaluate(self.job(description=requirement)))
        job = self.job(metadata={'application_questions': [
            {'required': True, 'label': 'Do you speak German at level C2?'},
        ]})
        self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['language-exclusion'])

    def test_explicit_french_speaker_requirements(self):
        for title in (
            'Data Engineer (French-speaker)',
            'Data Engineer — French Speaking',
            'French-speaking Senior Data Engineer',
            'Data Engineer (francophone)',
        ):
            with self.subTest(title=title):
                job = self.job(title=title)
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['language-exclusion'])
        for description in (
            'We are looking for a French speaker.',
            'Requirements: French-speaking candidates only.',
        ):
            with self.subTest(description=description):
                job = self.job(description=description)
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['language-exclusion'])
        for description in (
            'French speaker preferred.',
            'French speaker or English speaker required.',
            'English speaker or French speaker required.',
            'Build data pipelines for French-speaking customers.',
        ):
            with self.subTest(description=description):
                self.assertIsNotNone(self.role.evaluate(self.job(description=description)))

    def test_office_only_wording_excludes_vacancy(self):
        for wording in ('Work mode: Office/Site only', 'Office / Site only', 'In-office only'):
            with self.subTest(wording=wording):
                job = self.job(description=wording, location='Alfragide, Lisbon, Portugal')
                self.assertEqual(self.role.evaluate_with_reasons(job)['reasons'], ['workplace-exclusion'])
        job = self.job(description='Build data pipelines. Office visits are optional.', workplace='Hybrid')
        self.assertIsNotNone(self.role.evaluate(job))

    def test_outside_origin(self):
        self.assertIsNone(self.role.evaluate(self.job(metadata={'origin':'US'})))

    def test_source_failure_isolated_and_recovery_logged(self):
        companies=[dict(self.company,id='a',name='A',rank=1,source={'adapter':'pilot'}),dict(self.company,id='b',name='B',rank=2,source={'adapter':'pilot'})]
        def first(company,client,**kwargs):
            if company['id']=='a': raise RuntimeError('synthetic source failure')
            return utcnow(),{'status':'ok','complete':True},[]
        with patch('job_hunter.__main__.scan',side_effect=first):
            run(companies,self.store,force=True,workers=2)
        self.assertEqual(json.loads(self.store.last_status('a')['summary'])['status'],'error')
        self.assertEqual(json.loads(self.store.last_status('b')['summary'])['status'],'ok')
        with patch('job_hunter.__main__.scan',return_value=(utcnow(),{'status':'ok','complete':True},[])):
            run(companies[:1],self.store,force=True,workers=1)
        recovered=self.store.db.execute('select previous,current from coverage_events where source_id=? order by rowid desc limit 1',('a',)).fetchone()
        self.assertEqual(tuple(recovered),('error','ok'))

    def test_maintenance_requires_all_channels_and_replaces(self):
        old=dict(self.company,rank=1,source={'adapter':'pilot'})
        new={'id':'new','name':'New','origin':'PT','source':{'adapter':'pilot'},'fit_evidence':[{'source':'https://example.com/fit','date':'2026-01-01','supports':'Data hiring'}],'fit_priority':'high'}
        active,shortlist,excluded,changes=[old],[new],[],[]
        evidence={'date':'2026-01-01','source':'https://example.com/review','supports':'Synthetic verified lack of viable source'}
        event={'company_id':'pilot','action':'replace_untrackable','evidence':evidence,'next_review':'2027-01-01','channel_evidence':{}}
        with self.assertRaises(ValueError): apply_review(active,shortlist,excluded,changes,event)
        event['channel_evidence']={kind:dict(evidence,status='no viable coverage') for kind in ('official','linkedin_jobs','people','third_party')}
        apply_review(active,shortlist,excluded,changes,event)
        self.assertEqual(active[0]['id'],'new')
        self.assertEqual(excluded[0]['coverage'],'no viable coverage')
        self.assertEqual(changes[0]['replacement'],'New')

    def test_maintenance_remote_fit_replaces_only_at_the_reviewed_rank(self):
        evidence = {'source': 'https://example.com/careers', 'date': '2026-01-01',
                    'supports': 'Synthetic careers policy'}
        positive = dict(evidence, status='plausible')
        negative = dict(evidence, status='unlikely')
        for origin, findings, should_replace in (
            ('DE', {'remote_anywhere': negative}, False),
            ('DE', {'remote_anywhere': positive, 'remote_abroad': negative}, False),
            ('DE', {'remote_anywhere': negative, 'remote_abroad': negative}, True),
            ('PT', {'remote_anywhere': negative}, True),
        ):
            with self.subTest(origin=origin, findings=findings):
                old = dict(self.company, rank=2, origin=origin)
                new = {'id': 'new', 'name': 'New', 'origin': 'DE',
                       'source': {'adapter': 'pilot'}, 'fit_evidence': [evidence],
                       'remote_fit': {'remote_anywhere': positive, 'remote_abroad': positive}}
                first = dict(old, id='first', name='First', rank=1)
                last = dict(old, id='last', name='Last', rank=3)
                active, shortlist, excluded, changes = [first, old, last], [new], [], []
                event = {'company_id': old['id'], 'action': 'replace_remote_fit',
                         'evidence': evidence, 'next_review': '2027-01-01',
                         'remote_fit': findings, 'replacement_id': new['id']}
                if should_replace:
                    apply_review(active, shortlist, excluded, changes, event)
                    self.assertEqual(active, [first, new, last])
                    self.assertEqual(new['rank'], 2)
                    self.assertEqual(excluded[0]['remote_fit'], findings)
                    self.assertEqual(changes[0]['previous_rank'], 2)
                    self.assertEqual(shortlist, [])
                else:
                    with self.assertRaises(ValueError):
                        apply_review(active, shortlist, excluded, changes, event)
                    self.assertEqual(active, [first, old, last])
                    self.assertEqual(shortlist, [new])
                    self.assertEqual(excluded, [])
                    self.assertEqual(changes, [])

    def test_recruiter_change(self):
        c=dict(self.company,rank=1)
        event={'company_id':'pilot','action':'review_person','evidence':{'source':'https://example.com/departure','date':'2026-01-01','supports':'Verified synthetic departure'},'profile':c['people'][0]['profile'],'name':'Pilot Recruiter','role':'Recruiter','affiliation':'retired','next_review':'2027-01-01'}
        changes=[];apply_review([c],[],[],changes,event)
        self.assertEqual(c['people'][0]['affiliation'],'retired')
        self.assertEqual(changes[0]['previous_affiliation'],'verified')

    def test_structured_salary_and_no_talent_pool(self):
        self.assertFalse(self.role.family('Talent Pool: Data Engineer'))
        job=self.job(location='Portugal',metadata={'compensation':{'compensationTiers':[{'title':None,'components':[{'compensationType':'Salary','interval':'1 YEAR','currencyCode':'EUR','minValue':35000,'maxValue':49000}]}]}})
        self.assertIsNone(self.role.evaluate(job))

    def test_test_notification_requires_topic(self):
        with patch.dict('os.environ',{},clear=True):
            with self.assertRaisesRegex(RuntimeError,'NTFY_TOPIC'):
                send_test()

    def test_test_notification_uses_sequence_and_topic(self):
        with patch('job_hunter.notify.publish',return_value='test-message') as publish:
            self.assertEqual(send_test(topic='private-topic'),'test-message')
        args=publish.call_args.args
        kwargs=publish.call_args.kwargs
        self.assertEqual(args[0],'private-topic')
        self.assertEqual(kwargs.get('sequence_id'),'data-job-hunter-test')

    def test_test_notification_with_logo_requires_a_stored_asset(self):
        with patch('job_hunter.notify.publish', return_value='test-message') as publish:
            self.assertEqual(send_test('fixture', logo_employer='data-canonical'), 'test-message')
            self.assertTrue(publish.call_args.kwargs['logo_url'].endswith('/data-canonical.png'))
            self.assertTrue(publish.call_args.kwargs['logo_attachment_url'].endswith('/previews/data-canonical.png'))
            self.assertEqual(publish.call_args.args[1], 'Company logo preview.')
            self.assertIsNone(publish.call_args.args[3])
            with self.assertRaisesRegex(RuntimeError, 'No stored logo'):
                send_test('fixture', logo_employer='missing-employer')
            publish.assert_called_once()

    def test_fair_bootstrap_reserves_new_sources(self):
        companies=[
            dict(self.company,id=f'c{i:03}',name=f'C{i}',rank=i,
                 origin='PT',cadence_minutes=60,source={'adapter':'pilot'})
            for i in range(1,203)
        ]
        now=datetime(2026,1,1,tzinfo=timezone.utc)
        all_seen=set()
        for _ in range(21):
            selected=select_due_sources(companies,self.store,now,limit=40,
                                        environment='local')
            all_seen.update(c['id'] for c in selected)
            for company in selected:
                source_id=company['id']
                self.store.checked(source_id,now,{'status':'ok','complete':True,'environment':'local'})
            now=now+timedelta(minutes=50)
        self.assertEqual(len(all_seen),202)
        self.assertLessEqual(len(all_seen),202)

    def test_unlimited_selection_includes_every_due_and_new_source(self):
        companies=[dict(self.company,id=f'c{i}',name=f'C{i}',rank=i,
                        cadence_minutes=60,source={'adapter':'pilot'}) for i in range(1,41)]
        for company in companies[:20]:
            self.store.checked(company['id'],utcnow(),{'status':'ok','environment':'cloud'})
        now=utcnow()+timedelta(minutes=55)
        selected=select_due_sources(companies,self.store,now,environment='cloud')
        self.assertEqual(len(selected),40)

    def test_cloud_hourly_cadence_uses_successful_scan_start(self):
        started=datetime(2026,1,1,tzinfo=timezone.utc)
        finished=started+timedelta(seconds=75)
        companies=[
            dict(self.company,id=key,rank=rank,cadence_minutes=60,source={'adapter':'pilot'})
            for rank,key in enumerate(('ok','partial','rate_limited'),1)
        ]
        for company in companies:
            status=company['id']
            with patch('job_hunter.store.utcnow',return_value=finished):
                self.store.checked(status,started,{'status':status,'complete':status=='ok',
                                                   'environment':'cloud'})
        now=started+timedelta(minutes=50)
        self.assertEqual(select_due_sources(companies,self.store,now,environment='cloud'),
                         [companies[0]])
        self.assertEqual(select_due_sources(companies,self.store,now-timedelta(seconds=1),
                                            environment='cloud'),[])

    def test_snapshot_requires_application_tables(self):
        with TemporaryDirectory() as directory:
            db_path=Path(directory)/'empty.sqlite3'
            with __import__('sqlite3').connect(db_path) as db:
                db.execute('CREATE TABLE unrelated(id INTEGER)')
            with self.assertRaisesRegex(RuntimeError,'missing application tables'):
                validate_sqlite(db_path)

    def test_snapshot_accepts_pre_migration_core_schema(self):
        with TemporaryDirectory() as directory:
            db_path=Path(directory)/'pre-migration.sqlite3'
            with sqlite3.connect(db_path) as db:
                db.executescript("""
                    CREATE TABLE vacancies(id TEXT PRIMARY KEY, company TEXT NOT NULL, first_seen TEXT NOT NULL, payload TEXT NOT NULL, detected_at TEXT, delivered_at TEXT, message_id TEXT);
                    CREATE TABLE aliases(alias TEXT PRIMARY KEY, vacancy_id TEXT NOT NULL);
                    CREATE TABLE observations(vacancy_id TEXT NOT NULL, source_url TEXT NOT NULL, kind TEXT NOT NULL, observed_at TEXT NOT NULL, publication TEXT, payload TEXT NOT NULL);
                    CREATE TABLE runner_runs(run_id TEXT PRIMARY KEY, event TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, checked_sources INTEGER);
                    CREATE TABLE imported_announcements(digest TEXT PRIMARY KEY, imported_at TEXT NOT NULL, disposition TEXT NOT NULL);
                    CREATE TABLE coverage_events(source_id TEXT NOT NULL, recorded_at TEXT NOT NULL, previous TEXT, current TEXT NOT NULL, evidence TEXT NOT NULL);
                    CREATE TABLE source_checks(id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL, summary TEXT NOT NULL);
                """)
            validate_sqlite(db_path)

    def test_screening_clauses_and_reason_code(self):
        permanent=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. Permanent contract. No mandatory office attendance.')
        self.assertIsNotNone(self.role.evaluate(permanent))
        contractor=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. Independent contractor.')
        result=self.role.evaluate_with_reasons(contractor)
        self.assertIsNone(result['assessment'])
        self.assertIn('employment-exclusion',result['reasons'])
        for text in ('100% travel required','20% travel required'):
            rejected=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. '+text)
            self.assertIsNone(self.role.evaluate(rejected))
        optional=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. Optional travel.')
        self.assertIsNotNone(self.role.evaluate(optional))
        inverse=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. No mandatory office attendance. Mandatory on-call rotation.')
        self.assertIsNone(self.role.evaluate(inverse))

    def test_official_original_date_invalidates_pending_republication(self):
        now=datetime(2026,1,1,tzinfo=timezone.utc)
        refreshed=self.job(posted_at=(now-timedelta(hours=3)).isoformat(),date_kind='last_published')
        original=self.job(posted_at=(now-timedelta(days=3)).isoformat(),date_kind='original_posted')
        with patch('job_hunter.store.utcnow',return_value=now):
            identity=self.store.observe(refreshed,self.role.evaluate(refreshed))
            self.assertEqual(len(self.store.pending()),1)
            self.assertEqual(self.store.observe(original,self.role.evaluate(original)),identity)
            self.assertEqual(self.store.pending(),[])
            row=self.store.db.execute('SELECT detected_at,terminal_reason,payload FROM vacancies WHERE id=?',
                                      (identity,)).fetchone()
        self.assertEqual(row['detected_at'],now.isoformat())
        self.assertEqual(row['terminal_reason'],'expired')
        self.assertEqual(json.loads(row['payload'])['publication']['value'],original.posted_at)

    def test_calendar_date_does_not_discard_a_more_precise_pending_timestamp(self):
        now=datetime(2026,1,3,12,tzinfo=timezone.utc)
        exact=self.job(posted_at='2026-01-01T13:00:00+00:00',date_kind='original_posted')
        calendar=self.job(posted_at='2026-01-01',date_kind='original_posted')
        with patch('job_hunter.store.utcnow',return_value=now):
            identity=self.store.observe(exact,self.role.evaluate(exact))
            self.assertEqual(self.store.observe(calendar,self.role.evaluate(calendar)),identity)
            (pending,)=self.store.pending()
        payload=json.loads(pending['payload'])
        self.assertEqual(payload['publication_precision'],'timestamp')
        self.assertEqual(payload['publication']['value'],exact.posted_at)

    def test_later_employer_date_does_not_override_an_official_original(self):
        now=datetime(2026,1,3,12,tzinfo=timezone.utc)
        original=self.job(posted_at='2026-01-03T10:00:00Z',date_kind='original_posted')
        older=self.job(posted_at='2025-12-31T10:00:00Z',date_kind='published')
        with patch('job_hunter.store.utcnow',return_value=now):
            identity=self.store.observe(original,self.role.evaluate(original))
            self.assertEqual(self.store.observe(older,self.role.evaluate(older)),identity)
            (pending,)=self.store.pending()
        self.assertEqual(json.loads(pending['payload'])['publication']['value'],original.posted_at)

    def test_old_original_prevents_later_republication_detection(self):
        now=datetime(2026,1,1,tzinfo=timezone.utc)
        original=self.job(posted_at=(now-timedelta(days=3)).isoformat(),date_kind='original_posted')
        refreshed=self.job(posted_at=(now-timedelta(hours=3)).isoformat(),date_kind='last_published')
        with patch('job_hunter.store.utcnow',return_value=now):
            undated=self.job()
            identity=self.store.observe(undated,None)
            self.assertEqual(self.store.observe(original,self.role.evaluate(original)),identity)
            self.assertEqual(self.store.observe(refreshed,self.role.evaluate(refreshed)),identity)
            self.assertEqual(self.store.pending(),[])
        row=self.store.db.execute('SELECT detected_at,payload FROM vacancies WHERE id=?',(identity,)).fetchone()
        self.assertIsNone(row['detected_at'])
        self.assertEqual(json.loads(row['payload'])['publication']['value'],original.posted_at)

    def test_outbox_missing_topic_and_expiry(self):
        job=self.job(posted_at=(utcnow()-timedelta(hours=47)).isoformat(),date_kind='original_posted')
        identity=self.store.observe(job,self.role.evaluate(job))
        self.assertIsNotNone(identity)
        with patch.dict('os.environ',{},clear=True):
            with self.assertRaisesRegex(RuntimeError,'NTFY_TOPIC'):
                from job_hunter.notify import deliver
                deliver(self.store)
        with self.store.db:
            payload=json.loads(self.store.db.execute(
                "SELECT payload FROM vacancies WHERE id=?",(identity,)).fetchone()[0])
            payload['publication']['value']=(utcnow()-timedelta(hours=50)).isoformat()
            payload['publication_precision']='timestamp'
            self.store.db.execute(
                "UPDATE vacancies SET payload=? WHERE id=?",
                (json.dumps(payload),identity))
        self.assertEqual(len(self.store.pending()),0)

if __name__=='__main__':
    unittest.main()
