import io
import unittest
from unittest.mock import patch,MagicMock
from hapa_overwind import turn_ledger_projection as p


class ProjectionTests(unittest.TestCase):
    def document(self):
        return p.documents([{'reference':'HTLS1/semantic:'+'a'*32+'/LB0000001','receipt_id':'receipt:fixture',
            'record':{'kind':'libraries','name':'Archive','summary':'Proposed index'}}])[0]

    def test_dry_run_no_owner_or_cache_calls(self):
        with patch.object(p,'execute') as db,patch.object(p,'http') as http:
            self.assertEqual(p.project('semantic:'+'a'*32)['mode'],'dry_run');db.assert_not_called();http.assert_not_called()

    def test_exact_projection_readbacks_and_receipts(self):
        doc=self.document();connection=MagicMock();stream=io.BytesIO(b'+OK\r\n'+p.command([p.canonical(doc)]))
        connection.__enter__.return_value.makefile.return_value=stream
        with patch.object(p,'http',side_effect=[{'docs':[{'found':False}]},{'errors':False,'items':[{}]},{'docs':[{'found':True,'_source':doc}]}]),patch.object(p.socket,'create_connection',return_value=connection):
            self.assertEqual(p.project_batch([doc]),{'elasticsearch_verified':1,'redis_verified':1})
        self.assertEqual(doc['receipt_id'],'receipt:fixture')

    def test_failed_search_projection_never_claims_hot_success(self):
        doc=self.document()
        for responses in [[{'docs':[]},{'errors':True,'items':[{}]}],[{'docs':[]},{'errors':False,'items':[{}]},{'docs':[{'found':False}]}]]:
            with patch.object(p,'http',side_effect=responses),patch.object(p.socket,'create_connection') as redis:
                with self.assertRaises(ValueError):p.project_batch([doc])
                redis.assert_not_called()

    def test_unchanged_search_document_refreshes_hot_cache_without_write(self):
        doc=self.document();connection=MagicMock()
        connection.__enter__.return_value.makefile.return_value=io.BytesIO(b'+OK\r\n'+p.command([p.canonical(doc)]))
        with patch.object(p,'http',return_value={'docs':[{'found':True,'_source':doc}]}) as http,patch.object(p.socket,'create_connection',return_value=connection):
            p.project_batch([doc])
            self.assertEqual(http.call_count,1);self.assertTrue(http.call_args.args[1].endswith('/_mget'))

    def test_resp_bounds_and_cache_miss(self):
        self.assertIsNone(p.response(io.BytesIO(b'$-1\r\n')))
        for raw in [b'$2000001\r\n',b'*101\r\n',b'-ERR refused\r\n',b'$4\r\nhi\r\n']:
            with self.assertRaises(ValueError):p.response(io.BytesIO(raw))
