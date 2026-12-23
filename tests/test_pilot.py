import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from job_hunter.maintenance import apply_review
from job_hunter.__main__ import run
from job_hunter.data_roles import DataRoles
from job_hunter.models import Job, utcnow
from job_hunter.notify import send_test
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

    def test_source_failure_isolated_and_recovery_logged(self):
        companies=[dict(self.company,id='a',name='A',rank=1,source={'adapter':'pilot'}),dict(self.company,id='b',name='B',rank=2,source={'adapter':'pilot'})]
        def first(company,client):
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

    def test_recruiter_change(self):
        c=dict(self.company,rank=1)
        event={'company_id':'pilot','action':'review_person','evidence':{'source':'https://example.com/departure','date':'2026-01-01','supports':'Verified synthetic departure'},'profile':c['people'][0]['profile'],'name':'Pilot Recruiter','role':'Recruiter','affiliation':'retired','next_review':'2027-01-01'}
        changes=[];apply_review([c],[],[],changes,event)
        self.assertEqual(c['people'][0]['affiliation'],'retired')
        self.assertEqual(changes[0]['previous_affiliation'],'verified')

    def test_structured_salary_and_no_talent_pool(self):
        self.assertFalse(self.role.family('Talent Pool: Data Engineer'))
        job=self.job(location='Portugal',metadata={'compensation':{'compensationTiers':[{'title':None,'components':[{'compensationType':'Salary','interval':'1 YEAR','currencyCode':'EUR','minValue':35000,'maxValue':50000}]}]}})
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

if __name__=='__main__':
    unittest.main()
