"""Synthetic OpenAI-compatible provider and disposable portable installations."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zipfile import ZipFile
import base64, io, json, os, sys, threading, subprocess, time
from PIL import Image
from pathlib import Path
import single_user as s
import dual_package as d

key='fake-local-model-key-812'
calls=[]
image_calls=[]
class MockProvider(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,code,value):
        data=json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        auth=self.headers.get('Authorization')
        if self.path=='/none/v1/models' and not auth:
            return self.reply(404,{})
        if self.path=='/free/v1/models' and not auth:
            return self.reply(200,dict(data=[{'id':'local-chat'}]))
        if self.path!='/v1/models' or auth!='Bearer '+key:
            return self.reply(401,{'error':'DO NOT ECHO '+key})
        self.reply(200,dict(data=[{'id':n} for n in ['chat-a','chat-b','chat-a','vendor/chat-c','实验模型-四','']]))
    def do_POST(self):
        req=json.loads(self.rfile.read(int(self.headers['content-length'])))
        if self.path!='/v1/chat/completions' or self.headers.get('Authorization')!='Bearer '+key:
            return self.reply(401,{})
        if req.get('stream'):
            parts=req['messages'][-1]['content']
            images=[m['image_url']['url'] for m in parts if m['type']=='image_url']
            text=[m['text'] for m in parts if m['type']=='text']
            if len(images)!=1 or not images[0].startswith('data:image/') or text!=['color?']:
                return self.reply(400,{'error':'Expected a text plus image request'})
            image=Image.open(io.BytesIO(base64.b64decode(images[0].split(',',1)[1]))).convert('RGB')
            if image.size!=(96,96) or image.getpixel((48,48))!=(17,102,221):
                return self.reply(400,{'error':'Unexpected test image'})
            image_calls.append(req['model'])
            data=dict(id='probe',object='chat.completion.chunk',model=req['model'],created=1700000000,
                      choices=[dict(index=0,delta=dict(role='assistant',content='blue'),finish_reason='stop')])
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            self.wfile.write(('data: '+json.dumps(data)+'\n\ndata: [DONE]\n\n').encode())
            return
        calls.append(req['model'])
        self.reply(200,dict(id='test',object='chat.completion',model=req['model'],created=1700000000,
                            choices=[dict(index=0,message=dict(role='assistant',content='ok'),finish_reason='stop')],
                            usage=dict(prompt_tokens=1,completion_tokens=1,total_tokens=2)))

def check_api(provider):
    def discover(base,token=''):
        return s.call('/models/discover',headers=s.headers,json=dict(base_url=base,api_key=token))
    assert not discover(provider+'/v1')['success']
    denied=discover(provider+'/v1','invalid-local-test')
    assert '鉴权' in denied['message'] and key not in str(denied)
    assert discover(provider+'/v1',key)['data']==['chat-a','chat-b','vendor/chat-c','实验模型-四']
    assert discover(provider+'/free/v1')['data']==['local-chat']
    assert '手动' in discover(provider+'/none/v1')['message']
    assert not discover('http://api.openai.com/v1')['success']
    print('Provider discovery OK, local auth, optional key, clean errors, deduplication, HTTP policy',flush=True)
    if '--public' in sys.argv:
        # Public catalogue, anonymous GET only. No user credentials or prompts.
        public=discover('https://openrouter.ai/api/v1')
        if public['success']:
            print('Public HTTPS catalogue OK:',len(public['data']),'models',flush=True)
        else:
            print('Public catalogue result:',public.get('message'),flush=True)
            auth=discover('https://api.openai.com/v1')
            print('OpenAI public endpoint, no key:',auth.get('message'),flush=True)
            assert '鉴权' in auth.get('message','')

def check_saved(provider):
    models=[m for m in s.call('/models')['data'] if m['type']=='KnowledgeQA']
    assert len(models)==6 and {m['name'] for m in models}=={'chat-a','chat-b','vendor/chat-c','manual-x','local-chat','实验模型-四'},[m['name'] for m in models]
    for m in models:
        assert m['parameters']['supports_vision']==(m['name']!='实验模型-四'),m['name']
    assert key not in str(models)
    model=next(m for m in models if m['name']=='chat-a')
    assert model['parameters']['base_url']==provider+'/v1'
    res=s.call('/initialization/remote/check',json=dict(modelName=model['name'],modelId=model['id'],baseUrl=provider+'/v1',provider='generic'))
    assert res['data']['available'],res
    assert calls[-1]=='chat-a'
    image=io.BytesIO()
    Image.new('RGB',(96,96),(17,102,221)).save(image,format='PNG')
    before=len(image_calls)
    result=s.call('/models/'+model['id']+'/debug',data={'input':'color?'},files={'file':('probe.png',image.getvalue(),'image/png')})['data']
    assert result['ok'] and result['raw_response']['content']=='blue',result.get('error')
    assert image_calls[before:]==['chat-a']
    print('Synthetic image, prompt, and streaming reply verified',flush=True)
    print('Stored key and chat request OK, built-in model list preserved',flush=True)
    d.models()

def main():
    d.check_free()
    d.stage()
    print('Staged',flush=True)
    with ThreadingHTTPServer(('127.0.0.1',0),MockProvider) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        provider='http://127.0.0.1:'+str(server.server_port)
        with s.running():
            uid=s.signin()
            d.check_tray()
            if '--brand-ui' in sys.argv:
                s.web()
                subprocess.run(['node.exe','tests/grandchive.cjs',s.origin,str(s.test)],check=True,timeout=160)
            check_api(provider)
            subprocess.run(['node.exe','tests/portable_models.cjs',s.origin,provider,str(s.test)],check=True,timeout=160)
            assert calls==['chat-a'],calls
            check_saved(provider)
        d.check_free()
        with s.running():
            assert uid==s.signin()
            check_saved(provider)
            if '--public' in sys.argv:
                remote='https://openrouter.ai/api/v1'
                created=s.call('/models',json=dict(name='openai/gpt-4o-mini',type='KnowledgeQA',source='remote',
                         parameters=dict(base_url=remote,provider='generic')))['data']
                assert created['parameters']['base_url']==remote and created['id']
                print('Public model configuration saved without calling a paid model')
        server.shutdown()
    d.check_free()
    for f in (s.root/'logs').glob('*.log'):
        assert key.encode() not in f.read_bytes(),f.name
    print('PASS: chat models, single + batch, no duplicate saved, reload, no test key in logs')
if __name__=='__main__':main()
