"""Local weight reports for a single, current print layout."""
import tempfile
from pathlib import Path
import weight, slicer


def _sum(values):
    v=list(values)
    return round(sum(v),4) if v and None not in v else None


def estimate(app):
    import geo
    from engine import safe, needs_analysis, cut_edits
    settings=app.p['settings']
    cfg=slicer.read_template(app.template(settings['machine']))
    parts=[p for p in app.p['parts'] if p['selected']]
    if not parts:
        raise ValueError('请先勾选要打印的零件。')
    rows=[];warnings=[]
    with tempfile.TemporaryDirectory(prefix='pbs-weight-') as tmp:
        for i,p in enumerate(parts):
            app.progress(f'计算成品重量 {i+1} / {len(parts)} · '+p['name'])
            pid=p['id']
            value=None
            try:
                if needs_analysis(p) or p.get('plan_error'):
                    raise ValueError('请先处理分析或排盘提示')
                def grams(path):
                    return weight.estimate(path,p['infill'],cfg,settings['nozzle'])
                if app.items:
                    samples=[grams(it['path']) for tray in app.items for it in tray if it['part']==pid]
                    if len(samples)!=p['qty']:
                        raise ValueError('件数已改变，请重新排盘')
                    value=sum(samples)
                else:
                    path=app.mesh(p)
                    if p.get('cut'):
                        path=app.checked_cut(p,p['cut'])
                    elif cut_edits(p):
                        path=Path(tmp)/(str(i)+'.stl')
                        geo.apply(safe(app.task,p['path']),path,[h for h in p['geo']['holes'] if h.get('delta') or h.get('target') is not None],label=p['name'])
                    value=grams(path)*p['qty']
            except Exception as exc:
                warnings.append(p['name']+' · '+str(exc)[:220])
            rows.append(dict(name=p['name'],part=pid,qty=p['qty'],net=value))
    if not app.items:
        warnings.append('排盘前按零件原始方向估算，已计入确认的孔调整和镂空。请排盘后用切片复核朝向和支撑。')
    return dict(mode='quick',rows=rows,net=_sum(r['net'] for r in rows),
                total=None,support=None,other=None,plates=[],warnings=warnings)


def from_file(path,items,cfg,stat):
    try:
        return weight.from_slice(path,items,cfg)
    except Exception as exc:
        return dict(net=None,support=None,other=None,total=stat.get('grams'),perItem={},
                    warnings=['未能拆分成品和辅助耗材 · '+str(exc)[:180]])


def combine(app,plates):
    if not plates or len(plates)!=len(app.items):
        raise ValueError('请先完成全部打印盘的切片。')
    rows=[];warnings=[]
    usage={key:_sum(p[key] for p in plates) for key in ('net','support','other','total')}
    for number,(tray,plate) in enumerate(zip(app.items,plates),1):
        warnings.extend(f'第 {number} 盘 · '+s for s in plate['warnings'])
        for it in tray:
            rows.append(dict(plate=number,name=it['name'],part=it['part'],qty=1,net=plate['perItem'].get(it['id'])))
    return dict(mode='sliced',rows=rows,plates=plates,warnings=warnings,**usage)


def slice_report(app):
    import safety
    approved,trust=safety.audit(app)
    if not trust['print']:
        raise ValueError(safety.restriction(trust))
    if not app.items:
        raise ValueError('请先自动排盘。')
    studio=app.pref.get('studio') or ''
    if not Path(studio).is_file():
        raise ValueError('切片复核需要本机 Bambu Studio，请先在设置中指定程序。')
    opt=app.p['settings']
    machine=opt['machine']
    template=app.template(machine)
    cfg=slicer.read_template(template)
    reports=[]
    with tempfile.TemporaryDirectory(prefix='pbs-mass-') as tmp:
        folder=Path(tmp)
        for n,items in enumerate(app.items,1):
            def notify(text):
                app.progress(f'重量复核 · 第 {n} / {len(app.items)} 盘 · '+text)
            settings=dict(opt,studio=studio,_approved=approved,mode='print',slice=True,prefix=f'weight_{n}')
            stat=slicer.export(template,machine,opt['nozzle'],items,settings,folder,notify)
            if not stat['sliced']:
                raise ValueError(f'第 {n} 盘切片复核失败 · '+(stat.get('slice_error') or '请检查模板或排盘'))
            reports.append(from_file(folder/stat['files'][0],items,cfg,stat))
    return combine(app,reports)
