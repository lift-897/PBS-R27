using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
namespace PbsSetup {
 internal sealed class SetupForm:Form {
  readonly Color accent=Color.FromArgb(128,232,202),ink=Color.FromArgb(243,249,247),baseColor=Color.FromArgb(13,24,25),muted=Color.FromArgb(167,191,185);
  readonly Label[] marks=new Label[5];
  Label headline,detail,extra;
  Button close,open;
  int at=0;
  bool done=false;
  Label AddText(string text,int x,int y,int w,int h,float size,Color color,FontStyle style=FontStyle.Regular){
   var a=new Label{AutoSize=false,Text=text,ForeColor=color,TextAlign=ContentAlignment.MiddleLeft,Location=new Point(x,y),Size=new Size(w,h),
    BackColor=Color.Transparent,Font=new Font("Microsoft YaHei UI",size,style,GraphicsUnit.Pixel),UseMnemonic=false};
   Controls.Add(a);return a;
  }
  Button Btn(string text,int x,int width,bool primary){
   var a=new Button{Location=new Point(x,475),Size=new Size(width,38),Text=text,FlatStyle=FlatStyle.Flat,
    BackColor=primary?Color.FromArgb(97,224,189):Color.FromArgb(26,67,59),ForeColor=primary?Color.FromArgb(8,45,39):accent,Font=new Font("Microsoft YaHei UI",14,FontStyle.Bold,GraphicsUnit.Pixel),Cursor=Cursors.Hand};
   a.FlatAppearance.MouseOverBackColor=primary?Color.FromArgb(161,246,217):Color.FromArgb(48,75,72);
   a.FlatAppearance.MouseDownBackColor=primary?Color.FromArgb(82,198,167):Color.FromArgb(19,49,44);
   a.FlatAppearance.BorderSize=0;Controls.Add(a);return a;
  }
  internal SetupForm(bool autoClose){
   Text="PBS R27 · 首次配置";StartPosition=FormStartPosition.CenterScreen;FormBorderStyle=FormBorderStyle.FixedSingle;
   BackColor=baseColor;MaximizeBox=false;ClientSize=new Size(606,538);
   Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
   using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("badge"))using(var img=Image.FromStream(s))
    Controls.Add(new PictureBox{Image=new Bitmap(img),SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(29,19,47,47)});
   AddText("PBS  R27",86,19,182,47,22,accent,FontStyle.Bold);
   var right=AddText("首次配置    /    0.7.4",339,17,236,50,14,muted);right.TextAlign=ContentAlignment.MiddleRight;
   headline=AddText("正在检查这台电脑",30,77,548,46,25,ink,FontStyle.Bold);
   detail=AddText("自测使用临时目录，不会修改现有任务。",31,121,544,60,14,muted);
   string[] steps={"Windows 与程序文件",".NET Framework、VC++ x64、WebView2","示例分析、自动排盘、3MF 校验","加载工作台首页","桌面快捷方式与程序启动"};
   for(int i=0;i<steps.Length;i++){
    int y=190+i*44;
    Controls.Add(new Panel{BackColor=Color.FromArgb(48,72,71),Bounds=new Rectangle(32,y,542,1)});
    AddText((i+1).ToString("00"),32,y+1,35,43,14,accent,FontStyle.Bold);
    AddText(steps[i],75,y+1,402,43,15,ink);
    marks[i]=AddText("等待",477,y+1,97,43,14,muted);marks[i].TextAlign=ContentAlignment.MiddleRight;
   }
   extra=AddText("只在需要时询问是否下载微软运行库。",32,414,543,47,13,muted);
   open=Btn("查看报告",324,116,false);close=Btn("完成",454,120,true);
   open.Visible=close.Visible=false;
   open.Click+=delegate{try{Process.Start(new ProcessStartInfo("notepad.exe","\""+Setup.Report+"\""){UseShellExecute=false,WorkingDirectory=Environment.SystemDirectory});}catch{MessageBox.Show(this,Setup.Report);}};
   close.Click+=delegate{Close();};
   AutoScaleMode=AutoScaleMode.None;
   using(var g=CreateGraphics()){
    float scale=Math.Min(g.DpiX/96f,Math.Max(1f,(Screen.FromControl(this).WorkingArea.Height-90)/538f));
    if(scale>1.01f){
     Scale(new SizeF(scale,scale));
     foreach(Control c in Controls)if(c is Label||c is Button)c.Font=new Font(c.Font.FontFamily,c.Font.Size*scale,c.Font.Style,GraphicsUnit.Pixel);
    }
   }
   FormClosing+=(s,e)=>{if(!done&&e.CloseReason==CloseReason.UserClosing){e.Cancel=true;detail.Text="请等待检查完成。正在安装的组件可在微软向导中取消。";}};
   Setup.Update=(row,line)=>BeginInvoke((Action)delegate{at=row;detail.Text=line;RefreshRows(false);});
   Setup.Confirm=names=>(bool)Invoke((Func<bool>)delegate{
    return MessageBox.Show(this,"这台电脑还缺少以下组件。\r\n\r\n"+names+"\r\n\r\n是否从微软官网下载、核验发布者签名并打开安装向导？请自行核对并确认许可和系统授权。选择「否」将停止配置。",Text,MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
   });
   Shown+=delegate{
    var worker=new Thread((ThreadStart)delegate{
     int result=Setup.Run(true);
     BeginInvoke((Action)delegate{
      done=true;RefreshRows(result==0);
      headline.Text=result==0?"PBS R27 已就绪":result==12?"重启后请再运行一次":"配置尚未完成";
      detail.Text=Setup.R.message;
      if(Setup.R.shortcut=="versioned")detail.Text+=" 已保留旧入口，新桌面入口带本版版本号。";
      if(Setup.R.shortcut=="kept-other"||Setup.R.shortcut=="unavailable")detail.Text+=" 原桌面入口未更改，请从本目录运行 PBS R27.exe。";
      extra.Text=(Setup.R.swRegistered?"已检测到 SOLIDWORKS 接口":"未检测到 SOLIDWORKS 接口")+"   ·   "+(Setup.R.bambuFound?"已找到 Bambu Studio":"未找到切片程序，可导出工程");
      open.Visible=File.Exists(Setup.Report);close.Visible=true;
      if(autoClose)Close();
     });
    });
    worker.SetApartmentState(ApartmentState.STA);worker.Start();
   };
  }
  void RefreshRows(bool ok){
   for(int i=0;i<marks.Length;i++){
    bool passed=ok||i<at;
    marks[i].Text=passed?"已通过":i==at?(done?"需处理":"检查中"):"等待";
    marks[i].ForeColor=passed?Color.FromArgb(101,225,166):i==at?Color.FromArgb(255,203,134):muted;
   }
   if(ok&&Setup.R.shortcut=="versioned")marks[4].Text="新版独立入口";
   if(ok&&Setup.R.shortcut=="kept-other")marks[4].Text="保留旧入口";
   if(ok&&Setup.R.shortcut=="unavailable")marks[4].Text="仅启动";
  }
 }
}
