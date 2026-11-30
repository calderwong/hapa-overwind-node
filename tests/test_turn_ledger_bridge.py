import copy
import unittest
from unittest.mock import patch
from hapa_overwind import turn_ledger_bridge as bridge


class LedgerBridgeTests(unittest.TestCase):
    def packet(self):
        return {'schema':bridge.SCHEMA,'origin':bridge.ORIGIN,'sequence':1,'records':[{
            'reference':'HTLS1/semantic:'+'a'*32+'/LB0000001','kind':'libraries','name':'Archive','summary':'Unreviewed index',
            'members':[],'evidence_results':[],'attribution':{'actor_ref':'agent:test','agent_ref':'agent:test','model_ref':'none',
            'harness_ref':'test','avatar_ref':None,'reading_edition':'reading:'+'b'*32,'review_state':'unreviewed_proposal'}}]}

    def test_dry_run_no_subprocess_and_strict_fields(self):
        packet=self.packet()
        with patch.object(bridge,'execute') as execute:
            self.assertFalse(bridge.ingest(packet)['durable']);execute.assert_not_called()
        for change in [lambda p:p.update(sequence=True),lambda p:p.update(origin='other'),lambda p:p['records'][0].update(raw_text='private'),
                       lambda p:p['records'][0]['attribution'].update(review_state='accepted'),lambda p:p['records'][0].update(members=['file:///private'])]:
            bad=copy.deepcopy(packet);change(bad)
            with self.assertRaises(ValueError):bridge.validate(bad)

    def test_bounded_stdin_process_and_fail_closed_receipt(self):
        from types import SimpleNamespace
        with patch.object(bridge.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='{"ok":true}\n')) as run:
            self.assertTrue(bridge.execute('SELECT 1')['ok'])
            self.assertEqual(run.call_args.kwargs['timeout'],30)
            self.assertEqual(run.call_args.kwargs['input'],'SELECT 1')
            self.assertNotIn('SELECT 1',run.call_args.args[0])
        with patch.object(bridge.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout='{"ok":true}\n')):
            with self.assertRaises(RuntimeError):bridge.execute('COMMIT failed')
