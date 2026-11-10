"""Exact opt-in metadata cancellation evidence; no cancellation is success."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib'))
from test_pr_repair_actions import fixture, PREFIX, CHECKS, PR_RUNS
from test_github_pr_repair import REPO, HEAD, TARGET, NEW, config, check, changes, Dispatch
import github_pr_repair as repair
from github_maintenance import GitHubError, GitHubClient

PATH='.github/workflows/auto-approve.yml'
BLOB='f'*40
CAT=PREFIX+f'/actions/workflows/88/runs?event=pull_request&head_sha={HEAD}'
RULE=dict(version=1,workflow_id=88,path=PATH,event='pull_request',app_id=15368,context='Auto Approve',workflow_blob_sha=BLOB)

def setup_metadata(successor=True):
    c=fixture('failure')
    c.responses[PREFIX+'/actions/workflows/88']=dict(id=88,path=PATH,state='active')
    for sha in [HEAD,TARGET]:c.responses[PREFIX+'/contents/'+PATH+'?ref='+sha]=dict(type='file',sha=BLOB)
    def add(rid,jid,cid,outcome,stamp):
        run=copy.deepcopy(c.responses[PREFIX+'/actions/runs/100'])
        run.update(id=rid,workflow_id=88,path=PATH,conclusion=outcome,created_at=stamp)
        job=copy.deepcopy(c.responses[PREFIX+'/actions/jobs/200'])
        job.update(id=jid,run_id=rid,name='Auto Approve',conclusion=outcome,check_run_url=f'https://api.github.com/{PREFIX}/check-runs/{cid}')
        raw=check(outcome,id=cid,name='Auto Approve',details_url=f'https://github.com/{REPO}/actions/runs/{rid}/job/{jid}')
        c.responses[PREFIX+f'/actions/runs/{rid}']=run;c.responses[PREFIX+f'/actions/jobs/{jid}']=job
        c.page_responses[CHECKS].append(raw)
        return copy.deepcopy(run)
    rows=[add(110,210,10,'cancelled','2026-11-09T00:00:00Z')]
    if successor:rows.append(add(120,220,11,'success','2026-11-09T00:01:00Z'))
    c.page_responses[CAT]=rows
    policy=config(live_required_policy=[REPO],optional_cancelled_metadata={REPO:[copy.deepcopy(RULE)]})
    return c,policy

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.rules=dict(checks=[dict(context='unit',app_id=15368)],fingerprint='1'*64,not_evaluated_types=[])
        p=patch.object(repair,'live_required_checks',return_value=self.rules);p.start();self.addCleanup(p.stop)
    def see(self,c,p):return repair.GitHubRepair(c,p).observe(REPO,1)
    def test_latest_cancelled_terminal_not_positive(self):
        c,p=setup_metadata(False);s=self.see(c,p)
        self.assertEqual(s['ci_state'],'failed');self.assertEqual(s['optional_cancelled_metadata'][0]['disposition'],'terminal_optional_cancelled')
        self.assertEqual(len(s['checks']),2);self.assertEqual([f['name'] for f in s['failures']],['unit'])
    def test_old_cancelled_superseded_by_actual_success(self):
        c,p=setup_metadata();s=self.see(c,p)
        self.assertEqual(s['ci_state'],'failed');proof=s['optional_cancelled_metadata'][0]
        self.assertEqual(proof['disposition'],'superseded');self.assertEqual(proof['superseded_by']['run_id'],120)
        self.assertEqual(proof['superseded_by']['job_id'],220);self.assertEqual(len(s['checks']),3)
    def test_unknown_default_and_active_stays_pending(self):
        c,p=setup_metadata();p.pop('optional_cancelled_metadata')
        self.assertEqual(self.see(c,p)['ci_state'],'unknown')
        c.page_responses[CHECKS][-1]['status']='in_progress';c.page_responses[CHECKS][-1]['conclusion']=None
        self.assertEqual(self.see(c,p)['ci_state'],'pending')
    def test_all_metadata_catalogue_active_even_without_check(self):
        for older in [False,True]:
            with self.subTest(older=older):
                c,p=setup_metadata();run=copy.deepcopy(c.page_responses[CAT][0 if older else -1]);run.update(id=110 if older else 130,run_attempt=2,status='queued',conclusion=None)
                if older:c.page_responses[CAT][0]=run
                else:c.page_responses[CAT].append(run)
                c.responses[PREFIX+f'/actions/runs/{run["id"]}']=copy.deepcopy(run)
                s=self.see(c,p);self.assertEqual(s['ci_state'],'pending');self.assertEqual(s['optional_cancelled_metadata'],[])
                self.assertRegex(s['optional_cancelled_metadata_fingerprint'],r'^[a-f0-9]{64}$')
    def test_no_cancelled_check_stale_catalogue_cannot_hide_active_retry(self):
        for run_id in [110,120]:
            c,p=setup_metadata();c.page_responses[CHECKS]=[r for r in c.page_responses[CHECKS] if r['conclusion']!='cancelled']
            c.responses[PREFIX+f'/actions/runs/{run_id}'].update(run_attempt=2,status='in_progress',conclusion=None)
            state=self.see(c,p);self.assertEqual(state['ci_state'],'pending');self.assertIn('optional_metadata_catalogue_changed',state['reasons'])
            self.assertFalse(any(row[1]=='POST' for row in c.calls))
            c.page_responses[PREFIX+'/pulls?state=open']=[{'number':1}]
            api=repair.GitHubRepair(c,p);dispatch=Dispatch()
            with tempfile.TemporaryDirectory() as temp:
                store=repair.RepairStore(Path(temp)/'state')
                try:
                    with patch.object(api,'inventory',return_value=[REPO]):repair.reconcile(api,store,dispatch,p,1000)
                    self.assertEqual(dispatch.tasks,[])
                finally:store.close()
    def test_no_cancelled_check_direct_attempt_or_source_drift_is_unknown(self):
        for field,value in [('run_attempt',2),('head_branch','other')]:
            c,p=setup_metadata();c.page_responses[CHECKS]=[r for r in c.page_responses[CHECKS] if r['conclusion']!='cancelled']
            c.responses[PREFIX+'/actions/runs/120'][field]=value
            self.assertEqual(self.see(c,p)['ci_state'],'unknown')
    def test_workflow_blob_and_unbound_identity_fail_closed(self):
        for kind in ['blob','job','head','base','attempt','duplicate','latestneutral','latestfailure','notcatalogued']:
            with self.subTest(kind=kind):
                c,p=setup_metadata()
                if kind=='blob':c.responses[PREFIX+'/contents/'+PATH+'?ref='+HEAD]['sha']='e'*40
                if kind=='job':c.responses[PREFIX+'/actions/jobs/210']['check_run_url']='wrong'
                if kind=='head':c.responses[PREFIX+'/actions/runs/110']['head_sha']=NEW
                if kind=='base':c.responses[PREFIX+'/actions/runs/110']['pull_requests'][0]['base']['sha']=NEW
                if kind=='attempt':c.responses[PREFIX+'/actions/jobs/210']['run_attempt']=2
                if kind=='duplicate':c.page_responses[CHECKS].append(copy.deepcopy(c.page_responses[CHECKS][1]))
                if kind.startswith('latest'):
                    outcome='neutral' if kind=='latestneutral' else 'failure'
                    c.page_responses[CAT][-1]['conclusion']=outcome;c.responses[PREFIX+'/actions/runs/120']['conclusion']=outcome
                if kind=='notcatalogued':c.page_responses[CAT]=c.page_responses[CAT][1:]
                s=self.see(c,p);self.assertEqual(s['ci_state'],'unknown');self.assertEqual(s['optional_cancelled_metadata'],[])
    def test_required_context_veto_and_unknown_policy(self):
        for app in [None,15368]:
            c,p=setup_metadata();self.rules['checks'].append(dict(context='Auto Approve',app_id=app))
            s=self.see(c,p);self.assertEqual(s['ci_state'],'unknown');self.assertIn('optional_cancelled_required_veto',s['reasons']);self.rules['checks'].pop()
    def test_static_and_applicable_conditional_required_veto(self):
        c,p=setup_metadata();p['required_contexts']={REPO:['Auto Approve']}
        self.assertIn('optional_cancelled_required_veto',self.see(c,p)['reasons'])
        c,p=setup_metadata();p['live_required_policy']=[]
        from test_pr_repair_conditional import contract
        p['conditional_required_policy']={REPO:contract()}
        snapshot=dict(known=True,fingerprint='2'*64,scope='private',requirements=[dict(context='Auto Approve',app_id=15368)])
        with patch.object(repair,'conditional_required_checks',return_value=snapshot),patch.object(repair,'bind_conditional_checks',return_value=dict(known=True,successful=False,missing=[],runs=[])):
            state=self.see(c,p)
        self.assertEqual(state['ci_state'],'unknown');self.assertIn('optional_cancelled_required_veto',state['reasons'])
        snapshot.update(known=False,reason='unavailable')
        with patch.object(repair,'conditional_required_checks',return_value=snapshot):state=self.see(c,p)
        self.assertEqual(state['ci_state'],'unknown');self.assertIn('optional_cancelled_required_policy_unknown',state['reasons'])
    def test_same_run_old_attempt_requires_real_historical_get(self):
        c,p=setup_metadata(False);old=copy.deepcopy(c.responses[PREFIX+'/actions/runs/110'])
        now=copy.deepcopy(old);now.update(run_attempt=2,conclusion='success')
        c.responses[PREFIX+'/actions/runs/110']=now;c.responses[PREFIX+'/actions/runs/110/attempts/1']=old;c.page_responses[CAT]=[now]
        j=copy.deepcopy(c.responses[PREFIX+'/actions/jobs/210']);j.update(id=211,run_attempt=2,conclusion='success',check_run_url=f'https://api.github.com/{PREFIX}/check-runs/11');c.responses[PREFIX+'/actions/jobs/211']=j
        c.page_responses[CHECKS].append(check('success',id=11,name='Auto Approve',details_url=f'https://github.com/{REPO}/actions/runs/110/job/211'))
        s=self.see(c,p);self.assertEqual(s['ci_state'],'failed');self.assertEqual(s['optional_cancelled_metadata'][0]['disposition'],'superseded')
        self.assertTrue(any('/attempts/1' in x[0] for x in c.calls))
    def test_page_two_pending_and_cap_refuses(self):
        for capped in [False,True]:
            c,p=setup_metadata();base=copy.deepcopy(c.page_responses[CAT][0]);first=[]
            for i in range(100):r=copy.deepcopy(base);r.update(id=1000+i);first.append(r)
            active=copy.deepcopy(base);active.update(id=2000,status='queued',conclusion=None)
            for row in first+[active]:c.responses[PREFIX+f'/actions/runs/{row["id"]}']=copy.deepcopy(row)
            original=c.request
            def request(endpoint,method='GET',body=None):
                if endpoint.startswith(CAT+'&per_page=100&page='):
                    page=int(endpoint.rsplit('=',1)[1]);return {'workflow_runs':first if capped or page==1 else [active]}
                return original(endpoint,method,body)
            c.request=request;pages=c.pages
            c.pages=lambda endpoint,**kwargs:GitHubClient.pages(c,endpoint,**kwargs) if endpoint==CAT else pages(endpoint,**kwargs)
            if capped:
                with self.assertRaises(GitHubError):self.see(c,p)
            else:self.assertEqual(self.see(c,p)['ci_state'],'pending')
    def test_static_only_metadata_success_is_never_meaningful_green(self):
        c,p=setup_metadata();p['live_required_policy']=[]
        c.page_responses[CHECKS]=c.page_responses[CHECKS][1:]
        self.assertEqual(self.see(c,p)['ci_state'],'unknown')
    def test_catalogue_and_direct_prsource_must_agree(self):
        c,p=setup_metadata();c.page_responses[CAT][0]['pull_requests'][0]['base']['sha']=NEW
        self.assertEqual(self.see(c,p)['ci_state'],'unknown')
        c,p=setup_metadata();c.page_responses[CAT][0]['head_branch']='other'
        self.assertEqual(self.see(c,p)['ci_state'],'unknown')
    def test_parser_disarmed_and_exact_reviewed_enrollment(self):
        self.assertEqual(config(),config(optional_cancelled_metadata={}))
        for fields in [dict(event='pull_request_target'),dict(version=2),dict(workflow_blob_sha=''),dict(app_id=1),dict(path='.github/workflows/*.yml')]:
            with self.subTest(fields=fields),self.assertRaises(repair.RepairError):config(optional_cancelled_metadata={REPO:[dict(RULE,**fields)]})
        with self.assertRaises(repair.RepairError):config(optional_cancelled_metadata={REPO:[RULE,RULE]})
        with self.assertRaises(repair.RepairError):config(optional_cancelled_metadata={'*':[RULE]})
        with self.assertRaises(repair.RepairError):repair.validate_config(dict(owners=['owner'], optional_cancelled_metadata={REPO:[RULE]},trusted_workflows={'*':['.github/workflows/*']}))

class EpisodeTests(unittest.TestCase):
    setUp = MetadataTests.setUp
    def test_worker_and_prepublication_catalogue_drift_no_post(self):
        for phase in ['worker','publication']:
            with self.subTest(phase=phase),tempfile.TemporaryDirectory() as temp:
                c,p=setup_metadata();api=repair.GitHubRepair(c,p);dispatch=Dispatch();store=repair.RepairStore(Path(temp)/'state')
                try:
                    with patch.object(api,'inventory',return_value=[REPO]):repair.reconcile(api,store,dispatch,p,1000)
                    task=dispatch.tasks[0];dispatch.complete(task);original=api.observe;calls=[0]
                    def observe(*args):
                        calls[0]+=1
                        if calls[0]==(1 if phase=='worker' else 2):
                            active=copy.deepcopy(c.page_responses[CAT][-1]);active.update(id=130,status='queued',conclusion=None);c.page_responses[CAT].append(active);c.responses[PREFIX+'/actions/runs/130']=copy.deepcopy(active)
                        return original(*args)
                    with patch.object(api,'inventory',return_value=[REPO]),patch.object(api,'observe',observe):repair.reconcile(api,store,dispatch,p,1120)
                    self.assertEqual(store.get(REPO,1)['reason'],'optional_metadata_changed');self.assertEqual(dispatch.retired,[task['task_id']]);self.assertFalse(any(x[1]=='POST' for x in c.calls))
                finally:store.close()
    def test_publish_final_boundary_refuses_changed_catalogue(self):
        c,p=setup_metadata();api=repair.GitHubRepair(c,p);s=api.observe(REPO,1)
        c.responses['user']={'login':'4alvit'};c.responses[PREFIX+'/commits/'+HEAD]={'sha':HEAD,'commit':{'tree':{'sha':TARGET}}};c.responses[PREFIX+'/git/trees/'+TARGET+'?recursive=1']={'truncated':False,'tree':[]}
        active=copy.deepcopy(c.page_responses[CAT][-1]);active.update(id=130,status='queued',conclusion=None);c.page_responses[CAT].append(active);c.responses[PREFIX+'/actions/runs/130']=copy.deepcopy(active)
        with self.assertRaises(repair.RepairError):api.publish(REPO,1,HEAD,changes(),'Fix checks',expected_target=TARGET,expected_optional_metadata_fingerprint=s['optional_cancelled_metadata_fingerprint'])
        self.assertFalse(any(x[1]=='POST' for x in c.calls))
