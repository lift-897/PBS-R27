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


def inspect_plates(app,approved,masks):
    """The slicer owns its private workspace; only verified metrics come back."""
    if not app.items:
        raise ValueError('请先自动排盘。')
    studio=app.pref.get('studio') or ''
    if not Path(studio).is_file():
        raise ValueError('切片复核需要本机 Bambu Studio，请先在设置中指定程序。')
    opt=app.p['settings']
    machine=opt['machine']
    template=app.template(machine)
    reports=[]
    for n,items in enumerate(app.items,1):
        def notify(text):
            app.progress(f'切片复核 · 第 {n} / {len(app.items)} 盘 · '+text)
        settings=dict(opt,studio=studio,_approved=approved,_stock=app.p.get('stock'),_base=app.base_template(machine),mode='preview',slice=False,prefix=f'preview_{n}')
        review_items=[dict(it,maskZones=masks.get(it['id'],[])) for it in items]
        stat=slicer.export(template,machine,opt['nozzle'],review_items,settings,None,notify)
        if (not stat.get('sliced') or stat.get('files') or not stat.get('paths') or
                not stat.get('mass') or not stat.get('releaseBlocked')):
            raise ValueError(f'第 {n} 盘临时切片复核失败。'+str(stat.get('slice_error') or '请检查模板或排盘。'))
        reports.append(stat)
    return reports


def slice_report(app):
    import safety
    approved,trust=safety.audit(app)
    if not trust['preview']:
        raise ValueError(safety.restriction(trust))
    reports=inspect_plates(app,approved,{})
    return combine(app,[r['mass'] for r in reports])


def technical_path_review(app):
    """Read-only path metrics for AI. Never supply operator confirmations or masks."""
    import safety
    safety.check_plan(app)
    report=safety.review(app)
    try:
        if not report['preview']:
            raise ValueError('技术预检不可用。'+' '.join((report['blocks']+report['trust']['issues'])[:3]))
        def checked():
            cfg,trust=safety.audit(app)
            if not trust['preview'] or trust!=report['trust'] or safety.fingerprint(app,cfg)!=report['stamp']:
                raise ValueError('任务、耗材或模板已变更，请重新排盘。')
            return cfg
        reports=inspect_plates(app,checked(),{})
        checked()
        return [r['paths'] for r in reports]
    finally:
        safety.clear(app)
