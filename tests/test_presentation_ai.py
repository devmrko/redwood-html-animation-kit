import copy
import base64
import struct
import zlib
import io
import zipfile
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from framework.python.presentation_ai import PresentationAiWorkspace,RevisionConflict
from framework.python.presentation_ai_markup import validate_page
from framework.python.presentation_ai_providers import PresentationAiProviders,parse_json,cli_error_message
from framework.python.presentation_export import load_settings

PAGE={'html':'<div class="item" style="display:flex;gap:30px;color:var(--rf-text)"><p>검토 후 보관</p><svg viewBox="0 0 200 100"><rect x="0" y="0" width="100" height="40" fill="var(--rf-accent)"/></svg></div>','duration':8,'effects':[{'selector':'.item','at':.5,'duration':.6,'type':'fade'}]}

def png_fixture(color=(32,80,100)):
 def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
 data=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1280,720,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+bytes(color)*1280)*720))+chunk(b'IEND',b'')
 return 'data:image/png;base64,'+base64.b64encode(data).decode()

class AiWorkspaceTest(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);(self.root/'authoring').mkdir();(self.root/'authoring/SLIDE_PRINCIPLES.md').write_text('사실을 만들지 않는다.')
  self.project=json.loads((ROOT/'examples/presentation-project.json').read_text());self.id=self.project['document']['id'];self.slide=self.project['document']['slides'][2]['id'];self.ws=PresentationAiWorkspace(self.root);self.base=self.ws.ensure(self.project)
 def tearDown(self):self.temp.cleanup()
 def propose(self,**kwargs):
  result={'summary':'제목과 본문 도식 변경','changes':{'title':'검토 후 자료를 보관합니다'},'page':PAGE}|kwargs
  with patch.object(self.ws.providers,'generate',return_value=result):return self.ws.propose(self.id,{'base':self.ws.head(self.id),'slideId':self.slide,'request':'검토 흐름 도식으로 바꿔 주세요.','connection':{'provider':'openai'}})
 def test_proposal_is_not_applied_until_apply_and_restores_as_a_new_commit(self):
  proposal=self.propose();self.assertEqual(self.ws.head(self.id),self.base);self.assertEqual(self.ws.read(self.id)['project'],self.project)
  applied=self.ws.apply(self.id,{'token':proposal['token']});self.assertNotEqual(applied['revision'],self.base)
  current=self.ws.read(self.id);self.assertIn(self.slide,current['pages']);self.assertTrue(current['project']['document']['slides'][2]['authored'])
  restored=self.ws.restore(self.id,{'base':applied['revision'],'revision':self.base});self.assertNotEqual(restored['revision'],self.base);self.assertEqual(self.ws.read(self.id)['project'],self.project);self.assertEqual(len(self.ws.history(self.id)['versions']),3)
  with self.assertRaises(ValueError):self.ws.apply(self.id,{'token':proposal['token']})
 def test_concurrent_or_stale_proposals_and_manual_saves_are_rejected(self):
  a=self.propose();b=self.propose();self.ws.apply(self.id,{'token':a['token']})
  with self.assertRaises(RevisionConflict):self.ws.apply(self.id,{'token':b['token']})
  with self.assertRaises(RevisionConflict):self.ws.update_project(self.project,self.base)
  with self.assertRaises(RevisionConflict):self.ws.ensure(self.project)

 def test_cancelled_and_expired_proposals_do_not_modify_original(self):
  proposal=self.propose();self.assertTrue(self.ws.discard(self.id,{'token':proposal['token']})['discarded'])
  self.assertFalse(self.ws.discard(self.id,{'token':proposal['token']})['discarded'])
  with self.assertRaises(ValueError):self.ws.apply(self.id,{'token':proposal['token']})
  expired=self.propose();self.ws.proposals[expired['token']]['created']-=1801
  with self.assertRaises(ValueError):self.ws.apply(self.id,{'token':expired['token']})
  self.assertEqual(self.ws.head(self.id),self.base);self.assertEqual(self.ws.read(self.id)['project'],self.project)

 def test_unread_external_json_edit_prevents_apply_and_restore(self):
  import os
  source=self.root/'presentation-project.json';source.write_text(json.dumps(self.project));proposal=self.propose()
  edited=copy.deepcopy(self.project);edited['document']['slides'][2]['notes']='외부에서 수정한 대본';source.write_text(json.dumps(edited))
  stamp=(self.ws.repo(self.id)/'snapshot.json').stat().st_mtime_ns+1000000;os.utime(source,ns=(stamp,stamp))
  with self.assertRaises(RevisionConflict):self.ws.apply(self.id,{'token':proposal['token']})
  with self.assertRaises(RevisionConflict):self.ws.restore(self.id,{'base':self.base,'revision':self.base})
  self.assertEqual(json.loads(source.read_text()),edited);self.assertEqual(self.ws.read(self.id)['project'],edited);self.assertEqual(self.ws.read(self.id)['pages'],{})

 def test_external_json_changed_during_generation_is_not_replaced(self):
  import os
  source=self.root/'presentation-project.json';source.write_text(json.dumps(self.project));edited=copy.deepcopy(self.project);edited['document']['title']='생성 도중 변경한 제목'
  def generate(*args):
   source.write_text(json.dumps(edited));stamp=(self.ws.repo(self.id)/'snapshot.json').stat().st_mtime_ns+1000000;os.utime(source,ns=(stamp,stamp))
   return {'summary':'본문 제안','changes':{},'page':PAGE}
  with patch.object(self.ws.providers,'generate',side_effect=generate),self.assertRaises(RevisionConflict):self.ws.propose(self.id,{'base':self.base,'slideId':self.slide,'request':'본문을 표로 변경','connection':{'provider':'openai'}})
  self.assertEqual(self.ws.proposals,{});self.assertEqual(self.ws.read(self.id)['project'],edited)

 def test_preserved_source_timestamp_cannot_bypass_apply_conflict_check(self):
  import os
  source=self.root/'presentation-project.json';source.write_text(json.dumps(self.project));proposal=self.propose()
  edited=copy.deepcopy(self.project);edited['document']['title']='이전 시각을 유지한 외부 변경';source.write_text(json.dumps(edited))
  stamp=(self.ws.repo(self.id)/'snapshot.json').stat().st_mtime_ns-1000000;os.utime(source,ns=(stamp,stamp))
  with self.assertRaises(RevisionConflict):self.ws.apply(self.id,{'token':proposal['token']})
  self.assertEqual(json.loads(source.read_text()),edited);self.assertEqual(self.ws.read(self.id)['project'],edited)

 def test_initial_baseline_does_not_overwrite_a_newer_source_project(self):
  edited=copy.deepcopy(self.project);edited['document']['id']='22222222-2222-4222-8222-222222222222';original=copy.deepcopy(edited);edited['document']['title']='편집 창을 열기 전에 변경한 원본'
  source=self.root/'presentation-project.json';source.write_text(json.dumps(edited))
  with self.assertRaises(RevisionConflict):self.ws.ensure(original)
  self.assertEqual(self.ws.head(edited['document']['id']),'');self.assertEqual(json.loads(source.read_text()),edited)
  self.assertEqual(self.ws.source_project(edited['document']['id']),edited);self.assertTrue(self.ws.ensure(edited))
 def test_restart_recovers_head_and_original_and_does_not_copy_env(self):
  (self.root/'.env').write_text('OPENAI_API_KEY=SECRET')
  proposal=self.propose();self.ws.apply(self.id,{'token':proposal['token']});other=PresentationAiWorkspace(self.root)
  self.assertEqual(other.head(self.id),self.ws.head(self.id));self.assertEqual(other.read(self.id,self.base)['project'],self.project)
  self.assertNotIn('SECRET',json.dumps(other.read(self.id)))
 def test_ai_cannot_modify_other_slides_or_execute_markup(self):
  for changes in ({'id':'evil'},{'layout':'cover'},{'title':''},{'imageId':'missing'}):
   with self.assertRaises(ValueError):self.propose(changes=changes)
  with self.assertRaises(ValueError):self.propose(page={**PAGE,'html':'<script>fetch("/.env")</script>'})
  self.assertEqual(self.ws.head(self.id),self.base)
 def test_invalid_body_gets_one_repair_with_explicit_contract_before_any_save(self):
  invalid={'summary':'표로 변경','changes':{},'page':{**PAGE,'html':'<style>p{color:red}</style><p>본문</p>'}}
  repaired={**PAGE,'html':'<section><table><colgroup><col style="width:30%"><col style="width:70%"></colgroup><tbody><tr class="item"><td>검토</td><td>확인 후 저장</td></tr></tbody></table></section>'}
  with patch.object(self.ws.providers,'generate',side_effect=[invalid,{'summary':'표로 변경','page':repaired,'changes':{}}]) as generate:
   proposal=self.ws.propose(self.id,{'base':self.base,'slideId':self.slide,'request':'표로 변경','connection':{'provider':'openai'}})
   self.assertEqual(generate.call_count,2);self.assertIn('markupContract',generate.call_args.args[2]);self.assertIn('style',generate.call_args.args[2]['validationError'])
   example=generate.call_args.args[2]['outputExample'];validated=validate_page(example['page'],set());self.assertEqual(validated['effects'],example['page']['effects']);self.assertIn('<svg ',validated['html'])
   self.assertEqual(proposal['snapshot']['project'],{**self.project,'document':{**self.project['document'],'slides':[{**s,**({'authored':True} if s['id']==self.slide else {})} for s in self.project['document']['slides']]}})
   self.assertIn('<col ',proposal['snapshot']['pages'][self.slide]['html']);self.assertEqual(self.ws.head(self.id),self.base)
 def test_table_request_cannot_pass_with_only_a_renamed_title(self):
  misleading={'summary':'표로 변경','changes':{'title':'표로 바꿨다는 제목'},'page':None}
  with patch.object(self.ws.providers,'generate',side_effect=[misleading,{**misleading,'page':PAGE}]) as generate:
   proposal=self.ws.propose(self.id,{'base':self.base,'slideId':self.slide,'request':'제목과 노트는 유지하고 본문을 표로 바꿔 주세요.','connection':{'provider':'openai'}})
   self.assertEqual(generate.call_count,2);self.assertTrue(generate.call_args.args[2]['pageRequired'])
   self.assertEqual(proposal['snapshot']['project']['document']['slides'][2]['title'],self.project['document']['slides'][2]['title']);self.assertIn(self.slide,proposal['snapshot']['pages'])
  with patch.object(self.ws.providers,'generate',return_value={'summary':'제목 변경','changes':{'title':'새 제목','notes':'바꾸면 안 되는 노트'},'page':None}):
   proposal=self.ws.propose(self.id,{'base':self.base,'slideId':self.slide,'request':'제목을 바꾸고 발표 노트는 유지해 주세요.','connection':{'provider':'openai'}})
   changed=proposal['snapshot']['project']['document']['slides'][2];self.assertEqual(changed['title'],'새 제목');self.assertEqual(changed['notes'],self.project['document']['slides'][2]['notes'])
 def test_projection_is_portable_for_source_workspace(self):
  (self.root/'presentation-project.json').write_text(json.dumps(self.project));p=self.propose();self.ws.apply(self.id,{'token':p['token']})
  self.assertIn(self.slide,json.loads((self.root/'presentation-ai-pages.json').read_text())['pages'])
  self.assertEqual(json.loads((self.root/'presentation-project.json').read_text())['document']['slides'][2]['title'],'검토 후 자료를 보관합니다')
 def test_imported_ai_pages_are_validated_and_saved_with_the_baseline(self):
  project=copy.deepcopy(self.project);project['document']['id']='abcdef12-1234-4234-8234-123456789abc';project['document']['slides'][2]['authored']=True
  self.ws.ensure(project,initial_pages={self.slide:PAGE});self.assertIn(self.slide,self.ws.read(project['document']['id'])['pages'])
  invalid=copy.deepcopy(project);invalid['document']['id']='abcdef13-1234-4234-8234-123456789abc'
  with self.assertRaises(ValueError):self.ws.ensure(invalid,initial_pages={self.slide:{**PAGE,'html':'<script>fetch("/.env")</script>'}})
  self.assertEqual(self.ws.head(invalid['document']['id']),'')
 def test_external_json_edits_are_captured_on_reload(self):
  source=self.root/'presentation-project.json';source.write_text(json.dumps(self.project));self.ws.project_files(self.ws.read(self.id))
  edited=copy.deepcopy(self.project);edited['document']['slides'][2]['title']='파일에서 수정한 제목';source.write_text(json.dumps(edited))
  self.assertEqual(self.ws.current(self.id)['project'],edited);self.assertNotEqual(self.ws.head(self.id),self.base)
 def test_captures_are_immutable_persist_after_restart_and_do_not_replace_restore_data(self):
  image=png_fixture();other=png_fixture((200,200,200))
  self.assertTrue(self.ws.save_thumbnail(self.id,self.base,self.slide,image)['saved'])
  original=self.ws.thumbnail_path(self.id,self.base,self.slide).read_bytes()
  self.assertFalse(self.ws.save_thumbnail(self.id,self.base,self.slide,other)['saved'])
  self.assertEqual(self.ws.thumbnail_path(self.id,self.base,self.slide).read_bytes(),original)
  self.ws.apply(self.id,{'token':self.propose()['token']});restarted=PresentationAiWorkspace(self.root)
  self.assertEqual(restarted.thumbnail_path(self.id,self.base,self.slide).read_bytes(),original)
  with self.assertRaises(RevisionConflict):self.ws.save_thumbnail(self.id,self.base,'cover',image)
  self.ws.restore(self.id,{'base':self.ws.head(self.id),'revision':self.base})
  self.assertEqual(self.ws.read(self.id)['project'],self.project)
  for revision,slide,value in [(self.base,self.slide,'data:image/png;base64,AAAA'),(self.base,'../escape',image),('f'*40,self.slide,image),(self.base,'missing',image)]:
   with self.assertRaises(ValueError):self.ws.save_thumbnail(self.id,revision,slide,value)
  bad=bytearray(base64.b64decode(image[22:]));bad[20]^=1
  with self.assertRaises(ValueError):self.ws.save_thumbnail(self.id,self.ws.head(self.id),self.slide,'data:image/png;base64,'+base64.b64encode(bad).decode())
 def test_archive_contains_portable_pages_and_omits_history_and_keys(self):
  (self.root/'authoring/page-template.js').write_text((ROOT/'authoring/page-template.js').read_text())
  p=self.propose();self.ws.apply(self.id,{'token':p['token']});(self.root/'.env').write_text('OPENAI_API_KEY=SECRET')
  with patch('framework.python.presentation_offline.create_offline_html',return_value='<!doctype html><title>Offline</title>'),zipfile.ZipFile(io.BytesIO(self.ws.archive(self.id))) as archive:
   self.assertIn(self.slide,json.loads(archive.read('presentation-ai-pages.json'))['pages']);self.assertNotIn('.env',archive.namelist())
   self.assertFalse(any('.git' in name for name in archive.namelist()));self.assertNotIn('SECRET',archive.read('presentation-project.json').decode())

 def test_http_ai_requires_same_origin_and_stale_manual_save_is_rejected(self):
  import functools,http.client,http.server,threading
  from start import PresentationHandler
  from framework.python.presentation_projects import TemporaryPresentationProjects
  class Quiet(PresentationHandler):
   def log_message(self,*args):pass
  server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=str(self.root)));server.ai_workspace=self.ws;server.projects=TemporaryPresentationProjects(self.root/'transfers')
  thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();origin=f'http://127.0.0.1:{server.server_port}'
  def request(method,path,body=None,headers=None):
   c=http.client.HTTPConnection('127.0.0.1',server.server_port);c.request(method,path,json.dumps(body) if body else None,headers or {});r=c.getresponse();data=r.read();result=(r.status,data,dict(r.getheaders()));c.close();return result
  try:
   (self.root/'authored-pages.js').write_text('export const current = true;')
   status,body,headers=request('GET','/authored-pages.js',headers={'If-Modified-Since':'Wed, 01 Jan 2098 00:00:00 GMT'})
   self.assertEqual(status,200);self.assertIn(b'current = true',body);self.assertEqual(headers['Cache-Control'],'no-store')
   path='/api/ai/projects/'+self.id+'/propose';self.assertEqual(request('POST',path,{'request':'x'},{'Origin':'https://other.example'})[0],403)
   with patch.object(self.ws.providers,'models',return_value={'tool':'codex','models':[{'id':'test-model','label':'Test'}],'source':'cli'}) as models:
    self.assertEqual(request('POST','/api/ai/models',{'tool':'codex'},{'Origin':'https://other.example'})[0],403);models.assert_not_called()
    status,body,_=request('POST','/api/ai/models',{'tool':'codex'},{'Origin':origin})
    self.assertEqual(status,200);self.assertEqual(json.loads(body)['models'][0]['id'],'test-model');models.assert_called_once_with('codex')
   capture='/api/ai/projects/'+self.id+'/thumbnail/'+self.base+'/'+self.slide
   self.assertEqual(request('GET',capture)[0],404)
   self.assertEqual(request('POST',capture,{'image':png_fixture()},{'Origin':'https://other.example'})[0],403)
   self.assertEqual(request('POST',capture,{'image':'broken'},{'Origin':origin})[0],400)
   self.assertEqual(request('POST',capture,{'image':png_fixture()},{'Origin':origin})[0],200)
   status,image,headers=request('GET',capture);self.assertEqual(status,200);self.assertEqual(headers['Content-Type'],'image/png');self.assertEqual(image,base64.b64decode(png_fixture()[22:]));self.assertIn('immutable',headers['Cache-Control'])
   status,body,headers=request('GET','/api/projects/'+self.id);self.assertEqual(status,200);self.assertEqual(headers['ETag'],self.base)
   changed=copy.deepcopy(self.project);changed['document']['title']='브라우저에서 변경'
   self.assertEqual(request('POST','/api/projects/'+self.id,changed,{'Origin':origin,'Content-Type':'application/json'})[0],409)
   self.assertEqual(request('POST','/api/projects/'+self.id,changed,{'Origin':origin,'Content-Type':'application/json','If-Match':self.base})[0],200)
   self.assertEqual(self.ws.read(self.id)['project']['document']['title'],'브라우저에서 변경')
   self.assertEqual(request('GET','/.presentation-ai/'+self.id+'/snapshot.json')[0],403)
  finally:server.shutdown();server.server_close();thread.join()

 def test_git_failure_keeps_committed_state(self):
  p=self.propose();original=self.ws.git
  def fail(pid,*args,**kw):
   if args[0]=='commit':raise RuntimeError('write failed')
   return original(pid,*args,**kw)
  with patch.object(self.ws,'git',side_effect=fail):
   with self.assertRaises(RuntimeError):self.ws.apply(self.id,{'token':p['token']})
  self.assertEqual(self.ws.head(self.id),self.base);self.assertEqual(self.ws.read(self.id)['project'],self.project)

