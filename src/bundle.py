"""Build portable offline Windows folder using an installed Python environment."""
from pathlib import Path
import os,sys,shutil,zipfile,subprocess
from branding import DISPLAY_NAME, EXE_NAME, ZIP_NAME
root=Path(__file__).resolve().parent
built=Path(os.environ.get('PBS_BUILD_DIR') or root.parent/'build').resolve()
dest=built/DISPLAY_NAME
rt=dest/'runtime'
app=dest/'app'
site=Path(sys.prefix)/'Lib'/'site-packages'
python=Path(sys.base_prefix)
def cpy(src,d):
 d.parent.mkdir(parents=True,exist_ok=True)
 if src.is_dir():shutil.copytree(src,d,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc','*.pyo','test','tests','site-packages','idlelib','turtledemo','demos','.git'))
 else:shutil.copy2(src,d)
def runtime():
 for name in ['Lib','DLLs','python.exe','pythonw.exe','python313.dll','python3.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt']:
  cpy(python/name,rt/name)
 for d in site.iterdir():
  if d.name=='__pycache__' or d.name.endswith(('.pyc','.pyo')):continue
  if d.name.startswith(('pymupdf','pip','playwright','llvmlite','numba','onnxruntime','matplotlib','contourpy','kiwisolver','cycler','trame','wslink','mpl_toolkits','google','flatbuffers','pylab','fitz','__pycache__')):continue
  cpy(d,rt/'Lib/site-packages'/d.name)
 (rt/'python313._pth').write_text('.\nDLLs\nLib\nLib\\site-packages\nLib\\site-packages\\win32\nLib\\site-packages\\win32\\lib\nLib\\site-packages\\pythonwin\n..\\app\nimport site\n')
def branded(src):
 return (root/src).read_text(encoding='utf-8').replace('{{PRODUCT}}',DISPLAY_NAME).encode('utf-8')
def application():
 for n in ['ui','templates','storage.py','packstore.py','machines.py','machines.json','catalog_profiles.py','preset_index.json','ai_bridge.py','sample.zip','server.py','statics.py','geo.py','perforation.py','faceplan.py','meshcut.py','cutdesign.py','recovery.py','spaghetti.py','guard_limits.py','studio_open.py','pbs_update.py','guided.py','infill.py','safety.py','trustcheck.py','pathcheck.py','filaments.py','weight.py','weighing.py','nesting.py','importer.py','swpreview.py','slicer.py','layout.py','engine.py','branding.py','brand.ico']:
  cpy(root/n,app/n)
 cpy(root.parent/'skills/pbs-r27',dest/'skills/pbs-r27')
 cpy(root.parent/'skills/使用说明.md',dest/'skills/使用说明.md')
 for n in ['Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll']:
  cpy(built/'wv/lib/net462'/n,dest/n)
 cpy(built/'wv/runtimes/win-x64/native/WebView2Loader.dll',dest/'WebView2Loader.dll')
 cpy(built/'wv/LICENSE.txt',dest/'WebView2-LICENSE.txt')
 for n in ['update-notes.json','LICENSE','LICENSES','NOTICE.md','INTEGRITY.md','AI-SETUP.md','BUILD.md','requirements.txt','setup']:
  cpy(root.parent/n,dest/n)
 for n in ['README.html','README.pdf','练习件_双孔侧板.zip']:
  cpy(root.parent/'docs'/n,dest/n)
 (dest/'使用说明.txt').write_bytes(branded('guide.txt'))
 (app/'desktop.cs').write_bytes(branded('desktop.cs'))
 (app/'desktop.manifest').write_bytes(branded('SWPrintStudio.exe.manifest'))
 compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
 subprocess.run([str(compiler),'/nologo','/target:winexe','/platform:x64','/codepage:65001',r'/win32manifest:app\desktop.manifest',r'/win32icon:app\brand.ico','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:Microsoft.Web.WebView2.Core.dll','/r:Microsoft.Web.WebView2.WinForms.dll','/out:'+EXE_NAME,r'app\desktop.cs'],cwd=dest,check=True)
def archive():
 out=Path(os.environ.get('PBS_DIST_DIR') or root.parent/'outputs').resolve()
 folder=dest if (dest/EXE_NAME).is_file() else out/DISPLAY_NAME
 zipname=ZIP_NAME
 out.mkdir(exist_ok=True)
 tmp=built/(zipname+'.partial')
 assert (folder/EXE_NAME).is_file() and (folder/'runtime/python.exe').is_file()
 assert all((folder/n).is_file() for n in ['PBS-Setup.exe','probe.py','LICENSE','NOTICE.md','AI-SETUP.md',
     'WebView2-LICENSE.txt','WebView2-NOTICE.txt','BUILD.md','requirements.txt',
     'README.html','README.pdf','练习件_双孔侧板.zip','app/templates/H2D.json','app/templates/H2S.json'])
 assert (folder/'app/desktop.cs').read_bytes()==branded('desktop.cs')
 assert (folder/'app/desktop.manifest').read_bytes()==branded('SWPrintStudio.exe.manifest')
 assert (folder/'使用说明.txt').read_bytes()==branded('guide.txt')
 skill=folder/'skills/pbs-r27'
 for f in ['SKILL.md','scripts/pbs.py','scripts/pbs.ps1','scripts/mcp_server.py','agents/openai.yaml','references/commands.md']:
  assert (skill/f).read_bytes()==(root.parent/'skills/pbs-r27'/f).read_bytes(),f
 required=['statics.py','ui/statics.js','ui/statics.css','storage.py','packstore.py','machines.py','machines.json','catalog_profiles.py','preset_index.json','ai_bridge.py','ui/storage.js','ui/storage.css','ui/device.js','ui/device.css','ui/updates.js','ui/infill.js','ui/infill.css','ui/wizard.js','ui/wizard.css','importer.py','engine.py','server.py','swpreview.py','geo.py','perforation.py','faceplan.py','meshcut.py','cutdesign.py','recovery.py','spaghetti.py','guard_limits.py','studio_open.py','pbs_update.py','guided.py','infill.py','safety.py','trustcheck.py','pathcheck.py','filaments.py','weight.py','weighing.py','nesting.py','slicer.py','layout.py','ui/main.js','ui/viewer.js','ui/index.html','ui/actions.js','ui/studio.js','ui/faceEditor.js','ui/riskmap.js','ui/riskmap.css','ui/safety.js','ui/safety.css','ui/studio.css','ui/weigh.js','ui/style.css','branding.py','brand.ico','ui/brand.png']
 for name in required:
  assert (folder/'app'/name).read_bytes()==(root/name).read_bytes(),name
 with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
  for f in sorted(folder.rglob('*')):
   if f.is_file() and '__pycache__' not in f.parts:
    assert f.suffix.lower() not in {'.sldasm','.sldprt','.step','.stp','.3mf','.log'} and f.name not in {'job.json','preferences.json'},f
    z.write(f,f.relative_to(folder.parent))
 with zipfile.ZipFile(tmp) as z:
  names=set(z.namelist())
  assert {DISPLAY_NAME+'/'+f for f in (EXE_NAME,'runtime/python.exe','app/sample.zip','app/importer.py')}<=names
  assert z.testzip() is None
  for name in required:
   assert z.read(DISPLAY_NAME+'/app/'+name)==(root/name).read_bytes(),name
 os.replace(tmp,out/zipname)
 print('zip verified',len(names),(out/zipname).stat().st_size)
def shortcut():
 # An opt-in local shortcut. Never put a machine-specific shortcut into the ZIP.
 import win32com.client
 folder=root.parent/'outputs'/DISPLAY_NAME
 exe=folder/EXE_NAME
 if not exe.is_file() or not (folder/'runtime/python.exe').is_file():
  raise FileNotFoundError('请先将完整程序放入 '+str(folder))
 shell=win32com.client.Dispatch('WScript.Shell')
 path=Path(shell.SpecialFolders('Desktop'))/(DISPLAY_NAME+'.lnk')
 link=shell.CreateShortcut(str(path))
 if path.exists() and Path(link.TargetPath)!=exe:
  raise FileExistsError(path)
 link.TargetPath=str(exe)
 link.WorkingDirectory=str(folder)
 link.IconLocation=str(exe)+',0'
 link.Description=DISPLAY_NAME+' · Print Bridge for SOLIDWORKS'
 link.WindowStyle=1
 link.Save()
 print(path)
if __name__=='__main__':
 for task in sys.argv[1:]:{'runtime':runtime,'app':application,'zip':archive,'shortcut':shortcut}[task]()
