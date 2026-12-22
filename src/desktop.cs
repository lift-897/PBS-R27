// Windows x64 · .NET Framework 4.8 · WebView2
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: System.Reflection.AssemblyTitle(SWPrintStudio.Program.Product)]
[assembly: System.Reflection.AssemblyProduct(SWPrintStudio.Program.Product)]
[assembly: System.Reflection.AssemblyDescription("Print Bridge for SOLIDWORKS")]
[assembly: System.Reflection.AssemblyFileVersion("0.7.4.0")]

namespace SWPrintStudio
{
    internal static class Program
    {
        internal const string Product = "{{PRODUCT}}";
        internal const string Caption = Product + " · 内测版";
        [STAThread]
        static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try
            {
                string guide = null;
                if (Array.IndexOf(args, "--guided") >= 0)
                {
                    if (args.Length != 2 || args[0] != "--guided" || !Regex.IsMatch(args[1], @"\A[a-f0-9]{12}\z"))
                        throw new ArgumentException("引导编号无效。请让 AI 重新发起任务。");
                    guide = args[1];
                }
                using (var main = new Studio(Array.IndexOf(args, "--last") >= 0, guide))
                    Application.Run(main);
            }
            catch (Exception ex)
            {
                MessageBox.Show("启动失败，请保留完整的程序目录。\n" + ex.Message, Caption + " · 启动失败",
                                MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }

    // Keep the private Python server tied to this process, including an unexpected host exit.
    sealed class WorkerGroup : IDisposable
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateJobObject(IntPtr security, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetInformationJobObject(IntPtr handle, int kind, ref JobInfo info, uint size);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr handle, IntPtr process);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
        // x64 JOBOBJECT_EXTENDED_LIMIT_INFORMATION, only BasicLimitInformation.LimitFlags is set.
        [StructLayout(LayoutKind.Explicit, Size=144)]
        struct JobInfo { [FieldOffset(16)] public uint LimitFlags; }
        IntPtr handle;
        internal bool Attach(Process p)
        {
            handle = CreateJobObject(IntPtr.Zero, null);
            JobInfo info = new JobInfo { LimitFlags = 0x2000 }; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            return handle != IntPtr.Zero &&
                   SetInformationJobObject(handle, 9, ref info, (uint)Marshal.SizeOf(info)) &&
                   AssignProcessToJobObject(handle, p.Handle);
        }
        public void Dispose()
        {
            if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
        }
    }

    sealed class Studio : Form
    {
        // Use the native frame so snapping, resizing and accessibility still belong to Windows.
        static readonly Color Surface = Color.FromArgb(13,24,25);
        static readonly Color Jade = Color.FromArgb(97,224,189);
        const int DarkCaption = 20, BorderColor = 34, CaptionColor = 35, CaptionTextColor = 36;
        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            if (SystemInformation.HighContrast) return;
            int dark = 1, surface = ColorTranslator.ToWin32(Surface);
            int title = ColorTranslator.ToWin32(Color.FromArgb(243,249,247));
            int edge = ColorTranslator.ToWin32(Color.FromArgb(48,72,71));
            // Older Windows builds ignore unsupported color attributes.
            if (DwmSetWindowAttribute(Handle, DarkCaption, ref dark, sizeof(int)) < 0)
                DwmSetWindowAttribute(Handle, 19, ref dark, sizeof(int));
            DwmSetWindowAttribute(Handle, BorderColor, ref edge, sizeof(int));
            DwmSetWindowAttribute(Handle, CaptionColor, ref surface, sizeof(int));
            DwmSetWindowAttribute(Handle, CaptionTextColor, ref title, sizeof(int));
        }

        readonly string root = AppDomain.CurrentDomain.BaseDirectory;
        readonly string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SWPrintStudio");
        readonly WebView2 web = new WebView2();
        readonly Label splash;
        readonly WorkerGroup group = new WorkerGroup();
        readonly bool last;
        readonly string guided;
        readonly object logLock = new object();
        Process worker;
        Uri home;
        bool loaded, pageReady, closing, finalClose, failed, picking;
        string outputRoot;

