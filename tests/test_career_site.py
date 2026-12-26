import unittest
from unittest.mock import Mock

from job_hunter.data_boards import DataFetcher
from job_hunter.data_roles import DataRoles


class CareerSite(unittest.TestCase):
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
