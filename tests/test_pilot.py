import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from job_hunter.data_roles import DataRoles
from job_hunter.models import Job, utcnow
from job_hunter.social import ingest
from job_hunter.store import Store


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
        return Job('pilot','Pilot','Data Engineer',self.url,description=kw.pop('description','Build data pipelines. Remote in Portugal.'),**kw)

    def test_social_first_and_official_duplicate(self):
        post={'profile':self.company['people'][0]['profile'],'author':'Pilot Recruiter','url':'https://www.linkedin.com/posts/pilot_activity-123','text':'We are hiring a Data Engineer. Remote in Portugal.','role':'Data Engineer','publication_verified':True,'published_at':utcnow().isoformat(),'application_links':[self.url+'?utm_source=linkedin']}
        identity=ingest(self.store,self.company,post)
        self.assertIsNotNone(identity)
        self.assertEqual(len(self.store.pending()),1)
        self.store.delivered(identity,'pilot-message')
        job=self.job(posted_at=utcnow().isoformat(),date_kind='original_posted')
        self.assertEqual(identity,self.store.observe(job,self.role.evaluate(job)))
        self.assertEqual(len(self.store.pending()),0)
        self.assertEqual(self.store.db.execute('select count(*) from observations').fetchone()[0],2)

    def test_time_window(self):
        for date,kind in [(utcnow()-timedelta(hours=49),'published'),(utcnow()+timedelta(minutes=1),'published'),(utcnow(),'updated')]:
            job=self.job(posted_at=date.isoformat(),date_kind=kind)
            self.store.observe(job,self.role.evaluate(job))
        self.assertEqual(len(self.store.pending()),0)

    def test_high_salary_does_not_override_conditions(self):
        for condition in ['Mandatory weekly office attendance. Office every week.','Mandatory on-call rotation.','At least 5 years of experience.','German is mandatory.','Fixed-term contract.']:
            job=self.job(description='Portugal annual base salary €90k per year. Build data pipelines. Remote in Portugal. '+condition)
            self.assertIsNone(self.role.evaluate(job),condition)
        job=self.job(description='Portugal annual base salary €45k per year. Remote in Portugal.')
        self.assertIsNone(self.role.evaluate(job))

    def test_salary_threshold_overlap_is_unknown(self):
        job=self.job(description='Portugal annual base salary €50k to €70k per year. Remote in Portugal.')
        self.assertIn('Portugal base salary',self.role.evaluate(job)['unknown'])

    def test_outside_origin(self):
        self.assertIsNone(self.role.evaluate(self.job(metadata={'origin':'US'})))

if __name__=='__main__':
    unittest.main()