        internal Studio(bool restore, string guide)
        {
            last = restore;
            guided = guide;
            var customData = Environment.GetEnvironmentVariable("SWPRINT_DATA");
            if (!String.IsNullOrWhiteSpace(customData) && Path.IsPathRooted(customData))
                data = Path.GetFullPath(customData);
            Text = Program.Caption + " · 正在启动";
            Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            AutoScaleMode = AutoScaleMode.None;
            BackColor = Surface;
            StartPosition = FormStartPosition.Manual;
            Rectangle area = Screen.FromPoint(Cursor.Position).WorkingArea;
            Location = area.Location;
            float scale;
            using (Graphics g = CreateGraphics()) scale = g.DpiX / 96f;
            MinimumSize = new Size(Math.Min(1100,area.Width), Math.Min(700,area.Height));
            Size = new Size(Math.Min((int)(1480*scale), (int)(area.Width*.96)),
                            Math.Min((int)(955*scale), (int)(area.Height*.95)));
            Location = new Point(area.Left + (area.Width-Width)/2, area.Top + (area.Height-Height)/2);
            web.Dock = DockStyle.Fill;
            web.DefaultBackgroundColor = BackColor;
            Controls.Add(web);
            splash = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
                Font = new Font("Microsoft YaHei UI", 14), BackColor = Surface, ForeColor = Jade,
                Text = Program.Product + "\n\n正在启动本地工作台…" };
            Controls.Add(splash);
            splash.BringToFront();
            Directory.CreateDirectory(data);
            Shown += Start;
            FormClosing += CheckClose;
        }

