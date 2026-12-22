"""Desktop host. The local endpoint uses an ephemeral path and a single origin."""
import http.server, urllib.parse, socket, sys, mimetypes, tempfile, time, threading, json, secrets, shutil, os, re
from pathlib import Path
from engine import Engine, DATA, ROOT, safe, require
from branding import DISPLAY_NAME
import storage
HOME_PAGE=(ROOT/'ui/index.html').read_text(encoding='utf-8').replace('{{PRODUCT}}',DISPLAY_NAME).encode('utf-8')
def discard_upload(folder,path):
 # Only remove the single temporary file created by this server.
 try:
  if path.parent==folder and folder.name.startswith('drop-') and folder.resolve()==folder:
   path.unlink(missing_ok=True)
   folder.rmdir()
 except OSError:
  pass


class LocalServer(http.server.ThreadingHTTPServer):
 # Chromium opens six local asset connections together. Windows can refuse
 # the last script when the default five-slot listen queue fills on startup.
 request_queue_size=64

class Http(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def reply(self,obj,status=200,mime='application/json; charset=utf-8'):
  if isinstance(obj,Path):
   payload=obj;size=obj.stat().st_size
  elif isinstance(obj,bytes):
   payload=obj;size=len(obj)
  else:
   payload=json.dumps(obj,ensure_ascii=False,allow_nan=False).encode('utf8')
   size=len(payload)
  self.send_response(status)
  self.send_header('Content-Type',mime)
  self.send_header('Content-Length',str(size))
  self.send_header('Cache-Control','no-store')
  self.send_header('X-Content-Type-Options','nosniff')
  self.send_header('Referrer-Policy','no-referrer')
  self.send_header('Content-Security-Policy',"default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
  self.end_headers()
  if isinstance(payload,Path):
   with payload.open('rb') as inp:shutil.copyfileobj(inp,self.wfile)
  else:self.wfile.write(payload)
 def do_POST(self):self.dispatch(True)
 def do_GET(self):self.dispatch(False)
 def dispatch(self,post):
  try:
   url=urllib.parse.urlsplit(self.path)
   require(url.path.startswith(prefix) and self.headers.get('Host')==host and self.headers.get('Origin',origin)==origin,'无效请求')
   route=url.path[len(prefix):]
   if post:
    size=int(self.headers.get('Content-Length','0'))
    if route=='api/wizard':
     require(0<size<=1024 and self.headers.get_content_type()=='application/json' and app.wizard,'无效向导请求')
     data=json.loads(self.rfile.read(size))
     require(isinstance(data,dict),'无效向导步骤')
     return self.reply(app.wizard.progress(data))
    if route=='api/update':
     require(0<size<=2048 and self.headers.get_content_type()=='application/json','无效更新请求')
     import pbs_update
     return self.reply(pbs_update.request(json.loads(self.rfile.read(size))))
    if route=='upload':
     require(0<size<=2048*1024*1024 and not app.status['busy'],'文件超出 2 GB 或有任务运行中')
     name=Path(urllib.parse.unquote(self.headers.get('X-File',''))).name
     require(name and not re.search(r'[:<>"/\\|?*\x00-\x1f]',name) and not os.path.isreserved(name) and Path(name).suffix.lower() in ('.step','.stp','.stl','.zip','.sldprt','.3mf'),'请选择 ZIP、单个模型或 3MF 模板')
     temp=Path(tempfile.mkdtemp(dir=storage.destination(app).parent,prefix='drop-'))
     path=temp/name
     try:
      with path.open('xb') as sink:
       while size:
        buf=self.rfile.read(min(size,1024*1024))
        if not buf:raise ValueError('文件传输不完整')
        size-=len(buf);sink.write(buf)
      uploads[temp.name]=(temp,path)
      return self.reply({'key':temp.name})
     except Exception:
      uploads.pop(temp.name,None)
      discard_upload(temp,path)
      raise
    require(route in ('wizardImport','storage','favorite','autoOpenStudio','aiOpen','aiShare','aiAllow','aiRemove','import','sample','open','native','analyze','prepare3d','save','plan','rotate','export','home','template','restore','out','studio',
                      'statics','recover','handoff','cutPreview','cutApply','cutClear','guard','risk','weigh','stock','safety','previewPrint','releasePrint','cancelPrint') and size<12*1024*1024 and self.headers.get_content_type()=='application/json','无效任务')
    d=json.loads(self.rfile.read(size))
    if d.get('uploaded'):
     require(route in ('template','import'),'无效上传')
     temp,path=uploads.pop(d['uploaded']);d['path']=str(path)
    try:app.start(route,d)
    except Exception:
     if d.get('uploaded'):discard_upload(temp,path)
     raise
    if d.get('uploaded'):
     def clear():
      while app.status['busy']:time.sleep(.2)
      discard_upload(temp,path)
     threading.Thread(target=clear,daemon=True).start()
    return self.reply({'accepted':True})
   if route=='shutdown':
    threading.Thread(target=server.shutdown,daemon=True).start()
    return self.reply({'ok':True})
   if route=='status':return self.reply(app.status.copy())
   if route.startswith('cut/'):
    _,key,token=route.split('/')
    return self.reply(app.cut_path(key,token),200,'application/octet-stream')
   if route=='state':
    require(not app.status['busy'],'请等待当前任务完成')
    return self.reply(app.state())
   if route.startswith(('preview/','draft/')):
    op,key,ident=route.split('/')
    path=app.preview(key,ident,op=='preview')
    return self.reply(path,200,'image/png' if op=='preview' else 'application/octet-stream')
   if route.startswith(('mesh/','placed/')):
    op,ident=route.split('/')
    require(app.task and re.fullmatch(r'[\w-]+',ident),'模型未加载')
    target=app.task/('mesh' if op=='mesh' else 'plan')/(ident+'.stl')
    return self.reply(safe(app.task,target),200,'application/octet-stream')
   route=route or 'index.html'
   if route=='index.html':return self.reply(HOME_PAGE,200,'text/html; charset=utf-8')
   if route=='brand.png':return self.reply(safe(ROOT/'ui',ROOT/'ui'/route),200,'image/png')
   require(re.fullmatch(r'[\w.-]+\.(js|css|html|svg)',route),'未知路径')
   return self.reply(safe(ROOT/'ui',ROOT/'ui'/route),200,{'.html':'text/html','.css':'text/css','.js':'text/javascript','.svg':'image/svg+xml'}[Path(route).suffix]+'; charset=utf-8')
  except (ConnectionAbortedError, BrokenPipeError,ConnectionResetError):return
  except Exception as e:self.reply({'error':str(e)[:350]},400)
if __name__=='__main__':
 app=Engine();uploads={}
 if '--guided' in sys.argv:
  import guided
  require(len(sys.argv)==3 and sys.argv[1]=='--guided','引导编号无效')
  app.wizard=guided.Guided(DATA,sys.argv[2])
 elif '--last' in sys.argv and app.history():app.start('open',{'which':app.history()[0]['key'],'startup':True})
 server=LocalServer(('127.0.0.1',0),Http)
 host='127.0.0.1:'+str(server.server_address[1]);origin='http://'+host;prefix='/'+secrets.token_urlsafe(26)+'/'
 print(origin+prefix,flush=True)
 def warm_geometry():
  # Load libraries while the operator chooses a file or checks the parts list.
  try:
   import geo, cadquery
  except ImportError:
   pass  # A normal analysis request still reports the missing dependency.
 threading.Thread(target=warm_geometry,daemon=True).start()
 server.serve_forever(poll_interval=.15)
 server.server_close()
 if app.wizard:app.wizard.close()
 for folder,path in list(uploads.values()):discard_upload(folder,path)
