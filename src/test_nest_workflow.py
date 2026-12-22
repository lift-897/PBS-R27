"""Offline STEP-to-3MF contour packing. PBS_TEST_STUDIO enables actual slicing."""
from pathlib import Path
import os
import zipfile
from itertools import combinations
from tempfile import TemporaryDirectory
from test_engine2 import run, validate_export


def make_sample(root):
    import cadquery as cq
    ring = cq.Workplane("XY").circle(123).circle(111).extrude(4)
    notch = (cq.Workplane("XY").center(113, 0).rect(60, 56).extrude(4)
             .rotate((0,0,0), (0,0,1), 45))
    ring = ring.cut(notch)
    def board(w, d):
        return (cq.Workplane("XY").rect(w, d).extrude(4).edges("|Z").fillet(4)
                .faces(">Z").workplane().rect(w-14, d-14, forConstruction=True)
                .vertices().hole(3.4))
    solids = [
        ("01_打印件_开口环_246", ring),
        ("02_打印件_矩形对照板_188x32", cq.Workplane("XY").rect(188,32).extrude(4)),
        ("03_打印件_小板_75x45", board(75,45)),
        ("04_打印件_小板_66x44", board(66,44)),
    ]
    bundle = root / "PBS_R27_nesting_demo.zip"
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for name, model in solids:
            path = root/(name+".step")
            model.val().exportStep(str(path))
            out.write(path, path.name)
    return bundle, {name: model.val() for name, model in solids}


def verify_pose(app, sources):
    """Measure distances on the analytic solids independently of the packing code."""
    import layout
    import trimesh
    opt = app.p['settings']
    left, right, top, _ = layout.limits(opt['machine'], opt['nozzle'])
    seen = set()
    closest = float('inf')
    for tray in app.items:
        placed = []
        for it in tray:
            name = it['name']
            assert name in sources and name not in seen
            seen.add(name)
            # The flat test pieces only turn about Z, with either broad face down.
            assert it['face'] in ('Z','-Z') and not any(it['rotation'][:2]), it
            solid = sources[name]
            if it['face'] == '-Z':
                solid = solid.rotate((0,0,0), (1,0,0), 180)
            solid = solid.rotate((0,0,0), (0,0,1), it['rotation'][2])
            bb = solid.BoundingBox()
            solid = solid.translate((it['x']-bb.center.x, it['y']-bb.center.y, -bb.zmin))
            bb = solid.BoundingBox()
            assert min(bb.xmin-left, right-bb.xmax, bb.ymin, top-bb.ymax) >= 9.98
            assert abs(bb.zmin) < .001 and abs(bb.zmax-4) < .001
            mesh = trimesh.load_mesh(it['path'])
            assert abs(mesh.extents[0]-bb.xlen) < .02 and abs(mesh.extents[1]-bb.ylen) < .02
            assert abs(mesh.bounds[0,2]) < .001
            placed.append((name, solid))
        for (name_a, a), (name_b, b) in combinations(placed, 2):
            distance = a.distance(b)
            # Allow the 0.006 mm STL chord error per body.
            assert distance >= opt['gap'] - .02, (name_a, name_b, distance)
            closest = min(closest, distance)
    assert seen == set(sources)
    return closest


def check(root):
    # Set the profile before importing engine, including the CLI test's exports.
    os.environ['SWPRINT_DATA'] = str(root/'data')
    import engine
    assert engine.DATA == root/'data'
    source, solids = make_sample(root)
    app = engine.Engine()
    run(app, 'import', path=str(source))
    assert len(app.p['parts']) == 4
    assert all(p['selected'] and p.get('geo') and not p.get('error') for p in app.p['parts'])
    assert app.p['settings'].get('nest', True)
    app.p['settings'].update(machine='H2D', nozzle=2, gap=20, nest=False)
    # H2D has 305 x 300 mm within the 10 mm perimeter. A 246 mm square
    # plus 20 mm clearance leaves no strip wide enough for a 44 mm plate.
    run(app, 'plan')
    assert len(app.items) == 2
    assert not any(it.get('nestedIn') for t in app.items for it in t)
    app.p['settings']['nest'] = True
    run(app, 'plan')
    assert app.items and len(app.items) == 1, (app.plates or {}).get('warnings', [])
    by_label = {it['name'][:2]: it for it in app.items[0]}
    ring = by_label['01']
    for key in ('03','04'):
        p = by_label[key]
        assert p.get('nestedIn') == ring['id'], by_label
        assert max(abs(ring[axis]-p[axis]) for axis in ('x','y')) < 111, by_label
    print('PASS nested four parts on H2D N2, closest gap (mm)', verify_pose(app, solids))
    run(app, 'export', autoOpenStudio=False, mode='project')
    validate_export(app, 'project')
    if os.environ.get('PBS_TEST_STUDIO'):
        app.pref['studio'] = os.environ['PBS_TEST_STUDIO']
        run(app, 'previewPrint')
        validate_export(app, 'preview')
    edited = by_label['03']
    turn = (edited['rotation'][2]+90) % 360
    run(app, 'rotate', id=edited['id'], face=edited['face'], rotation=[0,0,turn])
    rotated = next(it for tray in app.items for it in tray if it['id']==edited['id'])
    assert rotated['rotation'] == [0,0,turn] and app.result is None
    print('PASS quarter turn, plates', len(app.items), 'closest gap (mm)', verify_pose(app, solids))
    run(app, 'rotate', id=edited['id'], face=edited['face'], rotation=[0,0,31])
    print('PASS oblique turn, plates', len(app.items), 'closest gap (mm)', verify_pose(app, solids))


if __name__ == '__main__':
    with TemporaryDirectory(prefix='pbs_nest_') as tmp:
        check(Path(tmp).resolve())
