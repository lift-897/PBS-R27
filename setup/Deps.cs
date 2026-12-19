using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;
using Microsoft.Win32;

namespace PbsSetup
{
    // Windows x64. Detection is read-only and never starts an installer.
    internal static class Deps
    {
        const string WebKey = @"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
        const string VcKey = @"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64";
        const string NetKey = @"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full";

        internal static string Page(string id)
        {
            switch (id)
            {
                case "net": return "https://dotnet.microsoft.com/zh-cn/download/dotnet-framework/net48";
                case "vc": return "https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist?view=msvc-170";
                case "web": return "https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/#download";
                default: throw new ArgumentException("未知运行库", "id");
            }
        }

        static object Read(RegistryHive hive, RegistryView view, string path, string value)
        {
            using (RegistryKey root = RegistryKey.OpenBaseKey(hive, view))
            using (RegistryKey item = root.OpenSubKey(path, false))
                return item == null ? null : item.GetValue(value, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
        }

        static bool Evergreen(RegistryHive hive, RegistryView view)
        {
            string text = Read(hive, view, WebKey, "pv") as string;
            Version parsed;
            return text != null && Version.TryParse(text.TrimEnd('\0'), out parsed) && parsed.Major > 0;
        }

        internal static bool Has(string id)
        {
            const RegistryHive machine = RegistryHive.LocalMachine;
            const RegistryView x64 = RegistryView.Registry64;
            const RegistryView x86 = RegistryView.Registry32;
            switch (id)
            {
                case "net":
                    return Convert.ToInt32(Read(machine, x64, NetKey, "Release")) >= 528040;
                case "web":
                    return Evergreen(RegistryHive.CurrentUser, x64) || Evergreen(machine, x86);
                case "vc":
                    bool found = Object.Equals(Read(machine, x64, VcKey, "Installed"), 1)
                              || Object.Equals(Read(machine, x86, VcKey, "Installed"), 1);
                    if (!found) return false;
                    foreach (string file in new[] { "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll" })
                        if (!File.Exists(Path.Combine(Environment.SystemDirectory, file))) return false;
                    return true;
                default: throw new ArgumentException("未知运行库", "id");
            }
        }

        static Uri Source(string id)
        {
            switch (id)
            {
                case "net": return new Uri("https://go.microsoft.com/fwlink/?LinkId=2088631");
                case "vc": return new Uri("https://aka.ms/vc14/vc_redist.x64.exe");
                case "web": return new Uri("https://go.microsoft.com/fwlink/p/?LinkId=2124703");
                default: throw new ArgumentException("未知运行库", "id");
            }
        }

        static bool MicrosoftUri(Uri url)
        {
            return url.Scheme == Uri.UriSchemeHttps && url.IsDefaultPort &&
                   url.UserInfo.Length == 0 && (url.Host == "aka.ms" || url.Host == "go.microsoft.com"
                   || url.Host == "download.microsoft.com" || url.Host == "download.visualstudio.microsoft.com"
                   || url.Host.EndsWith(".delivery.mp.microsoft.com", StringComparison.OrdinalIgnoreCase));
        }

        static void Fetch(Uri url, string file)
        {
            const int limit = 180 * 1024 * 1024;
            Stopwatch clock = Stopwatch.StartNew();
            for (int hop = 0; hop <= 6; ++hop)
            {
                if (!MicrosoftUri(url)) throw new InvalidDataException("地址不在微软运行库下载列表中。");
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.AllowAutoRedirect = false;
                request.Timeout = 30000;
                request.ReadWriteTimeout = 30000;
                request.UserAgent = "PBS-R27-Setup/1.0";
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    int code = (int)response.StatusCode;
                    if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308)
                    {
                        url = new Uri(url, response.Headers[HttpResponseHeader.Location]);
                        continue;
                    }
                    if (code != 200 || response.ContentLength > limit)
                        throw new InvalidDataException("微软下载服务未返回可用的安装包。");
                    using (var input = response.GetResponseStream())
                    using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        byte[] buffer = new byte[65536];
                        int count;
                        while ((count = input.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            if (output.Length + count > limit) throw new InvalidDataException("下载文件过大。");
                            if (clock.Elapsed.TotalMinutes > 12) throw new TimeoutException("下载超时。");
                            output.Write(buffer, 0, count);
                        }
                        if (output.Length == 0 || (response.ContentLength >= 0 && output.Length != response.ContentLength))
                            throw new InvalidDataException("安装包下载不完整。");
                    }
                    return;
                }
            }
            throw new InvalidDataException("微软下载服务重定向过多。");
        }

        // Read the publisher from the signer Windows actually verified.
        [StructLayout(LayoutKind.Sequential)]
        struct TrustFile
        {
            internal uint size;
            internal IntPtr path, file, knownSubject;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct TrustData
        {
            internal uint size;
            internal IntPtr policy, sip;
            internal uint ui, revocation, choice;
            internal IntPtr info;
            internal uint action;
            internal IntPtr state, url;
            internal uint flags, context;
            internal IntPtr settings;
        }

