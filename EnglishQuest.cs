using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

// EnglishQuest Native WebView2 Desktop Shell
// Hosts the local UI directly inside a native Win32/WinForms window via embedded Edge WebView2.
// Zero external browser process, zero Edge handoff disconnects, deterministic backend lifecycle.
sealed class LauncherForm : Form {
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    readonly WebView2 webView = new WebView2();
    readonly string url;
    readonly string userDataFolder;
    readonly Process backend;
    readonly System.Windows.Forms.Timer healthTimer = new System.Windows.Forms.Timer { Interval = 2000 };

    public LauncherForm(string targetUrl, string cacheDir, Process backendProc) {
        url = targetUrl;
        userDataFolder = cacheDir;
        backend = backendProc;

        Text = "EnglishQuest";
        BackColor = Color.FromArgb(8, 10, 14);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(960, 620);

        Rectangle wa = Screen.PrimaryScreen.WorkingArea;
        int w = Math.Min(1440, Math.Max(960, (int)(wa.Width * 0.90)));
        int h = Math.Min(900, Math.Max(620, (int)(wa.Height * 0.90)));
        Size = new Size(w, h);

        webView.Dock = DockStyle.Fill;
        webView.DefaultBackgroundColor = Color.FromArgb(8, 10, 14);
        Controls.Add(webView);

        Load += OnFormLoad;
        healthTimer.Tick += delegate {
            if (backend != null && backend.HasExited && !IsDisposed) {
                healthTimer.Stop();
                Close();
            }
        };
        healthTimer.Start();
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        try {
            int dark = 1;
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
        } catch (Exception) { }
    }

    async void OnFormLoad(object sender, EventArgs e) {
        try {
            EnglishQuestLauncher.Log("OnFormLoad start, cache=" + userDataFolder);
            Directory.CreateDirectory(userDataFolder);
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, userDataFolder, null);
            EnglishQuestLauncher.Log("CoreWebView2Environment created");
            if (IsDisposed) return;
            await webView.EnsureCoreWebView2Async(env);
            EnglishQuestLauncher.Log("EnsureCoreWebView2Async done");
            if (IsDisposed || webView.CoreWebView2 == null) return;

            CoreWebView2Settings s = webView.CoreWebView2.Settings;
            s.IsStatusBarEnabled = false;
            s.IsZoomControlEnabled = false;
            s.AreDefaultContextMenusEnabled = false;
            s.AreDevToolsEnabled = false;

            webView.CoreWebView2.NewWindowRequested += delegate(object ws, CoreWebView2NewWindowRequestedEventArgs args) {
                args.Handled = true;
                if (!string.IsNullOrEmpty(args.Uri)) {
                    try {
                        Process.Start(new ProcessStartInfo(args.Uri) { UseShellExecute = true });
                    } catch (Exception) { }
                }
            };

            webView.Source = new Uri(url);
            EnglishQuestLauncher.Log("Navigated to " + url);
        } catch (Exception ex) {
            EnglishQuestLauncher.Log("OnFormLoad ERROR: " + ex.ToString());
            if (!IsDisposed) {
                MessageBox.Show(
                    "无法初始化内嵌 WebView2 视图：" + ex.Message + "\n请确认系统已安装 Microsoft Edge WebView2 Runtime。",
                    "EnglishQuest",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                Close();
            }
        }
    }

    protected override void OnFormClosed(FormClosedEventArgs e) {
        healthTimer.Stop();
        try { webView.Dispose(); } catch (Exception) { }
        base.OnFormClosed(e);
    }
}

static class EnglishQuestLauncher {
    const string Authority = "http://127.0.0.1:17842";
    static string logPath = "";

    public static void Log(string msg) {
        if (string.IsNullOrEmpty(logPath)) return;
        try {
            File.AppendAllText(logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + msg + "\r\n", Encoding.UTF8);
        } catch (Exception) { }
    }

    delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    static void FocusExistingWindow() {
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            if (!IsWindowVisible(hWnd)) return true;
            var sb = new StringBuilder(128);
            if (GetWindowText(hWnd, sb, sb.Capacity) > 0 &&
                string.Equals(sb.ToString(), "EnglishQuest", StringComparison.OrdinalIgnoreCase)) {
                if (IsIconic(hWnd)) ShowWindow(hWnd, 9); // SW_RESTORE
                SetForegroundWindow(hWnd);
                return false;
            }
            return true;
        }, IntPtr.Zero);
    }

    static bool WaitForBackend(Process backend, int timeoutMs) {
        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < timeoutMs) {
            if (backend.HasExited) return false;
            try {
                using (var wc = new WebClient { Proxy = null }) {
                    string resp = wc.DownloadString(Authority + "/v07/ping");
                    if (resp != null && resp.Contains("\"ok\"")) return true;
                }
            } catch (WebException) { }
            Thread.Sleep(120);
        }
        return false;
    }

    [STAThread]
    static int Main() {
        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string root = Environment.GetEnvironmentVariable("ENGLISHQUEST_TEST_ROOT");
        if (string.IsNullOrEmpty(root)) root = Environment.GetEnvironmentVariable("ENGLISHQUEST_HOME");
        if (string.IsNullOrEmpty(root)) root = Environment.GetEnvironmentVariable("EQ_ROOT");
        if (string.IsNullOrEmpty(root)) root = appDir;
        bool noWindow = Environment.GetEnvironmentVariable("ENGLISHQUEST_NO_BROWSER") == "1";
        try {
            string logDir = Path.Combine(root, "logs");
            Directory.CreateDirectory(logDir);
            logPath = Path.Combine(logDir, "launcher-webview2.log");
        } catch (Exception) { }
        Log("Main start appDir=" + appDir + " root=" + root);

        bool createdNew;
        string mutexName = "Local\\EnglishQuestV07Launcher_" + Math.Abs(root.ToLowerInvariant().GetHashCode());
        using (var singleInstance = new Mutex(true, mutexName, out createdNew)) {
            if (!createdNew) {
                if (!noWindow) FocusExistingWindow();
                return 0;
            }

            string py = Path.Combine(appDir, "runtime", "python.exe");
            if (!File.Exists(py)) {
                MessageBox.Show("缺少嵌入式 Python 运行时：" + py, "EnglishQuest", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }

            var psi = new ProcessStartInfo(py, "-B server.py --standalone --launcher-owned --no-browser") {
                WorkingDirectory = appDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["TEMP"] = Path.Combine(root, "temp");
            psi.EnvironmentVariables["TMP"] = Path.Combine(root, "temp");
            Directory.CreateDirectory(Path.Combine(root, "temp"));

            Process backend = Process.Start(psi);
            if (backend == null) {
                MessageBox.Show("无法启动 EnglishQuest 内部服务。", "EnglishQuest", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 3;
            }

            try {
                Log("Waiting for backend...");
                if (!WaitForBackend(backend, 12000)) {
                    Log("Backend timeout!");
                    MessageBox.Show("EnglishQuest 内部服务启动超时，请检查 F 盘日志。", "EnglishQuest", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return 4;
                }
                Log("Backend ready!");

                if (noWindow) {
                    backend.WaitForExit();
                    return 0;
                }

                try { SetProcessDPIAware(); } catch (Exception) { }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                string cacheDir = Path.Combine(root, "cache", "webview2-launcher");
                Log("Creating LauncherForm...");
                using (var form = new LauncherForm(Authority + "/", cacheDir, backend)) {
                    Application.Run(form);
                }
                Log("LauncherForm closed cleanly.");
            } catch (Exception ex) {
                Log("Main ERROR: " + ex.ToString());
                MessageBox.Show("启动失败：" + ex.Message, "EnglishQuest", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 5;
            } finally {
                try { backend.StandardInput.Close(); } catch (Exception) { }
                if (!backend.HasExited) {
                    if (!backend.WaitForExit(2500)) {
                        try { backend.Kill(); } catch (Exception) { }
                    }
                }
                backend.Dispose();
            }
            return 0;
        }
    }
}
