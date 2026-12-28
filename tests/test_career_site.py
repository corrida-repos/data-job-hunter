import json
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from job_hunter.data_boards import DataFetcher
from job_hunter.data_roles import DataRoles
from job_hunter.htmlutil import enrich_job
from job_hunter.http import FetchError
from job_hunter.models import Job, canonical_url
from job_hunter.posting_dates import publication_candidate


class CareerSite(unittest.TestCase):
    def test_career_site_preserves_verified_canonical_vacancy_link(self):
        listing = 'https://careers.example.com/jobs'
        detail = listing + '/data-quality/123'
        source = {'id': 'fixture', 'name': 'Fixture', 'careers_url': listing, 'source': {
            'adapter': 'career_site', 'listing_url': listing, 'preserve_canonical_link': True}}
        for advertised, expected in ((detail+'/', detail+'/'), (listing+'/another/456/', detail)):
            with self.subTest(advertised=advertised):
                client = Mock()
                pages = {
                    listing: f'<a href="{detail}/">Data Quality Engineer</a>',
                    detail: (f'<html><head><link rel="canonical" href="{advertised}"></head>'
                             '<main><p>Build and maintain data-quality services and '
                             'automate monitoring across the data platform. Document quality '
                             'checks and maintain the incident response runbook.</p></main></html>'),
                }
                client.text.side_effect = lambda url, **kwargs: pages[url]
                result = DataFetcher(client, DataRoles()).fetch(source)
                job, = result.jobs
                self.assertEqual(job.url, expected)
                self.assertEqual(canonical_url(job.url), detail)

    def test_pcsx_screens_expanded_requirements_before_pagination_exhausts_budget(self):
        base = 'https://careers.example.com'
        title = 'Data Management Architect'
        requirements = '<details><summary>Read more</summary><ul><li>10+ years of relevant experience in data or configuration management.</li></ul></details>'
        preview = 'Design and build data pipelines, and maintain the platform across the company.'
        jobs = [{'id': identity, 'name': title} for identity in (101, 102, 103)]

        def response(url, **kwargs):
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            if parts.path.endswith('/search'):
                if query['start'] != ['0']:
                    raise FetchError('Simulated source budget', 'budget_exceeded')
                return {'status': 200, 'data': {'positions': jobs, 'count': 4}}
            self.assertEqual(query['position_id'], ['102'])
            return {'status': 200, 'data': {'id': 102, 'name': title,
                    'jobDescription': f'<p>{preview}</p>{requirements}'}}

        def page(url, **kwargs):
            if '/103?' in url:
                raise FetchError('Simulated unavailable detail', 'error')
            description = f'<p>{preview}</p>{requirements}' if '/101?' in url else f'{preview} Read more…'
            posting = {'@type': 'JobPosting', 'url': url, 'title': title,
                       'description': description}
            return f'<script type="application/ld+json">{json.dumps(posting)}</script>'

        client = Mock()
        client.json.side_effect = response
        client.text.side_effect = page
        source = {'id': 'fixture', 'name': 'Fixture', 'source': {
            'adapter': 'eightfold_pcsx', 'base': base, 'domain': 'example.com'}}
        roles = DataRoles()
        result = DataFetcher(client, roles).fetch(source)

        self.assertEqual(result.status, 'budget_exceeded')
        self.assertEqual(result.discovered, 3)
        self.assertEqual({job.source_id: roles.evaluate_with_reasons(job)['reasons']
                          for job in result.jobs}, {
            '101': ['experience-over-maximum'],
            '102': ['experience-over-maximum'],
            '103': ['requirements-incomplete'],
        })

    def test_xpand_distinct_pages_keep_listings_when_details_or_dates_are_missing(self):
        listing = 'https://xpand-it.com/pt-pt/carreiras/oportunidades-emprego/'
        second_page = listing.rstrip('/') + '?_page=2'
        page_one_job = 'https://xpand-it.com/pt-pt/oportunidades-emprego/data-engineering/data-engineer'
        page_two_jobs = [
            f'https://xpand-it.com/pt-pt/oportunidades-emprego/data-engineering/data-engineer-{index}'
            for index in range(8)
        ]
        detail_with_update_only = f'''<html><script type="application/ld+json">
        {{"@type":"JobPosting","title":"Data Engineer","url":"{page_one_job}",
         "description":"Build and maintain data pipelines across the company.",
         "dateModified":"2026-12-26T10:00:00Z"}}</script></html>'''
        pages = {
            listing: f'''
                <a href="{page_one_job}">Data Engineer</a>
                <a href="{second_page}">Next</a>
            ''',
            second_page: ''.join(
                f'<a href="{url}">Data Engineer {index}</a>'
                for index, url in enumerate(page_two_jobs)
            ),
            page_one_job: detail_with_update_only,
        }
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages.get(url, '<html>Unavailable</html>')
        source = {
            'id': 'data-xpand-it',
            'name': 'Xpand IT',
            'careers_url': listing,
            'source': {'adapter': 'career_site', 'max_pages': 10},
        }

        result = DataFetcher(client, DataRoles()).fetch(source)

        self.assertEqual(result.status, 'partial')
        self.assertFalse(result.complete)
        self.assertEqual(result.discovered, 9)
        self.assertEqual({job.url for job in result.jobs}, {page_one_job, *page_two_jobs})
        first_job = next(job for job in result.jobs if job.url == page_one_job)
        self.assertIsNone(first_job.posted_at)
        self.assertEqual(first_job.date_kind, 'unknown')
        self.assertEqual(first_job.date_evidence, '')
        self.assertIsNone(publication_candidate(first_job, accept_employer_dates=True))
        self.assertEqual(sum(not job.detail_ok for job in result.jobs), 8)
        self.assertEqual(result.source_urls[0], listing)
        self.assertIn(second_page, result.source_urls)

    def test_career_site_repeated_job_on_second_page_stays_incomplete(self):
        listing = 'https://xpand-it.com/pt-pt/carreiras/oportunidades-emprego/'
        second_page = listing.rstrip('/') + '?_page=2'
        job_url = 'https://xpand-it.com/pt-pt/oportunidades-emprego/data-engineering/data-engineer'
        pages = {
            listing: f'''
                <a href="{job_url}">Data Engineer</a>
                <a href="{second_page}">Next</a>
            ''',
            second_page: f'<a href="{job_url}">Data Engineer</a>',
            'https://xpand-it.com/sitemap.xml': '<urlset/>',
            job_url: '''
                <script type="application/ld+json">
                {"@type":"JobPosting","title":"Data Engineer",
                 "description":"Build and maintain data pipelines across the company."}
                </script>
            ''',
        }
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages[url]
        source = {
            'id': 'data-xpand-it',
            'name': 'Xpand IT',
            'careers_url': listing,
            'source': {'adapter': 'career_site', 'max_pages': 10},
        }

        result = DataFetcher(client, DataRoles()).fetch(source)

        self.assertEqual(result.status, 'partial')
        self.assertFalse(result.complete)
        self.assertEqual(result.discovered, 1)
        self.assertEqual([job.url for job in result.jobs], [job_url])
        self.assertIn(second_page, result.source_urls)

    def test_career_site_missing_page_is_not_successful_empty_inventory(self):
        listing = 'https://xpand-it.com/pt-pt/carreiras/oportunidades-emprego/'
        second_page = listing.rstrip('/') + '?_page=2'
        client = Mock()
        def read(url, **kwargs):
            if url == listing:
                return '<a href="' + second_page + '">Next</a>'
            raise FetchError('missing page', 'not_found')
        client.text.side_effect = read
        source = {
            'id': 'data-xpand-it',
            'name': 'Xpand IT',
            'careers_url': listing,
            'source': {'adapter': 'career_site', 'max_pages': 10},
        }

        result = DataFetcher(client, DataRoles()).fetch(source)

        self.assertEqual(result.status, 'not_found')
        self.assertFalse(result.complete)
        self.assertEqual(result.source_urls, [listing, second_page])

    def test_siemens_counts_job_detail_links_and_follows_next_control(self):
        host = 'https://jobs.siemens.com'
        listing = host + '/en_US/externaljobs/SearchJobs'
        next_url = listing + '?folderOffset=6&folderRecordsPerPage=6'
        detail = host + '/en_US/externaljobs/JobDetail/2'
        pages = {
            listing: '''
                <a href="../externaljobs/JobDetail/1">Warehouse Assistant</a>
                <a href="SearchJobs/?folderRecordsPerPage=6&amp;folderOffset=6">
                    Next &gt;&gt;
                </a>
            ''',
            next_url: '''
                <a href="../externaljobs/JobDetail/2">Data Engineer</a>
                <a href="../externaljobs/JobDetail/2">Learn more</a>
            ''',
            detail: '''
                <script type="application/ld+json">
                {"@type":"JobPosting","title":"Data Engineer",
                 "description":"Build data pipelines. Remote in Portugal."}
                </script>
            ''',
        }
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages[url]
        source = {'id': 'siemens-fixture', 'name': 'Siemens', 'careers_url': listing,
                  'source': {'adapter': 'career_site'}}
        result = DataFetcher(client, DataRoles()).fetch(source)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.discovered, 2)
        self.assertEqual(result.source_urls, [listing, next_url, detail])
        self.assertEqual([job.url for job in result.jobs], [detail])
        self.assertIsNone(result.jobs[0].posted_at)

    def test_siemens_office_site_only_work_mode_overrides_description(self):
        config = Path(__file__).resolve().parents[1] / 'config' / 'employers.json'
        company = next(row for row in json.loads(config.read_text()) if row['id'] == 'data-siemens')
        listing = company['careers_url']
        detail = listing + '/JobDetail/533822'
        pages = {
            listing: f'<a href="{detail}">IT Solution Architect (m/f/d)</a>',
            detail: '''
                <script type="application/ld+json">
                {"@type":"JobPosting","title":"IT Solution Architect (m/f/d)",
                 "jobLocationType":"TELECOMMUTE",
                 "description":"Design and build data pipelines and document integrations for the teams operating the platform across Europe."}
                </script>
                <main>
                    <h1>IT Solution Architect (m/f/d)</h1>
                    <div class="article__content__view__field">
                        <div class="article__content__view__field__label">Work mode</div>
                        <div class="article__content__view__field__value">Office/Site only</div>
                    </div>
                </main>
            ''',
        }
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages[url]
        roles = DataRoles()
        job, = DataFetcher(client, roles).fetch(company).jobs
        self.assertEqual(job.workplace, 'onsite')
        self.assertEqual(roles.evaluate_with_reasons(job)['reasons'], ['workplace-exclusion'])

    def test_shared_detail_parser_uses_job_scoped_work_mode_fields(self):
        listing = 'https://careers.example.com/jobs'
        detail = listing + '/data-engineer'
        company = {'id': 'fixture', 'name': 'Fixture', 'careers_url': listing,
                   'source': {'adapter': 'career_site'}}
        schema = '''<script type="application/ld+json">
            {"@type":"JobPosting","title":"Data Engineer",
             "description":"Build and maintain data pipelines and document integrations for teams operating the company data platform."}
            </script>'''
        for field, mode in (
            ('<dl><dt>Modalidade de trabalho</dt><dd>Presencial</dd></dl>', 'onsite'),
            ('<table><tr><th>Workplace type</th><td>On-site</td></tr></table>', 'onsite'),
            ('<p><strong>Work arrangement:</strong> Fully remote</p>', 'remote'),
            ('<p>Work mode: Hybrid</p>', 'hybrid'),
            ('<p>Work mode: Hybrid</p><p>Work mode: Remote</p>', 'unknown'),
            ('<p>Work mode: Hybrid or Remote</p>', 'unknown'),
            ('<div><p hidden>Work mode: Office only</p></div>', 'unknown'),
            ('<aside><p>Work mode: Office only</p></aside>', 'unknown'),
        ):
            with self.subTest(field=field):
                client = Mock()
                pages = {
                    listing: f'<a href="{detail}">Data Engineer</a>',
                    detail: schema + f'''
                        <main>
                            <article><h1>Data Engineer</h1>{field}</article>
                            <article><h2>Other jobs</h2><p>Work mode: Office only</p></article>
                        </main>
                    ''',
                }
                client.text.side_effect = lambda url, **kwargs: pages[url]
                roles = DataRoles()
                job, = DataFetcher(client, roles).fetch(company).jobs
                self.assertEqual(job.workplace, mode)
                expected_reasons = ['workplace-exclusion'] if mode == 'onsite' else []
                self.assertEqual(roles.evaluate_with_reasons(job)['reasons'], expected_reasons)

    def test_sap_sitemap_counts_unique_vacancies_and_ignores_lastmod(self):
        host = 'https://jobs.sap.com'
        listing = host + '/en/jobs/'
        sitemap = listing + 'sitemap.xml'
        detail = listing + '123/data-engineer/'
        second = listing + '456/data-engineer/'
        pages = {
            sitemap: f'''
                <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
                    <url><loc>{detail}</loc><lastmod>2026-12-26</lastmod></url>
                    <url><loc>{detail}</loc></url>
                    <url><loc>{second}</loc></url>
                    <url><loc>{listing}789/account-executive/</loc></url>
                </urlset>
            ''',
            detail: f'''
                <script type="application/ld+json">
                {{"@type":"JobPosting","title":"Data Engineer","url":"{detail}",
                 "identifier":{{"value":"REF-123"}},
                 "description":"Build data pipelines for operational reporting. Work remotely in Portugal."}}
                </script>
            ''',
        }
        pages[second] = (pages[detail].replace(detail, second).replace("REF-123", "REF-456")
                         .replace('"title":', '"datePosted":"2026-12-24","title":')
                         + '<main><h1>Data Engineer</h1><p>Work mode: Office only</p></main>')
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages[url]
        source = {'id': 'sap-fixture', 'name': 'SAP', 'careers_url': listing,
                  'source': {'adapter': 'sap_jobs', 'sitemap_url': sitemap}}
        result = DataFetcher(client, DataRoles()).fetch(source)
        self.assertTrue(result.complete)
        self.assertEqual(result.discovered, 3)
        self.assertEqual(result.source_urls, [sitemap, detail, second])
        self.assertEqual([job.source_id for job in result.jobs], ['123', '456'])
        self.assertEqual([job.posted_at for job in result.jobs], [None, '2026-12-24'])
        self.assertEqual([job.workplace for job in result.jobs], ['unknown', 'onsite'])
        self.assertEqual([job.metadata['requisition_id'] for job in result.jobs],
                         ['REF-123', 'REF-456'])

        pages[second] = pages[second].replace(second, detail)
        result = DataFetcher(client, DataRoles()).fetch(source)
        self.assertFalse(result.complete)
        self.assertEqual([job.source_id for job in result.jobs], ['123'])

    def test_xpand_extracts_elementor_career_detail_without_inventing_date(self):
        config = Path(__file__).resolve().parents[1] / 'config' / 'employers.json'
        companies = json.loads(config.read_text(encoding='utf-8-sig'))
        company = next(item for item in companies if item['id'] == 'data-xpand-it')
        url = 'https://xpand-it.com/pt-pt/oportunidades-emprego/example/data-engineer/'
        job = Job(company['id'], company['name'], 'Data Engineer', url)
        body = '''
            <div data-elementor-type="wp-post" data-elementor-post-type="career">
                <h1>Data Engineer</h1>
                <p>Build and maintain data pipelines for operational reporting in Portugal. Monitor data quality and work alongside reporting teams.</p>
            </div>
            <footer>Newsletter signup</footer>
        '''
        enrich_job(job, body, url, company['source']['body_xpath'])
        self.assertTrue(job.detail_ok)
        self.assertIn('data pipelines', job.description)
        self.assertNotIn('Newsletter', job.description)
        self.assertIsNone(job.posted_at)

    def test_sitemap_fallback_runs_when_retained_listings_have_no_details(self):
        listing = 'https://careers.example.com/jobs'
        old = listing + '/data-engineer-old'
        new = listing + '/data-engineer-new'
        sitemap = 'https://careers.example.com/sitemap.xml'
        pages = {
            listing: f'<a href="{old}">Data Engineer</a>',
            old: '<html>Unavailable</html>',
            sitemap: f'<urlset><url><loc>{old}/</loc></url><url><loc>{new}</loc></url></urlset>',
            new: '''
                <script type="application/ld+json">
                {"@type":"JobPosting","title":"Data Engineer New",
                 "description":"Build and maintain data pipelines across the company."}
                </script>
            ''',
        }
        client = Mock()
        client.text.side_effect = lambda url, **kwargs: pages[url]
        source = {'id': 'fixture', 'name': 'Fixture', 'careers_url': listing,
                  'source': {'adapter': 'career_site'}}

        result = DataFetcher(client, DataRoles()).fetch(source)

        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.discovered, 2)
        self.assertEqual(result.source_urls, [listing, old, sitemap, new])
        self.assertEqual([(job.url, job.detail_ok) for job in result.jobs],
                         [(old, False), (new, True)])

    def test_dellent_filters_visibility_and_requires_publication_evidence(self):
        endpoint = 'https://dellentconsulting.com/api/database'
        visible = {
            'status': 'Open & Visible', 'id': 42, 'slug': '42/data-engineer',
            'title': 'Data Engineer', 'date': '2026-12-26',
            'locations': [{'title': 'Lisboa'}], 'types': [{'name': 'Remote'}],
            'description': '<p>Build and maintain data pipelines across the company and monitor data quality.</p>',
        }
        client = Mock()
        client.json.return_value = {'careers': [
            visible, {**visible, 'id': 43, 'slug': '43/data-engineer', 'status': 'Open'},
        ]}
        company = {'id': 'dellent', 'name': 'Dellent', 'careers_url': endpoint,
                   'source': {'adapter': 'dellent_jobs', 'jobs_url': endpoint}}

        result = DataFetcher(client, DataRoles()).fetch(company)

        self.assertTrue(result.complete)
        self.assertEqual(result.discovered, 1)
        self.assertEqual(len(result.jobs), 1)
        job = result.jobs[0]
        self.assertEqual(job.url, 'https://dellentconsulting.com/projetos/42/data-engineer')
        self.assertEqual(job.workplace, 'remote')
        self.assertEqual(job.location, 'Lisboa')
        self.assertIsNone(publication_candidate(job, accept_employer_dates=True))

        client.json.return_value['careers'].append({**visible, 'slug': '999/other'})
        result = DataFetcher(client, DataRoles()).fetch(company)
        self.assertFalse(result.complete)
        self.assertEqual(result.discovered, 1)

    def test_bi4all_public_list_requires_open_status_and_does_not_infer_dates(self):
        endpoint = 'https://employee-backend-bi4all.azurewebsites.net/api/LandingPage/GetOpporturnities?type=GENERAL'
        identity = '76baa379-e705-411a-998e-85d8de4d60ac'
        open_job = {
            'canApply': True, 'hiringOfferID': identity, 'name': 'Data Engineer',
            'description': '<p>Build and maintain data pipelines across the company and monitor data quality.</p>',
            'profileDescription': '<p>Experience with SQL.</p>', 'localType': 'Lisboa',
            'hiringOfferDate': '2026-12-26',
        }
        client = Mock()
        client.json.return_value = {'error': False, 'code': 200, 'value': {'opportunities': [
            open_job, {**open_job, 'canApply': False, 'hiringOfferID': 'closed'},
        ]}}
        company = {'id': 'bi4all', 'name': 'BI4ALL',
                   'careers_url': 'https://careers.bi4allconsulting.com/en/',
                   'source': {'adapter': 'bi4all_jobs', 'jobs_url': endpoint}}

        result = DataFetcher(client, DataRoles()).fetch(company)

        self.assertTrue(result.complete)
        self.assertEqual(result.discovered, 1)
        self.assertEqual(len(result.jobs), 1)
        job = result.jobs[0]
        self.assertEqual(job.url, 'https://careers.bi4allconsulting.com/opportunities/detail/' + identity + '?lang=en')
        self.assertIn('Experience with SQL.', job.description)
        self.assertIsNone(publication_candidate(job, accept_employer_dates=True))

        client.json.return_value['error'] = True
        result = DataFetcher(client, DataRoles()).fetch(company)
        self.assertEqual(result.status, 'source_error')
        self.assertFalse(result.complete)

    def test_decskill_detail_extracts_scope_before_screening(self):
        config = Path(__file__).resolve().parents[1] / 'config' / 'employers.json'
        companies = json.loads(config.read_text(encoding='utf-8-sig'))
        company = next(item for item in companies if item['id'] == 'data-decskill')
        url = 'https://decskill.com/portfolio/fixture/'
        job = Job(company['id'], company['name'], 'Data Engineer', url)
        body = '''
            <div data-elementor-type="wp-post">
                <h1>Data Engineer</h1>
                <h2>Requisitos:</h2>
                <p>Build and maintain data pipelines for operational reporting. At least 5 years of experience.</p>
            </div>
            <footer>Related roles and newsletter signup</footer>
        '''
        enrich_job(job, body, url, company['source']['body_xpath'])
        self.assertTrue(job.detail_ok)
        self.assertNotIn('newsletter', job.description)
        self.assertIsNone(DataRoles().evaluate(job))
        self.assertIsNone(publication_candidate(job, accept_employer_dates=True))

    def test_aubay_lists_active_public_roles_without_fetching_restricted_details(self):
        listing = 'https://www.aubay.pt/carreira'
        active = {
            'id': 42, 'active': True, 'titlePt': 'Data Engineer',
            'startDate': '2026-12-26', 'location': 'Lisboa',
        }
        attributes = {'opportunities': {'jobs': [active, {**active, 'id': 43, 'active': False}]}}
        state = {'props': {'pageProps': {'document': {'attributes': attributes}}}}
        client = Mock()
        client.text.return_value = f'<script id="__NEXT_DATA__">{json.dumps(state)}</script>'
        company = {'id': 'aubay', 'name': 'Aubay', 'careers_url': listing,
                   'source': {'adapter': 'aubay_jobs'}}

        result = DataFetcher(client, DataRoles()).fetch(company)

        self.assertFalse(result.complete)
        self.assertEqual(result.discovered, 1)
        self.assertEqual(len(result.jobs), 1)
        job = result.jobs[0]
        self.assertEqual(job.url, listing + '?o=42')
        self.assertTrue(job.metadata['date_page_checked'])
        self.assertIsNone(publication_candidate(job, accept_employer_dates=True))
        client.text.assert_called_once()
