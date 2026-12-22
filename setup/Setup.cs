using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Data;
using System.Threading;
using System.Reflection;
using System.Diagnostics;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Drawing;
using System.Web.Script.Serialization;
using Microsoft.Win32;

[assembly: AssemblyTitle("PBS R27 首次配置")]
[assembly: AssemblyProduct("PBS R27")]
[assembly: AssemblyFileVersion("0.7.3.1")]
[assembly: AssemblyVersion("0.7.3.1")]
namespace PbsSetup {
 internal sealed class Status {
  public string version="0.7.3", started=DateTime.UtcNow.ToString("o"), finished="", mode="", stage="start", message="", shortcut="untouched", launch="untouched";
  public bool ok=false, files=false, net=false, vc=false, web=false, desktop=false, swRegistered=false, bambuFound=false;
  public int code=-1;
  public string[] missing=new string[0];
  public Probe probe=null;
 }
 internal sealed class Probe {
  public bool ok=false,project=false;
  public int parts=0,copies=0,plates=0;
  public string stage="",error="";
 }
 internal static class Setup {
  internal static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
  internal static readonly string ProgramFile=Path.Combine(Root,"PBS R27.exe");
  internal static readonly string Data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"SWPrintStudio");
  internal static readonly string Report=Path.Combine(Data,"Setup","last-result.json");
  internal static readonly Status R=new Status();
  internal static readonly string[] IDs={"net","vc","web"}, Labels={".NET Framework 4.8","Visual C++ v14 x64","WebView2 Runtime"};
  static readonly JavaScriptSerializer JS=new JavaScriptSerializer();
  internal static Action<int,string> Update=(n,msg)=>{};
  internal static Func<string,bool> Confirm=names=>false;
  internal static void Save(){
   Directory.CreateDirectory(Path.GetDirectoryName(Report));
   string t=Report+"."+Guid.NewGuid().ToString("N")+".tmp";
   File.WriteAllText(t,JS.Serialize(R),new UTF8Encoding(false));
   if(File.Exists(Report)) File.Replace(t,Report,null); else File.Move(t,Report);
  }
  internal static int End(int code,string msg){
   R.ok=code==0;R.code=code;R.message=msg;R.finished=DateTime.UtcNow.ToString("o");
   if(R.ok) R.stage="complete";
   try {Save();}
   catch {R.code=40;R.ok=false;R.message="无法写入配置报告。请检查当前账户的本地应用数据目录。";}
   return R.code;
  }
  static void State(string phase,int row,string log){
   R.stage=phase;Update(row,log);
  }
  static bool CheckFiles(){
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("checks"))
   using(var reader=new StreamReader(stream,Encoding.UTF8))
   using(var sha=SHA256.Create()){
    string line;
    while((line=reader.ReadLine())!=null) {
     var pair=line.Split('\t');string file=Path.Combine(Root,pair[1]);
     if(!File.Exists(file))return false;
     using(var s=File.OpenRead(file))
      if(!String.Equals(BitConverter.ToString(sha.ComputeHash(s)).Replace("-",""),pair[0],StringComparison.OrdinalIgnoreCase))return false;
    }
    return true;
   }
  }
  static void Optional(){
   try{using(var k=Registry.ClassesRoot.OpenSubKey(@"SldWorks.Application\CLSID"))R.swRegistered=k!=null;}catch{}
   try{
    string pref=Path.Combine(Data,"preferences.json");
    if(File.Exists(pref)){
     // Only check the configured application path. Do not rewrite user preferences.
     var x=JS.Deserialize<Dictionary<string,object>>(File.ReadAllText(pref,Encoding.UTF8));
     object v;
     if(x.TryGetValue("studio",out v)&&v is string)R.bambuFound=LocalBambu((string)v);
     return;
    }
    R.bambuFound=new[]{@"D:\Bambu Studio\bambu-studio.exe",Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),@"Bambu Studio\bambu-studio.exe"),Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),@"Bambu Studio\bambu-studio.exe")}.Any(LocalBambu);
    if(!R.bambuFound) foreach(var hive in new[]{Registry.CurrentUser,Registry.LocalMachine})
     using(var k=hive.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\bambu-studio.exe"))
      if(k!=null && LocalBambu(Convert.ToString(k.GetValue("")).Trim('"'))){R.bambuFound=true;break;}
   }catch{}
  }
  static bool LocalBambu(string path){
   if(String.IsNullOrWhiteSpace(path)||path.Length<4||path[1]!=':'||!path.EndsWith(@"\bambu-studio.exe",StringComparison.OrdinalIgnoreCase))return false;
   var drive=new DriveInfo(Path.GetPathRoot(path));return drive.DriveType==DriveType.Fixed&&File.Exists(path);
  }
  static void Detect(){
   R.net=Deps.Has("net");R.vc=Deps.Has("vc");R.web=Deps.Has("web");
   R.missing=IDs.Where((id,i)=>!new[]{R.net,R.vc,R.web}[i]).ToArray();
  }
  static string MissingNames(){
   return string.Join("、",R.missing.Select(id=>Labels[Array.IndexOf(IDs,id)]));
  }
  static bool Geometry(){
   var info=new ProcessStartInfo{
    FileName=Path.Combine(Root,@"runtime\python.exe"),Arguments="-I -B probe.py",WorkingDirectory=Root,UseShellExecute=false,
    CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8
   };
   using(var p=new Process{StartInfo=info}){
    var result=new StringBuilder();
    p.OutputDataReceived+=(s,e)=>{if(e.Data!=null&&result.Length<32768)result.AppendLine(e.Data);};
    p.ErrorDataReceived+=(s,e)=>{};
    if(!p.Start())return false;
    p.BeginErrorReadLine();p.BeginOutputReadLine();
    if(!p.WaitForExit(180000)){
     try{p.Kill();p.WaitForExit(4000);}catch{}
     throw new TimeoutException("几何自测超时，请检查本机运行环境。");
    }
    p.WaitForExit();
    if(result.Length!=0) R.probe=JS.Deserialize<Probe>(result.ToString());
    var r=R.probe;
    return p.ExitCode==0&&r!=null&&r.ok&&r.parts==2&&r.copies==3&&r.plates==1&&r.project;
   }
  }
  static void Shortcut(){
   string desktop=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
   if(String.IsNullOrEmpty(desktop)){R.shortcut="unavailable";return;}
   var dest=Path.Combine(desktop,"PBS R27.lnk");
   object shell=null,link=null;
   try{
    shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
    link=((dynamic)shell).CreateShortcut(dest);
    bool versioned=false;
    if(File.Exists(dest)){
     if(String.Equals((string)((dynamic)link).TargetPath,ProgramFile,StringComparison.OrdinalIgnoreCase)){R.shortcut="exists";return;}
     Marshal.FinalReleaseComObject(link);link=null;
     versioned=true;
     dest=Path.Combine(desktop,"PBS R27 "+R.version+" beta.1.lnk");
     link=((dynamic)shell).CreateShortcut(dest);
     if(File.Exists(dest)){
      R.shortcut=String.Equals((string)((dynamic)link).TargetPath,ProgramFile,StringComparison.OrdinalIgnoreCase)?"versioned":"kept-other";
      return;
     }
    }
    dynamic ln=link;
    ln.TargetPath=ProgramFile;ln.WorkingDirectory=Root;ln.Description="PBS R27 · Print Bridge for SOLIDWORKS";
    ln.IconLocation=ProgramFile+",0";ln.Save();R.shortcut=File.Exists(dest)?(versioned?"versioned":"created"):"unavailable";
   }catch{R.shortcut="unavailable";}
   finally{if(link!=null)Marshal.FinalReleaseComObject(link);if(shell!=null)Marshal.FinalReleaseComObject(shell);}
  }
  static bool WaitForHome(Process p, string success){
   for(int i=0;i<240;i++){
    if(p==null||p.HasExited){R.launch="exited";return false;}
    p.Refresh();
    if(p.MainWindowHandle!=IntPtr.Zero && p.Responding &&
       p.MainWindowTitle=="PBS R27 · 内测版"){R.launch=success;return true;}
    Thread.Sleep(250);
   }
   R.launch="unconfirmed";return false;
  }
  static bool Launch(){
   foreach(var process in Process.GetProcessesByName("PBS R27"))using(process){
    try{
     if(!String.Equals(process.MainModule.FileName,ProgramFile,StringComparison.OrdinalIgnoreCase)){
      R.launch="other-version-running";return false;
     }
     return WaitForHome(process,"already-running");
    }catch{}
   }
   using(var p=Process.Start(new ProcessStartInfo{FileName=ProgramFile,WorkingDirectory=Root,UseShellExecute=false})){
    return WaitForHome(p,"opened");
   }
  }
  internal static int Run(bool install){
   R.mode=install?"setup":"check";
   try{
    Save();
    State("package",0,"检查 Windows 和程序文件");
    if(!Environment.Is64BitOperatingSystem||Environment.OSVersion.Version.Major<10)
     return End(11,"请使用 Windows 10 或 11 x64。");
    if(!CheckFiles())return End(11,"程序文件缺失或与此版本不符。请重新完整解压至新文件夹。");
    R.files=true;
    State("runtime",1,"检查 .NET、VC++ x64 和 WebView2");
    Optional(); Detect();
    if(R.missing.Length>0){
     if(!install||!Confirm(MissingNames()))return End(10,"仍需安装 "+MissingNames()+"。请参考手册第 02–03 页。");
     foreach(var id in R.missing){
      if(Deps.Has(id))continue;
      int rc=Deps.Install(id,text=>Update(1,text));
      Detect();
      if(rc==3010||rc==1641)return End(12,"微软安装程序要求重启。保存工作，重启后再运行本助手。");
      if(!Deps.Has(id))return End(10,"组件尚未就绪（安装程序返回 "+rc+"）。请按手册第 02–03 页检查 "+MissingNames()+"。");
     }
    }
    if(R.missing.Length!=0)return End(10,"请先安装 "+MissingNames()+"。");
    State("sample",2,"分析 2 款零件，排盘并回读可编辑 3MF");
    if(!Geometry())return End(20,"示例自测未通过。请检查 VC++ x64 和完整解压情况。");
    State("desktop",3,"在临时目录验证本地工作台");
    if(!DesktopCheck.Verify(Root,text=>Update(3,text)))return End(21,"工作台未能正常加载，请核对 WebView2 和本地程序访问权限。");
    R.desktop=true;
    if(install){
     State("launch",4,"创建桌面入口并打开 PBS R27");
     Shortcut();
     if(!Launch())return End(30,R.launch=="other-version-running"?"检测到其他目录的 PBS R27 正在运行。请保存并退出旧版后再启动本版。":"未确认主窗口正常打开，请查看 desktop.log。");
    }
    return End(0,"基础自测通过。2 款、3 件、1 盘，可编辑工程校验成功。");
   }catch(Exception e){
    string problem=e.GetBaseException().Message;
    int code=R.stage=="package"?11:R.stage=="runtime"?10:R.stage=="sample"?20:R.stage=="desktop"?21:R.stage=="launch"?30:40;
    return End(code,"未完成 · "+problem.Substring(0,Math.Min(problem.Length,260)));
   }
  }
  [STAThread] static int Main(string[] args){
   if(args.Length>1||args.Length==1&&args[0]!="--check"&&args[0]!="--setup")return 64;
   using(var one=new Mutex(false,@"Local\PBS.R27.Setup.060")){
    bool acquired;
    try{acquired=one.WaitOne(0);}catch(AbandonedMutexException){acquired=true;}
    if(!acquired)return 41;
    try{
     Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
     if(args.Length==1&&args[0]=="--check")return Run(false);
     using(var ui=new SetupForm(args.Length>0))Application.Run(ui);
     return R.code;
    }finally{one.ReleaseMutex();}
   }
  }
 }
}
