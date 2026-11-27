using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

static class SetupProgram {
    public static string RootDir {
        get {
            string env = Environment.GetEnvironmentVariable("ENGLISHQUEST_HOME");
            if (string.IsNullOrWhiteSpace(env)) env = Environment.GetEnvironmentVariable("EQ_ROOT");
            if (!string.IsNullOrWhiteSpace(env)) return env.Trim();
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "EnglishQuest");
        }
    }
    public const string VersionLabel = "0.8.1";
    public const string DefaultPrefix = "EnglishQuest-0.8.1-";

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    public static string BuildDefaultDestination() {
        return Path.Combine(
            RootDir,
            "installed",
            DefaultPrefix + Guid.NewGuid().ToString("N").Substring(0, 8)
        );
    }

    public static string ValidateDestination(string dest) {
        if (string.IsNullOrWhiteSpace(dest)) {
            return "请选择安装目录。";
        }
        string full;
        try {
            full = Path.GetFullPath(dest.Trim());
        } catch (Exception) {
            return "路径格式无效。";
        }
        if (Directory.Exists(full)) {
            return "目标目录已存在。";
        }
        return null;
    }

    public static void ExtractArchive(string dest, Action<int, int, string> onProgress) {
        string fullDest = Path.GetFullPath(dest);
        string validation = ValidateDestination(fullDest);
        if (validation != null) {
            throw new IOException(validation);
        }

        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip")) {
            if (stream == null) {
                throw new IOException("缺少安装数据 app.zip。");
            }
            Directory.CreateDirectory(fullDest);
            string destPrefix = fullDest.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
                int total = zip.Entries.Count;
                int done = 0;
                foreach (ZipArchiveEntry entry in zip.Entries) {
                    string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                    string target = Path.GetFullPath(Path.Combine(fullDest, rel));
                    if (!target.StartsWith(destPrefix, StringComparison.OrdinalIgnoreCase)) {
                        throw new IOException("非法文件路径：" + entry.FullName);
                    }
                    if (string.IsNullOrEmpty(entry.Name) ||
                        entry.FullName.EndsWith("/", StringComparison.Ordinal) ||
                        entry.FullName.EndsWith("\\", StringComparison.Ordinal)) {
                        Directory.CreateDirectory(target);
                    } else {
                        string parent = Path.GetDirectoryName(target);
                        if (!string.IsNullOrEmpty(parent)) {
                            Directory.CreateDirectory(parent);
                        }
                        entry.ExtractToFile(target, true);
                    }
                    done++;
                    if (onProgress != null && (done == total || done == 1 || done % 6 == 0)) {
                        onProgress(done, total, entry.FullName);
                    }
                }
            }
        }
    }

    [STAThread]
    static int Main(string[] args) {
        if (args.Length == 2 && args[0] == "--extract") {
            try {
                ExtractArchive(args[1], null);
                return 0;
            } catch (Exception) {
                return 2;
            }
        }

        try { SetProcessDPIAware(); } catch (Exception) { }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        if (args.Length >= 2 && args[0] == "--screenshot") {
            string state = args.Length >= 3 ? args[2] : "ready";
            try {
                using (var form = new SetupForm(BuildDefaultDestination())) {
                    form.ApplyPreviewState(state);
                    form.CaptureToPng(args[1]);
                }
                return 0;
            } catch (Exception) {
                return 3;
            }
        }

        using (var form = new SetupForm(BuildDefaultDestination())) {
            Application.Run(form);
            return form.ExitCode;
        }
    }
}

enum SetupStage {
    Ready,
    Installing,
    Done,
    Error
}

sealed class SetupForm : Form {
    const int BaseW = 520;
    const int BaseH = 288;

