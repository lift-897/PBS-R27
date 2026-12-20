"""Projected clearances must include every layer of a proposed host."""
from pathlib import Path
import tempfile
import unittest
import cadquery as cq
import layout


class TestOpenings(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def place(self, host, gap=20, reserve=0):
        parts=[]
        for ident,model in [('outer',host),('inner',cq.Workplane('XY').box(64,48,4))]:
            src=self.root/(ident+'.stl')
            dst=self.root/(ident+'-placed.stl')
            model.val().exportStl(str(src))
            size,_=layout.pose(src,'Z',dst)
            parts.append(dict(name=ident,id=ident,path=str(dst),size=size))
        trays=layout.arrange(parts,'H2D',2,gap,reserve=reserve)
        return any(p.get('nestedIn') for t in trays for p in t)

    def test_deep_pocket_and_roof_are_not_openings(self):
        block=cq.Workplane('XY').box(190,190,10)
        pocket=block.faces('>Z').workplane().rect(160,160).cutBlind(-9.5)
        self.assertFalse(self.place(pocket))
        self.assertFalse(self.place(pocket.rotate((0,0,0),(1,0,0),180)))

    def test_u_channel_and_reserved_clearance(self):
        channel=cq.Workplane('XY').box(190,190,5).cut(cq.Workplane('XY').box(120,215,12).translate((0,27,0)))
        self.assertTrue(self.place(channel))
        self.assertFalse(self.place(channel,reserve=43))

    def test_bridge_blocks_the_opening(self):
        frame=cq.Workplane('XY').rect(190,190).rect(140,140).extrude(8)
        self.assertTrue(self.place(frame))
        bridge=frame.union(cq.Workplane('XY').box(160,15,3).translate((0,0,8)))
        self.assertFalse(self.place(bridge))


if __name__=='__main__':
    unittest.main()
