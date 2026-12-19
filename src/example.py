from pathlib import Path
import cadquery as cq, zipfile
f=Path('../build/demo');f.mkdir(exist_ok=True)
a=cq.Workplane('XY').box(86,64,5,centered=(True,True,False)).edges('|Z').fillet(6).faces('>Z').workplane().rect(72,50,forConstruction=True).vertices().cboreHole(3.4,6.8,2.4)
a=a.cut(cq.Workplane('XY',origin=(0,0,-1)).box(46,23,7,centered=(True,True,False)).edges('|Z').fillet(4))
b=cq.Workplane('XY').box(58,18,5,centered=(True,True,False)).edges('|Z').fillet(3).faces('>Z').workplane().pushPoints([(-21,0),(21,0)]).hole(3.3)
b=b.union(cq.Workplane('XY',origin=(0,0,5)).box(26,10,19,centered=(True,True,False)).edges('|Z').fillet(3)).faces('>Z').workplane().pushPoints([(-8,0),(8,0)]).hole(3.99,6.9)
c=cq.Workplane('XY').circle(4).circle(1.6).extrude(8)
csv='文件名,数量,材料,加工方式\n'
with zipfile.ZipFile('sample.zip','w',compression=8) as z:
 for i,(q,n,qty) in enumerate([(a,'01_驱动板打印托盘',1),(b,'02_打印预孔支架',2),(c,'03_M3_铜柱',4)]):
  name=n+'.step';cq.exporters.export(q,str(f/name))
  csv+=name+','+str(qty)+(','+'PLA,3D打印' if i<2 else ',黄铜,采购件')+'\n'
  z.write(f/name,name)
 z.writestr('BOM.csv',csv.encode('utf-8-sig'))