    // Quiet, restrained monochrome palette — zero neon, zero gradients, zero clutter
    static readonly Color BgCanvas = Color.FromArgb(12, 14, 18);        // #0c0e12
    static readonly Color BgField = Color.FromArgb(20, 23, 30);         // #14171e
    static readonly Color BgHover = Color.FromArgb(29, 33, 42);         // #1d212a
    static readonly Color BgCloseHover = Color.FromArgb(58, 28, 34);
    static readonly Color LineBorder = Color.FromArgb(34, 39, 49);      // #222731
    static readonly Color LineTrack = Color.FromArgb(28, 32, 41);       // #1c2029
    static readonly Color TextPrimary = Color.FromArgb(242, 244, 247);  // #f2f4f7
    static readonly Color TextSecondary = Color.FromArgb(148, 156, 168);// #949ca8
    static readonly Color TextMuted = Color.FromArgb(98, 106, 119);     // #626a77
    static readonly Color CtaBg = Color.FromArgb(242, 244, 247);        // #f2f4f7
    static readonly Color CtaBgHover = Color.FromArgb(255, 255, 255);
    static readonly Color CtaFg = Color.FromArgb(12, 14, 18);           // #0c0e12
    static readonly Color DangerText = Color.FromArgb(224, 122, 134);   // #e07a86

    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();
    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    readonly float dpiScale;
    readonly string uiFontFamily;
    readonly string monoFontFamily;

    SetupStage stage = SetupStage.Ready;
    string destPath;
    bool launchAfterInstall = true;
    string inlineError = null;
    string errorMessage = null;
    int progressDone = 0;
    int progressTotal = 100;
    string currentEntry = "";
    string hoveredHit = "";
    string pressedHit = "";

    Rectangle rcMin, rcClose;
    Rectangle rcBrowse, rcCheckbox;
    Rectangle rcSecondaryBtn, rcPrimaryBtn;

    public int ExitCode { get; private set; }

    public SetupForm(string initialDest) {
        ExitCode = 1;
        destPath = initialDest;

        using (Graphics g = CreateGraphics()) {
            dpiScale = Math.Max(1.0f, Math.Min(2.0f, g.DpiX / 96.0f));
        }

        uiFontFamily = PickFontFamily(new[] { "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei" });
        monoFontFamily = PickFontFamily(new[] { "Cascadia Mono", "Consolas", "Microsoft YaHei UI" });

        Text = "EnglishQuest " + SetupProgram.VersionLabel;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = BgCanvas;
        ClientSize = new Size(S(BaseW), S(BaseH));
        DoubleBuffered = true;
        KeyPreview = true;
        ShowInTaskbar = true;

        ComputeHitRects();
    }

    static string PickFontFamily(string[] candidates) {
        using (var ifc = new InstalledFontCollection()) {
            foreach (string name in candidates) {
                for (int i = 0; i < ifc.Families.Length; i++) {
                    if (string.Equals(ifc.Families[i].Name, name, StringComparison.OrdinalIgnoreCase)) {
                        return ifc.Families[i].Name;
                    }
                }
            }
        }
        return "Microsoft YaHei UI";
    }

    int S(int px) {
        return (int)Math.Round(px * dpiScale);
    }

    float Sf(float px) {
        return px * dpiScale;
    }

    void ComputeHitRects() {
        rcMin = new Rectangle(S(BaseW - 76), S(10), S(30), S(26));
        rcClose = new Rectangle(S(BaseW - 42), S(10), S(30), S(26));
        rcBrowse = new Rectangle(S(BaseW - 32 - 72), S(130), S(72), S(34));
        rcCheckbox = new Rectangle(S(32), S(186), S(140), S(22));
        rcPrimaryBtn = new Rectangle(S(BaseW - 32 - 88), S(BaseH - 28 - 34), S(88), S(34));
        rcSecondaryBtn = new Rectangle(S(BaseW - 32 - 88 - 10 - 80), S(BaseH - 28 - 34), S(80), S(34));
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        try {
            int dark = 1;
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
            int pref = 2; // DWMWCP_ROUND on Windows 11
            DwmSetWindowAttribute(Handle, 33, ref pref, sizeof(int));
        } catch (Exception) { }
    }

    protected override CreateParams CreateParams {
        get {
            CreateParams cp = base.CreateParams;
            cp.ClassStyle |= 0x00020000; // CS_DROPSHADOW
            return cp;
        }
    }

    public void ApplyPreviewState(string state) {
        string key = (state ?? "ready").Trim().ToLowerInvariant();
        if (key == "installing") {
            stage = SetupStage.Installing;
            progressDone = 148;
            progressTotal = 220;
            currentEntry = "runtime/python312.dll";
        } else if (key == "done") {
            stage = SetupStage.Done;
            progressDone = 220;
            progressTotal = 220;
        } else if (key == "error") {
            stage = SetupStage.Error;
            errorMessage = "安装目录需位于 F:\\英语 内。";
        } else {
            stage = SetupStage.Ready;
        }
    }