        [DllImport("wintrust.dll", ExactSpelling = true)]
        static extern int WinVerifyTrust(IntPtr hwnd, ref Guid action, ref TrustData data);
        [DllImport("wintrust.dll", ExactSpelling = true)]
        static extern IntPtr WTHelperProvDataFromStateData(IntPtr state);
        [DllImport("wintrust.dll", ExactSpelling = true)]
        static extern IntPtr WTHelperGetProvSignerFromChain(IntPtr data, uint index, bool counterSigner, uint counterIndex);
        [DllImport("wintrust.dll", ExactSpelling = true)]
        static extern IntPtr WTHelperGetProvCertFromChain(IntPtr signer, uint index);

        static bool MicrosoftSigned(string file)
        {
            Guid policy = new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE"); // WINTRUST_ACTION_GENERIC_VERIFY_V2
            TrustFile item = new TrustFile { size = (uint)Marshal.SizeOf(typeof(TrustFile)) };
            TrustData data = new TrustData {
                size = (uint)Marshal.SizeOf(typeof(TrustData)), ui = 2, choice = 1, action = 1,
                revocation = 1, flags = 0x80 // WTD_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT
            };
            try
            {
                item.path = Marshal.StringToCoTaskMemUni(file);
                data.info = Marshal.AllocCoTaskMem((int)item.size);
                Marshal.StructureToPtr(item, data.info, false);
                if (WinVerifyTrust(new IntPtr(-1), ref policy, ref data) != 0 || data.state == IntPtr.Zero) return false;
                IntPtr provider = WTHelperProvDataFromStateData(data.state);
                if (provider == IntPtr.Zero) return false;
                IntPtr signer = WTHelperGetProvSignerFromChain(provider, 0, false, 0);
                if (signer == IntPtr.Zero) return false;
                IntPtr cert = WTHelperGetProvCertFromChain(signer, 0);
                // CRYPT_PROVIDER_CERT starts with DWORD cbStruct and an aligned PCCERT_CONTEXT.
                if (cert == IntPtr.Zero || Marshal.ReadInt32(cert) < 2 * IntPtr.Size) return false;
                IntPtr context = Marshal.ReadIntPtr(cert, IntPtr.Size);
                if (context == IntPtr.Zero) return false;
                var leaf = new X509Certificate2(context);
                try { return leaf.GetNameInfo(X509NameType.SimpleName, false) == "Microsoft Corporation"; }
                finally { leaf.Reset(); }
            }
            finally
            {
                if (data.state != IntPtr.Zero)
                {
                    data.action = 2;
                    WinVerifyTrust(new IntPtr(-1), ref policy, ref data);
                }
                Marshal.FreeCoTaskMem(data.info);
                Marshal.FreeCoTaskMem(item.path);
            }
        }

        // The caller has obtained consent and runs this on a worker thread.
        // Keep the normal interactive Microsoft installer, including its own prompts.
        internal static int Install(string id, Action<string> status)
        {
            if (Has(id)) return 0;
            string manual = Page(id);
            string dir = Path.Combine(Path.GetTempPath(), "PBS-" + Guid.NewGuid().ToString("N"));
            string file = Path.Combine(dir, id == "vc" ? "vc_redist.x64.exe" :
                id == "net" ? "NDP48-x86-x64-AllOS-ENU.exe" : "MicrosoftEdgeWebview2Setup.exe");
            try
            {
                Directory.CreateDirectory(dir);
                status("正在从微软官网下载运行库。");
                SecurityProtocolType saved = ServicePointManager.SecurityProtocol;
                try
                {
                    if ((int)saved != 0) ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072;
                    Fetch(Source(id), file);
                }
                finally { ServicePointManager.SecurityProtocol = saved; }
                status("正在验证微软数字签名和发布者。");
                using (FileStream guard = File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    if (!MicrosoftSigned(file))
                        throw new InvalidDataException("无法确认 Microsoft Corporation 的有效数字签名。已停止安装。");
                    status("请在微软安装窗口中完成操作。");
                    var start = new ProcessStartInfo(file) { UseShellExecute = true, WorkingDirectory = dir };
                    using (Process installer = Process.Start(start))
                    {
                        if (installer == null) throw new InvalidOperationException("未获得安装进程。");
                        installer.WaitForExit();
                        return installer.ExitCode;
                    }
                }
            }
            catch (Exception ex)
            {
                throw new InvalidOperationException(ex.Message + "\n可从微软官网手动安装，完成后重新检测。\n" + manual, ex);
            }
            finally
            {
                try { File.Delete(file); Directory.Delete(dir, false); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }
}
