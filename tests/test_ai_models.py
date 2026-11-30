"""CLI catalog protocol fixtures; no account or model inference is used."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from framework.python.presentation_ai_models import read_cli_models, normalize_models
from framework.python.presentation_ai_providers import PresentationAiProviders


FIXTURE = '''import json,sys,time
mode=sys.argv[1]
def emit(value):print(json.dumps(value),flush=True)
for line in sys.stdin:
 message=json.loads(line)
 if mode=='timeout':time.sleep(10)
 if mode=='claude':
  assert message['request']=={'subtype':'initialize'}
  emit({'type':'control_response','response':{'subtype':'success','request_id':'models','response':{'account':{'token':'PRIVATE'},'models':[{'value':'sonnet','displayName':'Sonnet'},{'value':'opus','displayName':'Opus'}]}}})
  continue
 assert message.get('method') in ('initialize','initialized','model/list')
 if message['method']=='initialized':continue
 if message['method']=='initialize':emit({'id':message['id'],'result':{}});continue
 emit({'method':'notification','params':{'private':'PRIVATE'}})
 if mode=='error':emit({'id':message['id'],'error':{'message':'PRIVATE'}});continue
 cursor=message['params'].get('cursor')
 rows=[{'id':'first','model':'first','displayName':'First','isDefault':True},{'id':'hidden','hidden':True}] if not cursor else [{'model':'second','displayName':'Second'},{'model':'first'}]
 emit({'id':message['id'],'result':{'data':rows,'nextCursor':'page2' if not cursor or mode=='loop' else None}})
'''


class CliModelCatalogTest(unittest.TestCase):
    def run_catalog(self, mode, tool='codex', timeout=2):
        with tempfile.TemporaryDirectory() as folder:
            fixture=Path(folder)/'cli.py';fixture.write_text(FIXTURE)
            popen=subprocess.Popen;created=[]
            def launch(command, **kwargs):
                self.assertNotIn('shell',kwargs)
                self.assertNotIn('exec',command)
                process=popen([sys.executable,str(fixture),mode],**kwargs);created.append(process);return process
            try:
                with patch('framework.python.presentation_ai_models.subprocess.Popen',side_effect=launch):
                    return read_cli_models(tool,'fixture',folder,os.environ.copy(),timeout=timeout)
            finally:
                self.assertTrue(created)
                self.assertTrue(all(p.poll() is not None for p in created))

    def test_codex_pages_notifications_hidden_and_duplicate_models(self):
        result=self.run_catalog('codex')
        self.assertEqual([m['id'] for m in result['models']],['first','second'])
        self.assertTrue(result['models'][0]['isDefault'])
        self.assertNotIn('PRIVATE',json.dumps(result))

    def test_claude_initialization_returns_only_model_fields(self):
        result=self.run_catalog('claude','claude')
        self.assertEqual([m['id'] for m in result['models']],['sonnet','opus'])
        self.assertNotIn('PRIVATE',json.dumps(result));self.assertNotIn('account',json.dumps(result))

    def test_failure_timeout_and_repeated_cursor_stop_the_child(self):
        for mode in ('error','timeout','loop'):
            with self.subTest(mode=mode),self.assertRaises(RuntimeError) as caught:
                self.run_catalog(mode,timeout=.15)
            self.assertNotIn('PRIVATE',str(caught.exception))

    def test_normalization_and_provider_validation(self):
        self.assertEqual(normalize_models([None,{'model':'-option'},{'model':'bad\nvalue'},{'model':'safe','displayName':42}], 'codex'),[{'id':'safe','label':'safe','isDefault':False}])
        with tempfile.TemporaryDirectory() as folder:
            for tool in ('sh',None,[]):
                with self.assertRaises(ValueError):PresentationAiProviders(folder).models(tool)
            with patch('framework.python.presentation_ai_providers.shutil.which',return_value=None),self.assertRaises(ValueError):PresentationAiProviders(folder).models('codex')


if __name__=='__main__':unittest.main()