class AiMarkupTest(unittest.TestCase):
 def test_chart_arcs_and_local_arrow_markers_are_supported_without_external_refs(self):
  html='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1400 560"><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 Z" fill="var(--rf-accent)"></path></marker></defs><circle class="item" cx="200" cy="200" r="90" pathLength="100" fill="none" stroke="var(--rf-accent)" stroke-width="30" stroke-dasharray="50 50" stroke-dashoffset="0"></circle><line x1="0" y1="0" x2="100" y2="0" marker-end="url(#arrow)"></line></svg>'
  page=validate_page({**PAGE,'html':html},set());self.assertIn('stroke-dasharray="50 50"',page['html']);self.assertIn('marker-end="url(#arrow)"',page['html'])
  for bad in [html.replace('http://www.w3.org/2000/svg','https://example.com'),html.replace('url(#arrow)','url(https://example.com/a.svg#arrow)')]:
   with self.assertRaises(ValueError):validate_page({**PAGE,'html':bad},set())
 def test_server_and_portable_renderer_preserve_the_same_tags(self):
  import re
  from framework.python.presentation_ai_markup import TAGS
  source=(ROOT/'framework/src/presentation-ai-page.ts').read_text()
  expression=re.search(r'if\(!/\^\(([^)]+)\)\$/',source).group(1)
  self.assertEqual(set(expression.split('|')),TAGS)
 def test_effects_must_reference_existing_elements(self):
  with self.assertRaisesRegex(ValueError,'효과 대상이 없습니다'):
   validate_page({**PAGE,'effects':[{'selector':'.missing','at':0,'duration':1,'type':'fade'}]},set())

 def test_tables_svg_photos_and_motion_are_validated(self):
  self.assertIn('<svg',validate_page(PAGE,set())['html'])
  self.assertNotIn('font-family',validate_page({**PAGE,'html':'<p class="item" style="font-family:Arial;font-size:28px">본문</p>'},set())['html'])
  value=validate_page({**PAGE,'html':'<table class="item"><tr><td>성공</td></tr></table><img data-asset-id="photo" alt="증거">'},{'photo'});self.assertIn('data-asset-id',value['html'])

 def test_table_component_options_and_legacy_statuses_are_bounded(self):
  for attribute in ('data-status','data-tone'):
   html=f'<table class="rf-comparison-table rf-comparison-table--compact" data-density="compact"><tbody><tr><td {attribute}="limited">△ 조건부</td></tr></tbody></table>'
   self.assertIn(f'{attribute}="limited"',validate_page({'html':html,'duration':8,'effects':[]},set())['html'])
  for html in ['<table data-density="tiny"></table>','<div data-density="compact"></div>','<td data-status="unknown">x</td>','<svg data-tone="success"></svg>']:
   with self.subTest(html=html),self.assertRaises(ValueError):validate_page({'html':html,'duration':8,'effects':[]},set())
 def test_script_css_network_event_handlers_and_broken_timeline_rejected(self):
  for html in ['<img src="https://example.com/a.png">','<p onclick="alert(1)">x</p>','<iframe></iframe>','<p style="background:url(https://example.com)">x</p>','<p style="position:fixed">x</p>','<svg><foreignObject>x</foreignObject></svg>','<p><div>x</p></div>']:
   with self.subTest(html=html),self.assertRaises(ValueError):validate_page({**PAGE,'html':html},set())
  with self.assertRaises(ValueError):validate_page({**PAGE,'effects':[{'selector':'body','at':0,'duration':9,'type':'fade'}]},set())