        void Log(string text)
        {
            if (String.IsNullOrWhiteSpace(text)) return;
            try
            {
                lock(logLock)
                {
                    string path = Path.Combine(data, "desktop.log");
                    if (File.Exists(path) && new FileInfo(path).Length>2000000)
                        File.WriteAllText(path, "");
                    File.AppendAllText(path, DateTime.Now.ToString("s") + "  " + text + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch { }
        }

        async Task<Uri> StartBackend()
        {
            string app = Path.Combine(root, "app");
            var cfg = new ProcessStartInfo {
                FileName = Path.Combine(root, "runtime", "python.exe"),
                Arguments = "-B -u server.py" + (guided != null ? " --guided " + guided : (last ? " --last" : "")),
                WorkingDirectory = app, UseShellExecute = false, CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden, RedirectStandardOutput = true,
                RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            cfg.EnvironmentVariables["PYTHONUTF8"] = "1";
            cfg.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            worker = new Process { StartInfo = cfg, EnableRaisingEvents = true };
            var hello = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
            worker.ErrorDataReceived += delegate(object _, DataReceivedEventArgs e) { Log(e.Data); };
            worker.OutputDataReceived += delegate(object _, DataReceivedEventArgs e) { hello.TrySetResult(e.Data); };
            worker.Exited += delegate {
                hello.TrySetResult(null);
                try { BeginInvoke((Action)delegate {
                    if (loaded && !closing && !finalClose && !failed)
                        Fail("后台服务已停止。请重新启动工作台，再从最近任务中打开项目。");
                }); } catch (InvalidOperationException) { }
            };
            if (!worker.Start()) throw new IOException("无法启动内置运行环境。");
            if (!group.Attach(worker)) Log("无法绑定作业对象，将在关闭窗口时直接回收后台进程。");
            worker.BeginErrorReadLine();
            worker.BeginOutputReadLine();
            if (await Task.WhenAny(hello.Task, Task.Delay(45000)) != hello.Task)
                throw new TimeoutException("本地服务在 45 秒内没有响应。");
            Uri url;
            if (!Uri.TryCreate(await hello.Task, UriKind.Absolute, out url) ||
                url.Scheme!="http" || url.Host!="127.0.0.1" || url.IsDefaultPort ||
                url.UserInfo.Length>0 || url.Query.Length>0 || url.Fragment.Length>0 ||
                !Regex.IsMatch(url.AbsolutePath, @"^/[A-Za-z0-9_-]{16,128}/$"))
                throw new InvalidOperationException("本地服务未返回有效的启动地址。");
            return url;
        }

        bool IsHome(string source)
        {
            Uri url;
            return home != null && Uri.TryCreate(source, UriKind.Absolute, out url) &&
                   url.Scheme==home.Scheme && url.Host==home.Host && url.Port==home.Port &&
                   url.UserInfo.Length==0 && url.Query.Length==0 &&
                   (url.AbsolutePath==home.AbsolutePath || url.AbsolutePath==home.AbsolutePath+"index.html");
        }

        void FitView()
        {
            if (closing || failed || WindowState==FormWindowState.Minimized || web.IsDisposed || web.CoreWebView2==null) return;
            // Preserve the three-pane workspace on high-DPI laptop displays.
            double scale=Math.Max(1.0, DeviceDpi/96.0);
            double fit=Math.Min(ClientSize.Width/(1080.0*scale),ClientSize.Height/(640.0*scale));
            double zoom=Math.Min(1.0,Math.Max(0.45,fit));
            if (Math.Abs(web.ZoomFactor-zoom)>.002) web.ZoomFactor=zoom;
        }

        async void Start(object sender, EventArgs e)
        {
            try
            {
                home = await StartBackend();
                if (closing || finalClose || IsDisposed) return;
                splash.Text = Program.Product + "\n\n正在准备三维视图…";
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data,"WebView2"));
                if (closing || finalClose || IsDisposed) return;
                await web.EnsureCoreWebView2Async(env);
                if (closing || finalClose || IsDisposed) return;
                CoreWebView2 core = web.CoreWebView2;
                var s = core.Settings;
                s.AreDevToolsEnabled=false;
                s.AreDefaultContextMenusEnabled=false;
                s.AreHostObjectsAllowed=false;
                s.AreBrowserAcceleratorKeysEnabled=false;
                s.IsStatusBarEnabled=false;
                s.IsWebMessageEnabled=true;
                s.IsZoomControlEnabled=false;
                s.IsSwipeNavigationEnabled=false;
                s.IsPasswordAutosaveEnabled=false;
                s.IsGeneralAutofillEnabled=false;
                SizeChanged += delegate { FitView(); };
                DpiChanged += delegate { FitView(); };
                FitView();
                ulong? initialNavigation=null;
                core.NavigationStarting += delegate(object _, CoreWebView2NavigationStartingEventArgs a) {
                    if (!IsHome(a.Uri) || loaded) a.Cancel=true;
                    else initialNavigation=a.NavigationId;
                };
                core.NewWindowRequested += delegate(object _, CoreWebView2NewWindowRequestedEventArgs a) { a.Handled=true; };
                core.PermissionRequested += delegate(object _,CoreWebView2PermissionRequestedEventArgs a) {
                    a.State=CoreWebView2PermissionState.Deny;
                };
                core.DownloadStarting += delegate(object _,CoreWebView2DownloadStartingEventArgs a) { a.Cancel=true; };
                core.WindowCloseRequested += delegate { BeginInvoke((Action)Close); };
                core.WebMessageReceived += Message;
                core.NavigationCompleted += delegate(object _, CoreWebView2NavigationCompletedEventArgs a) {
                    if (closing || finalClose || loaded || a.NavigationId!=initialNavigation) return;
                    if (!a.IsSuccess || !IsHome(core.Source)) {
                        BeginInvoke((Action)delegate { Fail("页面没有载入，请检查本地服务。"); });
                        return;
                    }
                    loaded=true;
                    if (pageReady && !failed) Text = Program.Caption;
                    splash.Visible=false;
                    web.Focus();
                };
                core.ProcessFailed += delegate(object _,CoreWebView2ProcessFailedEventArgs a) {
                    if (a.ProcessFailedKind==CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                        a.ProcessFailedKind==CoreWebView2ProcessFailedKind.RenderProcessExited)
                        BeginInvoke((Action)delegate { Fail("WebView2 进程已退出，请重新启动工作台。"); });
                };
                core.Navigate(home.AbsoluteUri);
            }
            catch (Exception ex)
            {
                Log(ex.ToString());
                if (!IsDisposed && !closing && !finalClose)
                    Fail("启动失败。请检查程序目录及 Microsoft Edge WebView2 运行时。\n" + ex.Message);
            }
        }

        void Fail(string message)
        {
            if (failed || closing || finalClose || IsDisposed) return;
            failed=true;
            Text = Program.Caption + " · 加载失败";
            Log(message);
            MessageBox.Show(this, message + "\n\n日志位于 " + Path.Combine(data,"desktop.log"),
                            Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }

        static string JsonString(string text)
        {
            var b = new StringBuilder("\"");
            foreach(char c in text)
            {
                if (c=='"' || c=='\\') b.Append('\\').Append(c);
                else if (c<32 || c=='\u2028' || c=='\u2029') b.Append("\\u").Append(((int)c).ToString("x4"));
                else b.Append(c);
            }
            return b.Append('"').ToString();
        }

        void Message(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            if (failed || closing || picking || !IsHome(e.Source)) return;
            string command;
            try { command=e.TryGetWebMessageAsString(); }
            catch { return; }
            // The first state request can finish before NavigationCompleted.
            if (command=="ready") {
                pageReady=true;
                if (loaded) Text = Program.Caption;
                return;
            }
            if (!loaded || String.IsNullOrEmpty(command)) return;
            // File dialogs use a nested message loop. Leave the WebView callback before showing one.
            BeginInvoke((Action)delegate {
                if (closing || picking || IsDisposed) return;
                picking=true;
                try
                {
                    if (command.StartsWith("show:",StringComparison.Ordinal)) OpenOutput(command.Substring(5));
                    else if (command.StartsWith("pick:",StringComparison.Ordinal))
                    {
                        string key=command.Substring(5);
                        if (!Regex.IsMatch(key,"^(import|folder|template|out|studio|aiAllow|cache)$")) return;
                        string path=Pick(key);
                        if (String.IsNullOrEmpty(path)) return;
                        web.CoreWebView2.PostWebMessageAsJson("{\"pick\":"+JsonString(key)+",\"path\":"+JsonString(path)+"}");
                    }
                }
                catch (Exception ex)
                {
                    Log(ex.ToString());
                    MessageBox.Show(this, ex.Message,Text,MessageBoxButtons.OK,MessageBoxIcon.Warning);
                }
                finally { picking=false; }
            });
        }

        string Pick(string key)
        {
            if (key=="folder" || key=="out" || key=="aiAllow" || key=="cache")
            {
                using (var d=new FolderBrowserDialog()) {
                    d.Description=key=="cache" ? "为新任务选择位置，将自动创建 PBS R27 工作区 子目录" : key=="aiAllow" ? "选择允许 AI 访问的本地模型目录" : key=="out" ? "选择打印工程的输出目录" : "选择包含模型和装配资料的工程文件夹";
                    d.ShowNewFolderButton=key=="out" || key=="cache";
                    if (key=="out" && outputRoot!=null) d.SelectedPath=outputRoot;
                    if (d.ShowDialog(this)!=DialogResult.OK) return null;
                    if (key=="out") outputRoot=d.SelectedPath;
                    return d.SelectedPath;
                }
            }
            using (var d=new OpenFileDialog())
            {
                d.RestoreDirectory=true;
                d.CheckFileExists=true;
                d.Multiselect=false;
                if (key=="template") {
                    d.Title="选择 Bambu Studio 未切片工程";
                    d.Filter="Bambu Studio 工程 (*.3mf)|*.3mf";
                } else if (key=="studio") {
                    d.Title="定位 Bambu Studio 程序";
                    d.Filter="Bambu Studio (bambu-studio.exe)|bambu-studio.exe";
                    d.FileName="bambu-studio.exe";
                } else {
                    d.Title="导入 Pack and Go 压缩包或单件模型";
                    d.Filter="支持的文件|*.zip;*.step;*.stp;*.stl;*.sldprt|Pack and Go (*.zip)|*.zip|STEP / STL 模型|*.step;*.stp;*.stl|SOLIDWORKS 零件 (*.sldprt)|*.sldprt";
                }
                return d.ShowDialog(this)==DialogResult.OK ? d.FileName : null;
            }
        }

        void OpenOutput(string candidate)
        {
            if (candidate.Length>32760 || !Regex.IsMatch(candidate, @"^[A-Za-z]:[\\/]") ||
                candidate.IndexOf(':',2)>=0) throw new IOException("请选择本地打印输出文件夹。");
            string path=Path.GetFullPath(candidate).TrimEnd('\\');
            if (path.Length<4 || new DriveInfo(path.Substring(0,1)).DriveType==DriveType.Network ||
                !Directory.Exists(path)) throw new DirectoryNotFoundException("找不到本地输出目录。");
            for (var d=new DirectoryInfo(path); d!=null; d=d.Parent)
                if ((d.Attributes & FileAttributes.ReparsePoint)!=0)
                    throw new IOException("请使用本地输出文件夹的实际路径。");
            string basis=Environment.GetEnvironmentVariable("SWPRINT_DATA") ?? data;
            string pref=Path.Combine(basis,"preferences.json");
            if (outputRoot==null && File.Exists(pref))
            {
                Match m=Regex.Match(File.ReadAllText(pref), @"""out""\s*:\s*""((?:[^""\\]|\\.)*)""");
                if (m.Success) outputRoot=Regex.Unescape(m.Groups[1].Value);
            }
            if (!path.Equals(outputRoot,StringComparison.OrdinalIgnoreCase) &&
                !path.Equals(Path.Combine(basis,"exports"),StringComparison.OrdinalIgnoreCase) &&
                !File.Exists(Path.Combine(path,"核对记录.json")) &&
                !File.Exists(Path.Combine(path,"打印任务.txt")))
                throw new IOException("只能打开本程序的本地打印输出目录。");
            Process.Start(new ProcessStartInfo { FileName=path, Verb="open", UseShellExecute=true });
        }

        async void CheckClose(object sender, FormClosingEventArgs e)
        {
            if (finalClose) return;
            e.Cancel=true;
            if (closing || picking) return;
            closing=true;
            bool allow = !loaded || failed;
            if (!allow)
            {
                try
                {
                    string response=await web.CoreWebView2.ExecuteScriptAsync(
                        "typeof window.allowClose === 'function' ? window.allowClose() : null");
                    if (response=="false") { closing=false; return; }
                    allow=response=="true";
                }
                catch (Exception ex) { Log(ex.Message); }
                if (!allow && MessageBox.Show(this,"无法核对未保存的修改。确定退出吗？", Text,
                        MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2)!=DialogResult.Yes)
                { closing=false; return; }
            }
            splash.Text="正在关闭本地服务…";
            splash.Visible=true;
            splash.BringToFront();
            await Task.Run((Action)StopBackend);
            finalClose=true;
            if (!IsDisposed) BeginInvoke((Action)Close);
        }

        void StopBackend()
        {
            if (worker==null) return;
            try
            {
                if (!worker.HasExited && home!=null)
                {
                    var r=(HttpWebRequest)WebRequest.Create(new Uri(home,"shutdown"));
                    r.Method="GET";r.Proxy=null;r.AllowAutoRedirect=false;r.Timeout=1800;
                    r.ReadWriteTimeout=1800;r.KeepAlive=false;
                    using (var response=r.GetResponse()) { }
                }
            }
            catch (Exception ex) { Log(ex.Message); }
            try { if (!worker.WaitForExit(2500)) { worker.Kill();worker.WaitForExit(1000); } }
            catch (Exception ex) { Log(ex.Message); }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                group.Dispose();
                if (worker!=null) { worker.Dispose(); worker=null; }
            }
            base.Dispose(disposing);
        }
    }
}
