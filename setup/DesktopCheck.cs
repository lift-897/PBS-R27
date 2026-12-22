using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace PbsSetup
{
    internal static class DesktopCheck
    {
        // The caller supplies a fresh STA thread. There is no visible window and no
        // connection to the interactive program's local server or profile.
        internal static bool Verify(string root, Action<string> log)
        {
            if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA || Application.MessageLoop)
            {
                log("界面自检需要独立 STA 线程。");
                return false;
            }
            string parent = Path.GetFullPath(Path.GetTempPath());
            string name = "PBS-UI-" + Guid.NewGuid().ToString("N");
            string temp = Path.GetFullPath(Path.Combine(parent, name));
            bool created = false;
            Uri home = null;
            Process server = null;
            try
            {
                if (Directory.Exists(temp)) throw new IOException("自检临时目录已存在。");
                Directory.CreateDirectory(temp);
                created = true;
                var config = new ProcessStartInfo {
                    FileName = Path.Combine(root, "runtime", "python.exe"),
                    WorkingDirectory = Path.Combine(root, "app"),
                    Arguments = "-B -u server.py",
                    UseShellExecute = false, CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardOutput = true, RedirectStandardError = true
                };
                config.EnvironmentVariables["SWPRINT_DATA"] = Path.Combine(temp, "data");
                config.EnvironmentVariables["PBS_NO_UPDATE_CHECK"] = "1";
                config.EnvironmentVariables["PBS_NO_STUDIO_OPEN"] = "1";
                config.EnvironmentVariables["PYTHONUTF8"] = "1";
                config.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                config.EnvironmentVariables["TMP"] = config.EnvironmentVariables["TEMP"] = temp;
                server = Process.Start(config);
                server.BeginErrorReadLine();
                Task<string> line = server.StandardOutput.ReadLineAsync();
                if (!line.Wait(20000)) throw new TimeoutException("本地服务启动超时。");
                string url = line.Result ?? "";
                if (!Regex.IsMatch(url, @"^http://127\.0\.0\.1:[1-9]\d{0,4}/[A-Za-z0-9_-]{16,128}/$"))
                    throw new InvalidDataException("本地服务未返回有效地址。请检查程序目录和运行库。");
                home = new Uri(url);
                log("正在用 WebView2 验证本地工作台首页…");
                CheckPage(home, Path.Combine(temp, "web"));
                if (server.HasExited) throw new InvalidOperationException("本地服务提前结束。");
                return true;
            }
            catch (Exception e)
            {
                log("界面自检失败 · " + e.GetBaseException().Message);
                return false;
            }
            finally
            {
                if (server != null)
                {
                    try
                    {
                        if (home != null && !server.HasExited)
                        {
                            var request = (HttpWebRequest)WebRequest.Create(new Uri(home, "shutdown"));
                            request.Proxy = null;
                            request.AllowAutoRedirect = false;
                            request.Timeout = 2000;
                            using (request.GetResponse()) { }
                        }
                    }
                    catch (WebException) { }
                    try
                    {
                        if (!server.WaitForExit(2500))
                        {
                            server.Kill(); // Only the isolated process started above.
                            server.WaitForExit(1500);
                        }
                    }
                    catch (Exception) { log("自检后台服务关闭时发生异常。"); }
                    server.Dispose();
                }
                // The WebView2 process may briefly retain handles after disposing the control.
                if (created && temp == Path.Combine(parent, name))
                {
                    for (int i = 0; Directory.Exists(temp) && i < 25; i++)
                    {
                        try
                        {
                            if ((File.GetAttributes(temp) & FileAttributes.ReparsePoint) != 0) break;
                            Directory.Delete(temp, true);
                        }
                        catch (IOException) { Thread.Sleep(160); }
                        catch (UnauthorizedAccessException) { Thread.Sleep(160); }
                    }
                    if (Directory.Exists(temp)) log("临时自检缓存仍在使用，未完全清理。");
                }
            }
        }

        private static void CheckPage(Uri home, string profile)
        {
            Exception failure = null;
            bool ok = false;
            using (var context = new ApplicationContext())
            using (var frame = new Form { ShowInTaskbar = false, Width = 1280, Height = 800 })
            using (var web = new WebView2 { Dock = DockStyle.Fill })
            {
                frame.Controls.Add(web);
                // Creating handles alone keeps the form hidden.
                IntPtr handle = frame.Handle;
                handle = web.Handle;
                frame.BeginInvoke((Action)(async delegate {
                    try
                    {
                        Task check = LoadHome(web, home, profile);
                        if (await Task.WhenAny(check, Task.Delay(35000)) != check)
                            throw new TimeoutException("WebView2 未能在 35 秒内显示首页。");
                        await check;
                        ok = true;
                    }
                    catch (Exception e) { failure = e; }
                    finally { context.ExitThread(); }
                }));
                Application.Run(context);
            }
            if (!ok) throw failure ?? new InvalidOperationException("WebView2 检查被中断。");
        }

        private static async Task LoadHome(WebView2 web, Uri home, string profile)
        {
            var env = await CoreWebView2Environment.CreateAsync(null, profile);
            if (!String.Equals(Path.GetFullPath(env.UserDataFolder).TrimEnd('\\'), profile, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("WebView2 未使用独立的临时配置目录。");
            await web.EnsureCoreWebView2Async(env);
            var core = web.CoreWebView2;
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e) {
                e.Cancel = e.Uri != home.AbsoluteUri;
            };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs e) { e.Handled = true; };
            var loaded = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            core.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs e) {
                loaded.TrySetResult(e.IsSuccess);
            };
            core.Navigate(home.AbsoluteUri);
            if (!await loaded.Task) throw new InvalidOperationException("WebView2 无法打开本地页面。");
            const string probe = @"(() => {
                if (document.querySelector('dialog[open]')) return 'error';
                const btn = document.querySelector('#home #sample');
                return !!btn && btn.textContent.includes('试用示例') &&
                    !!document.querySelector('#home #bring') && document.title.includes('PBS R27') &&
                    document.querySelector('.brand-mark').naturalWidth > 0 &&
                    document.querySelector('#working').hidden && !document.querySelector('#home').hidden;
            })()";
            for (int i = 0; i < 80; i++)
            {
                string value = await core.ExecuteScriptAsync(probe);
                if (value == "true") return;
                if (value == "\"error\"") break;
                await Task.Delay(125);
            }
            throw new InvalidOperationException("首页未正常加载「试用示例」，请检查 app 和 runtime 文件夹。");
        }
    }
}