class ProvidersTest(unittest.TestCase):
 def test_cli_errors_are_classified_without_returning_private_diagnostics(self):
  for diagnostic,expected in [('Not logged in. Please run login','인증'),('The requested model example does not exist','모델'),('not_found_error: model: example','모델'),('credit balance is too low','한도'),('Connection refused','연결'),('403 Forbidden','권한'),('unrecognized failure','실패')]:
   with self.subTest(diagnostic=diagnostic):
    message=cli_error_message('',diagnostic+' secret-token-example account@example.invalid')
    self.assertIn(expected,message);self.assertNotIn('secret-token-example',message);self.assertNotIn('account@',message)
 def test_http_payment_and_limit_errors_hide_remote_bodies(self):
  import urllib.error
  from framework.python.presentation_export import request_presentation_json
  for code,expected in [(401,'인증'),(402,'크레딧'),(403,'권한'),(404,'모델'),(429,'한도'),(503,'제공자 상태')]:
   error=urllib.error.HTTPError('https://example.invalid',code,'private diagnostic',{},io.BytesIO(b'secret-token-example'))
   with patch('framework.python.presentation_export.urllib.request.urlopen',side_effect=error),self.assertRaises(RuntimeError) as caught:
    request_presentation_json({'key':'secret-key-example','base_url':'https://example.invalid/v1','model':'example'},'system',{})
   self.assertIn(expected,str(caught.exception));self.assertIn(str(code),str(caught.exception));self.assertNotIn('secret',str(caught.exception))
 def test_existing_openai_env_config_is_reused_without_returning_key(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'.env').write_text('OPENAI_API_KEY=secret\nOPENAI_MODEL=cheap\n');provider=PresentationAiProviders(root)
   with patch.dict('os.environ',{},clear=True),patch('framework.python.presentation_ai_providers.shutil.which',return_value=None):
    caps=provider.capabilities();self.assertTrue(caps['openai']['available']);self.assertNotIn('secret',json.dumps(caps))
    with patch('framework.python.presentation_ai_providers.request_presentation_json',return_value={'ok':True}) as call:
     self.assertEqual(provider.generate({'provider':'openai','model':'other'},'system',{}),{'ok':True});self.assertEqual(call.call_args.args[0]['model'],'other')
 def test_cli_uses_empty_folder_stdin_and_no_shell(self):
  with tempfile.TemporaryDirectory() as folder:
   provider=PresentationAiProviders(folder)
   def run(command,**kwargs):
    self.assertNotEqual(Path(kwargs['cwd']),Path(folder));self.assertIn('instruction',kwargs['input'])
    if 'exec' in command:
     self.assertIn('read-only',command);Path(command[command.index('--output-last-message')+1]).write_text('{"ok":true}');return ''
    self.assertIn('--tools',command);self.assertEqual(command[command.index('--tools')+1],'');return '{"result":"{\\"ok\\":true}"}'
   with patch('framework.python.presentation_ai_providers.shutil.which',side_effect=lambda n:'/bin/'+n),patch('framework.python.presentation_ai_providers.cli_run',side_effect=run):
    for tool in ('codex','claude'):self.assertEqual(provider.generate({'provider':'cli','tool':tool},'instruction',{}),{'ok':True})
 def test_oci_generic_and_cohere_payload_and_region_model_profile(self):
  with tempfile.TemporaryDirectory() as folder:
   provider=PresentationAiProviders(folder)
   def run(command,**kwargs):
    self.assertEqual(command[command.index('--region')+1],'us-chicago-1');self.assertEqual(command[command.index('--profile')+1],'DEFAULT')
    data=json.loads(Path(command[command.index('--from-json')+1][7:]).read_text());self.assertEqual(data['servingMode']['modelId'],'test-model')
    if data['chatRequest']['apiFormat']=='COHERE':response={'text':'{"ok":true}'}
    else:response={'choices':[{'message':{'content':[{'type':'TEXT','text':'{"ok":true}'}]}}]}
    return json.dumps({'data':{'chat-response':response}})
   with patch('framework.python.presentation_ai_providers.shutil.which',return_value='/bin/oci'),patch('framework.python.presentation_ai_providers.cli_run',side_effect=run):
    for api in ('GENERIC','COHERE'):self.assertEqual(provider.generate({'provider':'oci','model':'test-model','region':'us-chicago-1','compartment':'ocid1.compartment.oc1..example','apiFormat':api},'system',{}),{'ok':True})
   with self.assertRaises(ValueError):provider.generate({'provider':'cli','tool':'sh'},'',{})
 def test_oci_name_resolution_is_exact_unique_and_env_defaults_are_used(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'.env').write_text('OCI_AI_REGION=seoul\nOCI_AI_MODEL=test-model\nOCI_AI_COMPARTMENT_NAME=Demo\nOCI_AI_API_FORMAT=COHERE\n')
   provider=PresentationAiProviders(root)
   def run(command,**kwargs):
    self.assertEqual(command[command.index('--region')+1],'ap-seoul-1')
    if 'iam' in command:return json.dumps({'data':[{'name':'Demo','id':'ocid1.compartment.oc1..example','lifecycle-state':'ACTIVE'}]})
    payload=json.loads(Path(command[command.index('--from-json')+1][7:]).read_text());self.assertEqual(payload['compartmentId'],'ocid1.compartment.oc1..example');self.assertEqual(payload['chatRequest']['apiFormat'],'COHERE')
    return json.dumps({'data':{'chat-response':{'text':'{"ok":true}'}}})
   with patch('framework.python.presentation_ai_providers.shutil.which',return_value='/bin/oci'),patch('framework.python.presentation_ai_providers.cli_run',side_effect=run):
    self.assertEqual(provider.generate({'provider':'oci'},'system',{}),{'ok':True})
   for names in ([],['demo'],['Demo','Demo']):
    rows=[{'name':n,'id':'ocid1.compartment.oc1..example','lifecycle-state':'ACTIVE'} for n in names]
    with patch('framework.python.presentation_ai_providers.cli_run',return_value=json.dumps({'data':rows})),self.assertRaises(ValueError):
     provider.resolve_oci_compartment('/bin/oci','Demo','ap-seoul-1','DEFAULT','config',folder)
 def test_malformed_json_and_model_rejected(self):
  for value in ['not-json','[]','```json\n{broken}\n```']:
   with self.assertRaises(RuntimeError):parse_json(value)
  with self.assertRaises(ValueError):PresentationAiProviders(ROOT).generate({'provider':'openai','model':123},'',{})

if __name__=='__main__':unittest.main()
