"""Explainable starting points for trial parts. No structural certification or writes."""
import math
import re

PURPOSES = {
    'display':('展示与外观',15,'适用于无载荷外观试样，先核对顶面覆盖。'),
    'shell':('盖板与壳体',20,'轻载外壳先检查壁数、顶底层和开口刚度。'),
    'bracket':('安装与连接',30,'用于装配试样，关注螺钉座、孔边和受力方向。'),
    'drive':('传动与受力',40,'仅供低载试装，承力前须验证材料、层向、壁数和工况。'),
    'shim':('垫片与间隔',30,'先核对厚度、贴合面及压紧载荷。'),
    'unknown':('用途待核实',None,'请指定用途，或保留当前设置。'),
}
KEYWORDS = (
    ('drive',r'齿轮|带轮|惰轮|链轮|轴承座|连杆|摆臂|夹爪|摇臂|传动|蜗杆|蜗轮|转轴|悬挂|负载|承力|gear|pulley|crank|gripper'),
    ('shim',r'套筒|轴套|尼龙套|垫高|垫块|垫片|隔板|隔套|间隔|衬套|spacer|washer|bushing'),
    ('bracket',r'支架|固定|安装座|连接|底座|支座|夹具|限位|支撑座|底板|压板|卡座|bracket|mount|fixture|adapter'),
    ('shell',r'外壳|壳体|保护罩|罩壳|防尘|盖板|外罩|上盖|面板|盖子|enclosure|housing|cover|shell'),
    ('display',r'展示|装饰|外观|样板|摆件|铭牌|手办|标牌|logo|figurine|decor'),
)


def suggest(part, purpose=None):
    """All numeric suggestions are optional PBS trial values, not printer presets."""
    geo=part.get('geo') or {}
    kind=purpose or part.get('infillPurpose') or 'auto'
    if kind not in PURPOSES and kind!='auto':
        raise ValueError('未知的零件用途。')
    observations=[]
    size=geo.get('size') or []
    smallest=0
    try:
        dims=sorted(float(n) for n in size)
        if len(dims)==3 and all(math.isfinite(n) and n>0 for n in dims):
            smallest=dims[0]
    except (TypeError,ValueError):
        pass
    holes=len(geo.get('holes') or [])
    name=str(part.get('name',''))
    if kind=='auto':
        kind='unknown'
        for use,keywords in KEYWORDS:
            match=re.search(keywords,name,re.I)
            if match:
                kind=use
                observations.append('名称含「'+match.group()+'」')
                break
        if kind=='unknown' and smallest and smallest<=.22*dims[1] and holes>=2:
            kind='bracket'
            observations.append('薄板上有多处孔位，可能用于装配')
    else:
        observations.append('手动指定用途')
    if smallest:
        observations.append(f'最小外形尺寸 {smallest:.1f} mm')
    if holes:
        observations.append(f'{holes} 处孔特征')
    label,value,why=PURPOSES[kind]
    if part.get('error') or not smallest:
        value=None
        why='几何尚未确认，暂不推荐具体密度。'
    elif re.search(r'\btpu\b|tpu|柔性|软胶|橡胶',name+' '+str(part.get('material','')),re.I):
        value=None
        why='柔性材料需要按软硬度和回弹要求试样。'
    elif smallest<=1.6:
        value=None
        why='零件很薄，顶底层或墙可能已经填满截面，请先查看切片。'
    elif part.get('material_conflict'):
        value=None
        why='材料标注冲突，请核实材料后自行指定。'
    if part.get('cut'):
        why+=' 镂空改变了受力截面，请复核剩余壁厚。'
    return dict(kind=kind,label=label,suggested=value,reason='，'.join(observations)+('。' if observations else '')+why,
                review=kind in ('drive','unknown') or bool(part.get('cut')) or value is None)
