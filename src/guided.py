"""Local handoff from an AI client to a user-operated PBS window.

The queue carries a data source only. Machine, edits, CAD consent, model selection
and export are chosen by the operator inside the ordinary desktop application.
"""
import os
import time
from pathlib import Path
import re
import secrets
import tempfile
import threading

import ai_bridge as bridge
import machines
import storage
from ai_bridge import require

STEPS = {
    'device':'请选择打印机和喷嘴。', 'parts':'请核对打印件与数量。',
    'analysis':'请确认几何分析范围。', 'infill':'请核对用途与填充密度。',
    'holes':'请决定是否调整孔径。', 'cut':'请预览镂空或保留原件。',
    'layout':'请核对排盘和朝向。', 'guard':'请核对防炒面建议。',
    'review':'请核对工程和导出选项。', 'running':'正在处理已确认的设置。',
    'paused':'向导已暂停，可在当前窗口继续。','cancelled':'已结束本次引导。'
}


def _device(settings):
    m, n, d = settings['machine'], settings['nozzle'], settings['diameter']
    require(type(m) is str and type(n) is int and type(d) in (float,int), '机型或喷嘴格式无效。')
    machines.validate(m,n,d)
    return dict(machine=m,nozzle=n,diameter=d)


def _read_small(path):
    require(path.resolve(strict=True)==path and path.is_file() and path.stat().st_size<=65536,
            '引导记录有误，请重新发起。')
    data=bridge.load(path)
    require(isinstance(data,dict),'引导记录格式错误。')
    return data


def _atomic(path, data):
    import json
    tmp=path.with_name('.'+secrets.token_hex(10)+'.tmp')
    try:
        with tmp.open('x',encoding='utf8') as f:
            json.dump(data,f,ensure_ascii=False,allow_nan=False)
        for attempt in range(4):
            try:
                os.replace(tmp,path)
                break
            except PermissionError:
                if attempt==3:
                    raise
                time.sleep(.025*(attempt+1))
    finally:
        tmp.unlink(missing_ok=True)