    public void CaptureToPng(string path) {
        string dir = Path.GetDirectoryName(Path.GetFullPath(path));
        if (!string.IsNullOrEmpty(dir)) {
            Directory.CreateDirectory(dir);
        }
        using (var bmp = new Bitmap(ClientSize.Width, ClientSize.Height, PixelFormat.Format32bppArgb)) {
            using (Graphics g = Graphics.FromImage(bmp)) {
                RenderSurface(g);
            }
            bmp.Save(path, ImageFormat.Png);
        }
    }

    protected override void OnKeyDown(KeyEventArgs e) {
        base.OnKeyDown(e);
        if (e.KeyCode == Keys.Escape && stage != SetupStage.Installing) {
            Close();
        } else if (e.KeyCode == Keys.Enter) {
            if (stage == SetupStage.Ready) {
                StartInstall();
            } else if (stage == SetupStage.Done) {
                if (launchAfterInstall) {
                    ExitCode = 0;
                    Close();
                } else {
                    LaunchAndClose();
                }
            }
        }
    }

    string HitTest(Point pt) {
        if (rcMin.Contains(pt)) return "min";
        if (rcClose.Contains(pt) && stage != SetupStage.Installing) return "close";

        if (stage == SetupStage.Ready) {
            if (rcBrowse.Contains(pt)) return "browse";
            if (rcCheckbox.Contains(pt)) return "checkbox";
            if (rcSecondaryBtn.Contains(pt)) return "secondary";
            if (rcPrimaryBtn.Contains(pt)) return "primary";
        } else if (stage == SetupStage.Done || stage == SetupStage.Error) {
            if (rcSecondaryBtn.Contains(pt)) return "secondary";
            if (rcPrimaryBtn.Contains(pt)) return "primary";
        }
        return "";
    }

    protected override void OnMouseMove(MouseEventArgs e) {
        base.OnMouseMove(e);
        string hit = HitTest(e.Location);
        if (hit != hoveredHit) {
            hoveredHit = hit;
            Cursor = string.IsNullOrEmpty(hit) ? Cursors.Default : Cursors.Hand;
            Invalidate();
        }
    }

    protected override void OnMouseLeave(EventArgs e) {
        base.OnMouseLeave(e);
        if (!string.IsNullOrEmpty(hoveredHit)) {
            hoveredHit = "";
            Cursor = Cursors.Default;
            Invalidate();
        }
    }

    protected override void OnMouseDown(MouseEventArgs e) {
        base.OnMouseDown(e);
        if (e.Button != MouseButtons.Left) return;
        string hit = HitTest(e.Location);
        if (!string.IsNullOrEmpty(hit)) {
            pressedHit = hit;
            Invalidate();
            return;
        }
        ReleaseCapture();
        SendMessage(Handle, 0xA1, new IntPtr(2), IntPtr.Zero);
    }

    protected override void OnMouseUp(MouseEventArgs e) {
        base.OnMouseUp(e);
        if (e.Button != MouseButtons.Left) return;
        string hit = HitTest(e.Location);
        string prev = pressedHit;
        pressedHit = "";
        Invalidate();
        if (string.IsNullOrEmpty(prev) || prev != hit) return;

        if (hit == "min") {
            WindowState = FormWindowState.Minimized;
        } else if (hit == "close") {
            Close();
        } else if (hit == "browse") {
            PickDestinationFolder();
        } else if (hit == "checkbox") {
            launchAfterInstall = !launchAfterInstall;
            Invalidate();
        } else if (hit == "secondary") {
            if (stage == SetupStage.Ready) {
                ExitCode = 1;
                Close();
            } else if (stage == SetupStage.Done) {
                OpenInstallFolder();
            } else if (stage == SetupStage.Error) {
                stage = SetupStage.Ready;
                errorMessage = null;
                Invalidate();
            }
        } else if (hit == "primary") {
            if (stage == SetupStage.Ready) {
                StartInstall();
            } else if (stage == SetupStage.Done) {
                if (launchAfterInstall) {
                    ExitCode = 0;
                    Close();
                } else {
                    LaunchAndClose();
                }
            } else if (stage == SetupStage.Error) {
                ExitCode = 2;
                Close();
            }
        }
    }

