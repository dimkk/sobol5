import copy
import json
import unittest
from pathlib import Path

from review_transfer_s22 import mismatched_receipt, terminal_runner


class TransferReceipt(unittest.TestCase):
    def setUp(self):
        contracts = Path(__file__).resolve().parents[1]/'contracts/fixtures'
        def vector(name,op,field):
            rows = json.loads((contracts/name).read_bytes())
            return next(row['payload'][field] for row in rows if row['name'] == op)
        before = vector('responses.valid.json','state.restore','output')
        request = vector('requests.valid.json','state.restore','input')
        self.bundle = 'a'*64
        request['args']['name'] = 'Recovered 9001'
        request['args']['manifestRef']['id'] = 'manifest-'+self.bundle
        self.restore = {'request':request,'response':before,'durableReceipt':copy.deepcopy(before),
                        'auditChannel':before['audit']['channel'],'actorRef':before['audit']['actorRef']}
        after = vector('responses.valid.json','operation.get','output')
        after['data']['receipt'] = copy.deepcopy(before)
        after['readPoint']['commitSeq'] = before['commitSeq']+2
        query = {'scope':copy.deepcopy(request['scope']),'args':{'requestId':request['requestId']},
                 'readPoint':{'mode':'at','branchId':request['scope']['branchId'],'commitSeq':after['readPoint']['commitSeq']}}
        self.lookup = {'request':query,'response':after}

    def test_only_a_different_actual_receipt_is_a_counterexample(self):
        self.assertIsNone(mismatched_receipt('api',self.restore,self.lookup,self.bundle))
        self.lookup['response']['data']['receipt']['intentDigest'] = 'sha256:'+'1'*64
        finding = mismatched_receipt('api',self.restore,self.lookup,self.bundle)
        self.assertNotEqual(finding['acknowledgedReceiptSha256'],finding['returnedReceiptSha256'])
        self.assertNotIn('receipt',finding)

    def test_wrong_native_inputs_or_unverified_surface_do_not_count(self):
        for modify in (
            lambda s,q:q['request']['args'].update(requestId='another'),
            lambda s,q:q['request']['scope'].update(branchId='another'),
            lambda s,q:q['request']['readPoint'].update(commitSeq=s['response']['commitSeq']-1),
            lambda s,q:q['response']['readPoint'].update(commitSeq=1),
            lambda s,q:q['response']['coverage'].update(stateCoverage='partial'),
            lambda s,q:s['durableReceipt'].update(status='refused'),
            lambda s,q:s['request']['args'].update(expectedManifestDigest='sha256:'+'b'*64),
            lambda s,q:s.update(auditChannel='mcp'),
        ):
            s,q = copy.deepcopy(self.restore),copy.deepcopy(self.lookup)
            q['response']['data']['receipt']['intentDigest'] = 'sha256:'+'1'*64
            modify(s,q)
            with self.assertRaises((ValueError,AssertionError)):
                mismatched_receipt('api',s,q,self.bundle)
        with self.assertRaises(KeyError):
            mismatched_receipt('office',self.restore,self.lookup,self.bundle)

    def test_runner_is_bound_to_attempt_and_source(self):
        runner = dict(jobId=1,jobName='physical-installation (receiver, api)',runnerId=4,runnerName='linux-4')
        job = dict(id=1,name=runner['jobName'],status='completed',run_id=2,run_attempt=1,
                   head_sha='1'*40,runner_id=4,runner_name='linux-4',conclusion='failure')
        self.assertEqual(terminal_runner([job],runner,'1'*40,2,1)['id'],1)
        for modify in ({'head_sha':'2'*40},{'run_attempt':2},{'runner_name':'linux-5'},{'run_id':3}):
            with self.assertRaises((ValueError,AssertionError)):
                terminal_runner([{**job,**modify}],runner,'1'*40,2,1)


if __name__ == '__main__':
    unittest.main()