class Guided:
    def __init__(self,base,ident):
        require(bridge.JOB_RE.fullmatch(ident),'向导编号无效。')
        self.base=Path(base).resolve()
        self.folder=self.base/'ai-guided'/ident
        require(self.folder.resolve(strict=True)==self.folder and self.folder.is_dir(),'无效的交接目录。')
        self.ident=ident
        self.request=self.folder/'request.json'
        self.target=self.folder/'status.json'
        self.lock=threading.RLock()
        self.key=None
        self.stage='device'
        self.active=True
        self.warnings=[]
        self.device=dict(machine='H2D',nozzle=2,diameter=.4)
        self.settings=self.base/'guided-machine.json'
        try:
            self.device=_device(_read_small(self.settings))
        except (OSError,ValueError,KeyError,TypeError):
            pass
        self.entry=_read_small(self.request)
        self.hash=bridge.digest(self.request)
        require(self.entry.get('version')==1 and self.entry.get('id')==ident
                and self.entry.get('channel') in ('mcp','cli') and
                set(self.entry)=={'version','id','channel','source'},'引导请求无效。')
        self.source=self.entry['source']
        require(isinstance(self.source,dict),'请指定一个输入文件或内置示例。')
        self.sample=self.source.get('sample') is True
        if self.sample:
            require(set(self.source)=={'sample'},'示例不能同时指定输入文件。')
            self.name='内置示例'
        else:
            fields={'path','sha256'}
            if self.entry['channel']=='mcp':
                fields.add('root')
            require(set(self.source)==fields and re.fullmatch(r'[0-9a-f]{64}',self.source['sha256']),
                    '向导仅接收一个经过核对的模型或压缩包。')
            self.name=Path(self.source['path']).name
        require(not self.target.exists(),'这个编号已使用。')
        # Claim is never reused after close, even if the client resubmits the ID.
        with (self.folder/'claimed').open('xb'):
            pass
        self._write('waiting',STEPS[self.stage])

    def _write(self,status,message,**details):
        require(self.folder.resolve(strict=True)==self.folder,'交接目录已改变。')
        result=dict(id=self.ident,status=status,step=self.stage,message=message)
        if self.key:
            result.update(desktopJob=self.key)
        result.update(details)
        if self.warnings:
            result['warnings']=self.warnings[:40]
        _atomic(self.target,result)

    def state(self):
        return dict(active=self.active,id=self.ident,sourceName=self.name,
                    source='sample' if self.sample else 'path',loaded=bool(self.key),
                    stage=self.stage,device=self.device)

    def progress(self,data):
        with self.lock:
            require(self.active and data.get('action')=='progress' and data.get('stage') in STEPS,
                    '当前向导已结束或步骤无效。')
            self.stage=data['stage']
            if self.stage=='cancelled':
                return self.close()
            state={'paused':'needs_input','running':'running'}.get(self.stage,'waiting')
            self._write(state,STEPS[self.stage])
            return dict(ok=True)

    def _check(self):
        require(self.hash==bridge.digest(self.request) and _read_small(self.request)==self.entry,
                '引导请求已变化，已停止。请重新发起。')
        launch=self.folder/'launch.json'
        if launch.exists():
            require(_read_small(launch).get('requestSha256')==self.hash,'向导来源已变化。')
        if not self.sample and self.entry['channel']=='mcp':
            require(bridge.authorized(self.base,self.source['path'])==self.source['root'],
                    '目录授权已更改，请重新核对。')

    def load(self,app,data):
        import engine
        require(self.active and not self.key and not app.p,'向导仅允许导入一次。')
        settings=data['settings']
        choice=_device(settings)
        strict=settings.get('strict_official',True)
        require(type(strict) is bool,'工艺模式无效。')
        self._check()
        if self.sample:
            path=engine.ROOT/'sample.zip'
        else:
            path=bridge._local(self.source['path'])
            require(path==Path(self.source['path']) and path.is_file()
                    and path.suffix.lower() in bridge.GEOMETRY|{'.zip'},'模型文件类型或路径已改变。')
            storage.check_import(app,path)
        self._write('running','正在核验并导入工作副本。')
        # Import exactly the bytes approved in the picker. No second path lookup
        # between the digest check and parsing. Never open the native originals.
        def ingest(model):
            self._check()
            app.load(model,'示例 · 电子板安装组件' if self.sample else path.stem,
                     dict(choice,strict_official=strict))
        if self.sample:
            ingest(path)
        else:
            import hashlib
            with tempfile.TemporaryDirectory(dir=self.folder) as temp:
                buf=Path(temp)/path.name
                h=hashlib.sha256()
                with path.open('rb') as src, buf.open('xb') as out:
                    while chunk:=src.read(1024*1024):
                        h.update(chunk)
                        out.write(chunk)
                require(h.hexdigest()==self.source['sha256'],'输入文件已改变。请重新发起向导。')
                ingest(buf)
        self.key=app.p['key']
        self.device=choice
        self.stage='parts'
        # Do not persist opt-outs of strict mode or any model-specific consent.
        try:
            _atomic(self.settings,choice)
        except OSError:
            self.warnings.append('本次机型未能写入下次预选。')

    def before(self,app,op,data):
        with self.lock:
            if not self.active:
                return
            if op in ('sample','import','open','aiOpen','home'):
                self.close()
                return
            if not self.key or not app.p:
                return
            require(self.key==app.p['key'],'当前任务与引导编号不一致。')
            if op in ('native','analyze','prepare3d','cutPreview','cutApply','guard','plan','export'):
                self._check()
                if op=='export' and data.get('mode','project')=='project':
                    require(data.get('ticket') and data.get('confirmed') is True,
                            '请在 PBS 核对本次设置并明确确认导出。')
                    self.warnings=list((app.review or {}).get('blocks',[]))
                self._write('running','正在处理已确认的任务。')

    def after(self,app,op,error=''):
        with self.lock:
            if not self.active:
                return
            if error:
                self._write('needs_input',error[:300])
            elif self.key and app.p and self.key==app.p['key']:
                if op=='export' and app.result:
                    r=app.result
                    parts=[p for p in app.p['parts'] if p['selected']]
                    stats=r['stats']
                    manual=sum(not p['selected'] and bool(p.get('error') or p.get('plan_error'))
                               for p in app.p['parts'])
                    if manual:
                        self.warnings.append(f'{manual} 款未通过检查，未纳入工程。')
                    high=sum(row.get('level')=='high' for row in (app.plates or {}).get('risks',{}).values())
                    if high:
                        self.warnings.append(f'{high} 款防炒面风险较高，请核对贴床、支撑与路径。')
                    self.stage='done'
                    self._write('done','已导出可编辑工程，未发送打印。' if r.get('mode')=='project'
                                else '已导出纯几何文件，未发送打印。',
                                output=r['path'],files=sum(len(s['files']) for s in stats),
                                plates=len(app.items or []),selected=len(parts),pieces=sum(p['qty'] for p in parts),
                                manual=manual,holesEdited=sum(len(_edits(p)) for p in parts),
                                cuts=sum(bool(p.get('cut')) for p in parts),studioOpen=r.get('studioOpen'))
                    self.active=False
                elif op in ('wizardImport','native','analyze','prepare3d','cutPreview','cutApply','guard','plan'):
                    self._write('waiting',STEPS[self.stage])

    def close(self):
        with self.lock:
            if self.active:
                self._write('closed','已结束引导，未自动发送打印。')
                self.active=False
            return dict(ok=True)


def _edits(part):
    return [h for h in (part.get('geo') or {}).get('holes',[]) if h.get('delta') or h.get('target') is not None]