    void PickDestinationFolder() {
        using (var dlg = new FolderBrowserDialog()) {
            dlg.Description = "选择安装目录（位于 F:\\英语 内）";
            string baseParent = Path.Combine(SetupProgram.RootDir, "dist", "installed");
            Directory.CreateDirectory(baseParent);
            dlg.SelectedPath = baseParent;
            dlg.ShowNewFolderButton = true;
            if (dlg.ShowDialog(this) == DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath)) {
                string chosen = dlg.SelectedPath.Trim();
                if (Directory.Exists(chosen)) {
                    chosen = Path.Combine(
                        chosen,
                        SetupProgram.DefaultPrefix + Guid.NewGuid().ToString("N").Substring(0, 6)
                    );
                }
                destPath = chosen;
                inlineError = SetupProgram.ValidateDestination(destPath);
                Invalidate();
            }
        }
    }

    void StartInstall() {
        string validation = SetupProgram.ValidateDestination(destPath);
        if (validation != null) {
            inlineError = validation;
            Invalidate();
            return;
        }

        inlineError = null;
        errorMessage = null;
        progressDone = 0;
        progressTotal = 100;
        currentEntry = "";
        stage = SetupStage.Installing;
        hoveredHit = "";
        Invalidate();

        string targetDest = destPath;
        var worker = new Thread(delegate() {
            try {
                SetupProgram.ExtractArchive(targetDest, delegate(int done, int total, string entryName) {
                    if (IsDisposed) return;
                    try {
                        BeginInvoke((Action)delegate() {
                            if (IsDisposed) return;
                            progressDone = done;
                            progressTotal = Math.Max(1, total);
                            currentEntry = entryName;
                            Invalidate();
                        });
                    } catch (ObjectDisposedException) { }
                    catch (InvalidOperationException) { }
                });
                if (!IsDisposed) {
                    BeginInvoke((Action)delegate() {
                        if (IsDisposed) return;
                        ExitCode = 0;
                        stage = SetupStage.Done;
                        Invalidate();
                        if (launchAfterInstall) {
                            LaunchAppOnly();
                        }
                    });
                }
            } catch (Exception ex) {
                if (!IsDisposed) {
                    BeginInvoke((Action)delegate() {
                        if (IsDisposed) return;
                        ExitCode = 2;
                        errorMessage = ex.Message;
                        stage = SetupStage.Error;
                        Invalidate();
                    });
                }
            }
        });
        worker.IsBackground = true;
        worker.Start();
    }

    void LaunchAppOnly() {
        try {
            string exe = Path.Combine(destPath, "EnglishQuest.exe");
            if (File.Exists(exe)) {
                Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = destPath });
            }
        } catch (Exception) { }
    }

    void LaunchAndClose() {
        LaunchAppOnly();
        ExitCode = 0;
        Close();
    }

    void OpenInstallFolder() {
        try {
            if (Directory.Exists(destPath)) {
                Process.Start(new ProcessStartInfo("explorer.exe", "\"" + destPath + "\"") { UseShellExecute = true });
            }
        } catch (Exception) { }
    }

    protected override void OnPaint(PaintEventArgs e) {
        RenderSurface(e.Graphics);
    }

    void RenderSurface(Graphics g) {
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;

        using (var bgBrush = new SolidBrush(BgCanvas)) {
            g.FillRectangle(bgBrush, 0, 0, ClientSize.Width, ClientSize.Height);
        }
        using (var borderPen = new Pen(LineBorder, 1f)) {
            g.DrawRectangle(borderPen, 0, 0, ClientSize.Width - 1, ClientSize.Height - 1);
        }

        DrawWindowControls(g);
        DrawHeader(g);

        if (stage == SetupStage.Ready) {
            DrawReadyBody(g);
            DrawFooterButtons(g, "取消", "安装", false);
        } else if (stage == SetupStage.Installing) {
            DrawInstallingBody(g);
            DrawFooterButtons(g, null, "安装中…", true);
        } else if (stage == SetupStage.Done) {
            DrawDoneBody(g);
            DrawFooterButtons(g, "打开目录", launchAfterInstall ? "完成" : "启动", false);
        } else {
            DrawErrorBody(g);
            DrawFooterButtons(g, "返回", "关闭", false);
        }
    }

    void DrawWindowControls(Graphics g) {
        if (hoveredHit == "min") {
            FillRoundedRect(g, rcMin, S(6), BgHover);
        }
        using (var pen = new Pen(hoveredHit == "min" ? TextPrimary : TextMuted, Sf(1.4f))) {
            pen.StartCap = LineCap.Round;
            pen.EndCap = LineCap.Round;
            int y = rcMin.Y + rcMin.Height / 2;
            g.DrawLine(pen, rcMin.X + S(10), y, rcMin.Right - S(10), y);
        }

        bool closeEnabled = stage != SetupStage.Installing;
        if (closeEnabled && hoveredHit == "close") {
            FillRoundedRect(g, rcClose, S(6), BgCloseHover);
        }
        Color closeColor = !closeEnabled ? Color.FromArgb(52, 57, 68) : (hoveredHit == "close" ? TextPrimary : TextMuted);
        using (var pen = new Pen(closeColor, Sf(1.4f))) {
            pen.StartCap = LineCap.Round;
            pen.EndCap = LineCap.Round;
            int cx = rcClose.X + rcClose.Width / 2;
            int cy = rcClose.Y + rcClose.Height / 2;
            int d = S(4);
            g.DrawLine(pen, cx - d, cy - d, cx + d, cy + d);
            g.DrawLine(pen, cx + d, cy - d, cx - d, cy + d);
        }
    }

    void DrawHeader(Graphics g) {
        Rectangle icon = new Rectangle(S(32), S(38), S(34), S(34));
        FillRoundedRect(g, icon, S(8), BgField);
        DrawRoundedRect(g, icon, S(8), LineBorder, 1f);

        using (var pen = new Pen(TextPrimary, Sf(1.5f))) {
            pen.StartCap = LineCap.Round;
            pen.EndCap = LineCap.Round;
            pen.LineJoin = LineJoin.Round;
            int ox = icon.X + S(9);
            int oy = icon.Y + S(10);
            g.DrawLine(pen, ox, oy + S(1), ox, oy + S(13));
            g.DrawLine(pen, ox, oy + S(1), ox + S(7), oy);
            g.DrawLine(pen, ox, oy + S(13), ox + S(7), oy + S(12));
            g.DrawLine(pen, ox + S(7), oy, ox + S(7), oy + S(12));
            g.DrawLines(pen, new[] {
                new Point(ox + S(11), oy + S(2)),
                new Point(ox + S(16), oy + S(6)),
                new Point(ox + S(11), oy + S(10))
            });
        }

        using (var titleFont = new Font(uiFontFamily, Sf(19f), FontStyle.Bold, GraphicsUnit.Pixel))
        using (var verFont = new Font(uiFontFamily, Sf(13f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var b1 = new SolidBrush(TextPrimary))
        using (var b2 = new SolidBrush(TextMuted)) {
            string title = "EnglishQuest";
            g.DrawString(title, titleFont, b1, S(78), S(42));
            SizeF sz = g.MeasureString(title, titleFont);
            g.DrawString(SetupProgram.VersionLabel, verFont, b2, S(78) + (int)Math.Ceiling(sz.Width) + S(2), S(48));
        }
    }

    void DrawReadyBody(Graphics g) {
        using (var labelFont = new Font(uiFontFamily, Sf(12f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var pathFont = new Font(monoFontFamily, Sf(11.5f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var b2 = new SolidBrush(TextSecondary))
        using (var b1 = new SolidBrush(TextPrimary))
        using (var bErr = new SolidBrush(DangerText)) {
            g.DrawString("安装位置", labelFont, b2, S(32), S(106));

            Rectangle field = new Rectangle(S(32), S(130), S(BaseW - 64 - 80), S(34));
            FillRoundedRect(g, field, S(7), BgField);
            DrawRoundedRect(g, field, S(7), inlineError != null ? DangerText : LineBorder, 1f);
            using (var sf = new StringFormat {
                Alignment = StringAlignment.Near,
                LineAlignment = StringAlignment.Center,
                Trimming = StringTrimming.EllipsisPath,
                FormatFlags = StringFormatFlags.NoWrap
            }) {
                Rectangle tx = new Rectangle(field.X + S(11), field.Y, field.Width - S(22), field.Height);
                g.DrawString(destPath, pathFont, b1, tx, sf);
            }

            FillRoundedRect(g, rcBrowse, S(7), hoveredHit == "browse" ? BgHover : BgField);
            DrawRoundedRect(g, rcBrowse, S(7), LineBorder, 1f);
            DrawCenteredText(g, "浏览…", labelFont, TextPrimary, rcBrowse);

            if (!string.IsNullOrEmpty(inlineError)) {
                g.DrawString(inlineError, labelFont, bErr, S(32), S(168));
            }

            // Minimal checkbox
            Rectangle box = new Rectangle(S(32), S(189), S(15), S(15));
            FillRoundedRect(g, box, S(4), launchAfterInstall ? TextPrimary : BgField);
            DrawRoundedRect(g, box, S(4), launchAfterInstall ? TextPrimary : LineBorder, 1f);
            if (launchAfterInstall) {
                using (var pen = new Pen(CtaFg, Sf(1.6f))) {
                    pen.StartCap = LineCap.Round;
                    pen.EndCap = LineCap.Round;
                    pen.LineJoin = LineJoin.Round;
                    g.DrawLines(pen, new[] {
                        new Point(box.X + S(3), box.Y + S(7)),
                        new Point(box.X + S(6), box.Y + S(10)),
                        new Point(box.X + S(11), box.Y + S(5))
                    });
                }
            }
            using (var cbBrush = new SolidBrush(hoveredHit == "checkbox" ? TextPrimary : TextSecondary)) {
                g.DrawString("安装后启动", labelFont, cbBrush, S(55), S(188));
            }
        }
    }

    void DrawInstallingBody(Graphics g) {
        int pct = progressTotal > 0 ? Math.Max(0, Math.Min(100, (int)Math.Round(progressDone * 100.0 / progressTotal))) : 0;

        using (var labelFont = new Font(uiFontFamily, Sf(13f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var monoFont = new Font(monoFontFamily, Sf(11f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var b1 = new SolidBrush(TextPrimary))
        using (var b2 = new SolidBrush(TextSecondary))
        using (var b3 = new SolidBrush(TextMuted)) {
            g.DrawString("正在安装…", labelFont, b1, S(32), S(116));
            DrawRightText(g, pct + "%", labelFont, TextSecondary, new Rectangle(S(BaseW - 112), S(116), S(80), S(20)));

            Rectangle track = new Rectangle(S(32), S(148), S(BaseW - 64), S(4));
            FillRoundedRect(g, track, S(2), LineTrack);
            int fillW = Math.Max(pct > 0 ? S(6) : 0, (int)Math.Round(track.Width * (pct / 100.0)));
            if (fillW > 0) {
                FillRoundedRect(g, new Rectangle(track.X, track.Y, Math.Min(track.Width, fillW), track.Height), S(2), TextPrimary);
            }

            if (!string.IsNullOrEmpty(currentEntry)) {
                using (var sf = new StringFormat {
                    Trimming = StringTrimming.EllipsisPath,
                    FormatFlags = StringFormatFlags.NoWrap
                }) {
                    g.DrawString(currentEntry, monoFont, b3, new Rectangle(S(32), S(164), S(BaseW - 64), S(18)), sf);
                }
            }
        }
    }

    void DrawDoneBody(Graphics g) {
        using (var titleFont = new Font(uiFontFamily, Sf(15f), FontStyle.Bold, GraphicsUnit.Pixel))
        using (var monoFont = new Font(monoFontFamily, Sf(11.5f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var b1 = new SolidBrush(TextPrimary))
        using (var b2 = new SolidBrush(TextSecondary)) {
            g.DrawString("安装完成", titleFont, b1, S(32), S(114));

            Rectangle pathBox = new Rectangle(S(32), S(146), S(BaseW - 64), S(34));
            FillRoundedRect(g, pathBox, S(7), BgField);
            DrawRoundedRect(g, pathBox, S(7), LineBorder, 1f);
            using (var sf = new StringFormat {
                Alignment = StringAlignment.Near,
                LineAlignment = StringAlignment.Center,
                Trimming = StringTrimming.EllipsisPath,
                FormatFlags = StringFormatFlags.NoWrap
            }) {
                Rectangle tx = new Rectangle(pathBox.X + S(11), pathBox.Y, pathBox.Width - S(22), pathBox.Height);
                g.DrawString(destPath, monoFont, b2, tx, sf);
            }
        }
    }

    void DrawErrorBody(Graphics g) {
        using (var titleFont = new Font(uiFontFamily, Sf(15f), FontStyle.Bold, GraphicsUnit.Pixel))
        using (var msgFont = new Font(uiFontFamily, Sf(12.5f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var b1 = new SolidBrush(TextPrimary))
        using (var bErr = new SolidBrush(DangerText)) {
            g.DrawString("安装失败", titleFont, b1, S(32), S(114));
            Rectangle rc = new Rectangle(S(32), S(146), S(BaseW - 64), S(64));
            g.DrawString(errorMessage ?? "发生未知错误。", msgFont, bErr, rc);
        }
    }

    void DrawFooterButtons(Graphics g, string secondaryText, string primaryText, bool primaryDisabled) {
        using (var secFont = new Font(uiFontFamily, Sf(12.5f), FontStyle.Regular, GraphicsUnit.Pixel))
        using (var priFont = new Font(uiFontFamily, Sf(12.5f), FontStyle.Bold, GraphicsUnit.Pixel)) {
            if (!string.IsNullOrEmpty(secondaryText)) {
                FillRoundedRect(g, rcSecondaryBtn, S(7), hoveredHit == "secondary" ? BgHover : BgCanvas);
                DrawRoundedRect(g, rcSecondaryBtn, S(7), LineBorder, 1f);
                DrawCenteredText(g, secondaryText, secFont, hoveredHit == "secondary" ? TextPrimary : TextSecondary, rcSecondaryBtn);
            }

            if (!string.IsNullOrEmpty(primaryText)) {
                if (primaryDisabled) {
                    FillRoundedRect(g, rcPrimaryBtn, S(7), BgField);
                    DrawCenteredText(g, primaryText, secFont, TextMuted, rcPrimaryBtn);
                } else {
                    FillRoundedRect(g, rcPrimaryBtn, S(7), hoveredHit == "primary" ? CtaBgHover : CtaBg);
                    DrawCenteredText(g, primaryText, priFont, CtaFg, rcPrimaryBtn);
                }
            }
        }
    }

    static GraphicsPath CreateRoundedPath(Rectangle rect, int radius) {
        var path = new GraphicsPath();
        int d = Math.Max(2, radius * 2);
        if (d > rect.Width) d = rect.Width;
        if (d > rect.Height) d = rect.Height;
        path.AddArc(rect.X, rect.Y, d, d, 180, 90);
        path.AddArc(rect.Right - d, rect.Y, d, d, 270, 90);
        path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90);
        path.AddArc(rect.X, rect.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    static void FillRoundedRect(Graphics g, Rectangle rect, int radius, Color color) {
        using (GraphicsPath path = CreateRoundedPath(rect, radius))
        using (var brush = new SolidBrush(color)) {
            g.FillPath(brush, path);
        }
    }

    static void DrawRoundedRect(Graphics g, Rectangle rect, int radius, Color color, float width) {
        using (GraphicsPath path = CreateRoundedPath(rect, radius))
        using (var pen = new Pen(color, width)) {
            g.DrawPath(pen, path);
        }
    }

    static void DrawCenteredText(Graphics g, string text, Font font, Color color, Rectangle rect) {
        using (var brush = new SolidBrush(color))
        using (var sf = new StringFormat {
            Alignment = StringAlignment.Center,
            LineAlignment = StringAlignment.Center,
            FormatFlags = StringFormatFlags.NoWrap
        }) {
            g.DrawString(text, font, brush, rect, sf);
        }
    }

    static void DrawRightText(Graphics g, string text, Font font, Color color, Rectangle rect) {
        using (var brush = new SolidBrush(color))
        using (var sf = new StringFormat {
            Alignment = StringAlignment.Far,
            LineAlignment = StringAlignment.Center,
            FormatFlags = StringFormatFlags.NoWrap
        }) {
            g.DrawString(text, font, brush, rect, sf);
        }
    }
}
