using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Speech.Synthesis;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// --- Shared Win32 Non-Activating Overlay Base (Zero ClipCursor, Zero Global Hooks, Zero Cross-Process Owner) ---
abstract class NonActivatingOverlay : Form {
    [DllImport("user32")] protected static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int height, uint flags);
    [DllImport("user32")] protected static extern bool SetWindowDisplayAffinity(IntPtr h, uint affinity);

    protected NonActivatingOverlay() {
        ShowInTaskbar = false;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        TopMost = true;
        DoubleBuffered = true;
    }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        try { SetWindowDisplayAffinity(Handle, 0x00000011); } // WDA_EXCLUDEFROMCAPTURE
        catch (EntryPointNotFoundException) { }
        catch (System.ComponentModel.Win32Exception) { }
    }
    protected override CreateParams CreateParams {
        get {
            var p = base.CreateParams;
            p.ExStyle |= 0x08000000 | 0x00000080; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            return p;
        }
    }
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x0021) { m.Result = new IntPtr(3); return; } // WM_MOUSEACTIVATE -> MA_NOACTIVATE
        base.WndProc(ref m);
    }
}

// --- True Per-Pixel Alpha Layered Overlay via Win32 UpdateLayeredWindow (Zero Box, Zero TransparencyKey) ---
abstract class LayeredAlphaOverlay : NonActivatingOverlay {
    [StructLayout(LayoutKind.Sequential)] struct WinPt { public int x, y; }
    [StructLayout(LayoutKind.Sequential)] struct WinSz { public int cx, cy; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)] struct BlendFunc {
        public byte BlendOp, BlendFlags, SourceConstantAlpha, AlphaFormat;
    }
    [DllImport("user32", SetLastError = true)] static extern bool UpdateLayeredWindow(
        IntPtr hwnd, IntPtr hdcDst, ref WinPt pptDst, ref WinSz psize, IntPtr hdcSrc, ref WinPt pptSrc, int crKey, ref BlendFunc pblend, int dwFlags);
    [DllImport("user32")] static extern IntPtr GetDC(IntPtr hWnd);
    [DllImport("user32")] static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);
    [DllImport("gdi32")] static extern IntPtr CreateCompatibleDC(IntPtr hDC);
    [DllImport("gdi32")] static extern bool DeleteDC(IntPtr hdc);
    [DllImport("gdi32")] static extern IntPtr SelectObject(IntPtr hDC, IntPtr hObject);
    [DllImport("gdi32")] static extern bool DeleteObject(IntPtr hObject);

    protected override CreateParams CreateParams {
        get {
            var p = base.CreateParams;
            // WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            // 100% click-through drawing surface: NEVER blocks or intercepts game mouse movement!
            p.ExStyle |= 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080;
            return p;
        }
    }

    protected int lastUlwErr = 0;
    protected bool lastUlwOk = false;

    protected void PresentLayered(Bitmap bmp, Point screenPos, byte masterAlpha = 255) {
        if (bmp == null || bmp.Width <= 0 || bmp.Height <= 0 || IsDisposed) return;
        if (!IsHandleCreated) { var _ = Handle; }
        if (!Visible) {
            Show();
        }
        IntPtr screenDc = GetDC(IntPtr.Zero);
        IntPtr memDc = CreateCompatibleDC(screenDc);
        IntPtr hBmp = IntPtr.Zero, oldBmp = IntPtr.Zero;
        try {
            hBmp = bmp.GetHbitmap(Color.FromArgb(0));
            oldBmp = SelectObject(memDc, hBmp);
            var dst = new WinPt { x = screenPos.X, y = screenPos.Y };
            var sz = new WinSz { cx = bmp.Width, cy = bmp.Height };
            var src = new WinPt { x = 0, y = 0 };
            var blend = new BlendFunc { BlendOp = 0, BlendFlags = 0, SourceConstantAlpha = masterAlpha, AlphaFormat = 1 }; // AC_SRC_ALPHA
            lastUlwOk = UpdateLayeredWindow(Handle, screenDc, ref dst, ref sz, memDc, ref src, 0, ref blend, 2); // ULW_ALPHA
            lastUlwErr = lastUlwOk ? 0 : Marshal.GetLastWin32Error();
            SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x0013); // Always assert HWND_TOPMOST | NOACTIVATE | NOMOVE | NOSIZE
        } finally {
            if (oldBmp != IntPtr.Zero) SelectObject(memDc, oldBmp);
            if (hBmp != IntPtr.Zero) DeleteObject(hBmp);
            DeleteDC(memDc);
            ReleaseDC(IntPtr.Zero, screenDc);
        }
    }
}

// --- Read-Only In-Memory Font Extractor for Narcissu arc1.nsa (fonts\face0.ttf -> Bitstream Charter) ---
static class NarcissuFontLoader {
    static PrivateFontCollection pfc;
    static FontFamily loadedFamily;
    static IntPtr memPtr = IntPtr.Zero;

    public static FontFamily LoadFromGameDir(string gameDir) {
        if (loadedFamily != null) return loadedFamily;
        try {
            string nsaPath = Path.Combine(gameDir, "arc1.nsa");
            if (!File.Exists(nsaPath)) return null;
            using (var fs = File.OpenRead(nsaPath))
            using (var br = new BinaryReader(fs)) {
                byte[] hdr = br.ReadBytes(6);
                if (hdr.Length < 6) return null;
                int count = (hdr[0] << 8) | hdr[1];
                uint baseOff = ((uint)hdr[2] << 24) | ((uint)hdr[3] << 16) | ((uint)hdr[4] << 8) | hdr[5];
                for (int i = 0; i < count; i++) {
                    var nb = new List<byte>(32);
                    byte b;
                    while (fs.Position < fs.Length && (b = br.ReadByte()) != 0) nb.Add(b);
                    byte[] meta = br.ReadBytes(13);
                    if (meta.Length < 13) break;
                    byte comp = meta[0];
                    uint off = ((uint)meta[1] << 24) | ((uint)meta[2] << 16) | ((uint)meta[3] << 8) | meta[4];
                    uint clen = ((uint)meta[5] << 24) | ((uint)meta[6] << 16) | ((uint)meta[7] << 8) | meta[8];
                    string name = Encoding.ASCII.GetString(nb.ToArray());
                    if (comp == 0 && String.Equals(name, @"fonts\face0.ttf", StringComparison.OrdinalIgnoreCase) && clen > 1000 && clen < 2000000) {
                        fs.Seek(baseOff + off, SeekOrigin.Begin);
                        byte[] ttf = br.ReadBytes((int)clen);
                        memPtr = Marshal.AllocCoTaskMem(ttf.Length);
                        Marshal.Copy(ttf, 0, memPtr, ttf.Length);
                        pfc = new PrivateFontCollection();
                        pfc.AddMemoryFont(memPtr, ttf.Length);
                        if (pfc.Families.Length > 0) loadedFamily = pfc.Families[0];
                        return loadedFamily;
                    }
                }
            }
        } catch (Exception) { }
        return null;
    }

    public static Font CreateDialogueFont(string gameDir, float pxSize) {
        var fam = LoadFromGameDir(gameDir);
        if (fam != null) return new Font(fam, pxSize, FontStyle.Regular, GraphicsUnit.Pixel);
        return new Font("Georgia", pxSize, FontStyle.Regular, GraphicsUnit.Pixel);
    }
}

// --- Form 2: Two-Level Adaptive Popover (Compact Hover Card + Expandable Detail Panel + Smart 4-Direction Positioning) ---
sealed class ImmersivePopover : NonActivatingOverlay {
    static readonly Color Bg = Color.FromArgb(16, 18, 24);
    static readonly Color CardBg = Color.FromArgb(24, 27, 35);
    static readonly Color BorderCol = Color.FromArgb(46, 36, 42);
    static readonly Color CtaBg = Color.FromArgb(242, 244, 247);
    static readonly Color CtaFg = Color.FromArgb(12, 14, 18);
    static readonly Color Crimson = Color.FromArgb(216, 104, 120);
    static readonly Color RedSoft = Color.FromArgb(224, 134, 144);
    static readonly Color Mint = Color.FromArgb(143, 194, 163);
    static readonly Color Gold = Color.FromArgb(214, 162, 86);
    static readonly Color Muted = Color.FromArgb(148, 156, 168);
    static readonly TextFormatFlags Flags = TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    public struct BreakdownItem { public string Word, Phonetic, Role, Meaning; }
    public Action<string> OnAction;
    public Action<bool> OnHoverChanged;
    readonly Dictionary<string, Rectangle> buttons = new Dictionary<string, Rectangle>();
    readonly System.Windows.Forms.Timer fadeTimer = new System.Windows.Forms.Timer { Interval = 16 };
    double targetAlpha = 0.92;
    int scrollY = 0, maxScrollY = 0;
    float dpiScale = 1.0f;

    int S(int px) { return (int)Math.Round(px * dpiScale); }

    void RefreshDpi() {
        try {
            using (var g = CreateGraphics()) dpiScale = Math.Max(1.0f, Math.Min(2.5f, g.DpiX / 96.0f));
        } catch (Exception) { dpiScale = 1.0f; }
    }

    public string HeaderTitle = "";
    public string PhoneticLine = "";
    public string PosText = "";
    public string CompactMeaning = "";
    public string TopCollocation = "";
    public string QueryBadge = "";
    public string SubtitleLine = "";
    public string BodyText = "";
    public string Toast = "";
    public string ActiveTab = "sense"; // sense | context | grammar
    public bool Favorited = false;
    public bool Locked = false;
    public bool Expanded = false;
    public bool IsPhraseCard = false;
    public bool MouseInside { get; private set; }
    public bool OverlapsSafeArea { get; private set; }
    public string ChosenPlacement { get; private set; }
    public float FontPt = 10f;
    public List<BreakdownItem> Breakdown = new List<BreakdownItem>();
    public List<KeyValuePair<string, string>> ColorSegments = new List<KeyValuePair<string, string>>();

    public ImmersivePopover() {
        Text = "EnglishQuest Popover";
        ChosenPlacement = "above";
        BackColor = Bg;
        ForeColor = Color.WhiteSmoke;
        Font = new Font("Microsoft YaHei UI", 9.5f);
        fadeTimer.Tick += (s, e) => {
            double diff = targetAlpha - Opacity;
            if (Math.Abs(diff) < 0.08) {
                Opacity = targetAlpha;
                fadeTimer.Stop();
                if (targetAlpha <= 0.01) Hide();
            } else {
                Opacity = Math.Max(0.0, Math.Min(1.0, Opacity + Math.Sign(diff) * 0.14));
            }
        };
    }

    protected override void OnMouseEnter(EventArgs e) {
        base.OnMouseEnter(e);
        MouseInside = true;
        if (OnHoverChanged != null) OnHoverChanged(true);
    }

    protected override void OnMouseLeave(EventArgs e) {
        base.OnMouseLeave(e);
        if (!ClientRectangle.Contains(PointToClient(Cursor.Position))) {
            MouseInside = false;
            if (OnHoverChanged != null) OnHoverChanged(false);
        }
    }

    public static Rectangle ComputeSmartBounds(
        Size desiredSize,
        Rectangle anchorScreen,
        Rectangle dialogueSafeArea,
        Rectangle gameClientScreen,
        Rectangle screenWork,
        string positionPref,
        out string placement,
        out bool overlaps
    ) {
        int margin = 8;
        int gap = 10;
        int w = Math.Min(desiredSize.Width, Math.Max(260, screenWork.Width - margin * 2));
        int h = Math.Min(desiredSize.Height, Math.Max(104, screenWork.Height - margin * 2));

        Rectangle safe = dialogueSafeArea.IsEmpty ? anchorScreen : Rectangle.Union(dialogueSafeArea, anchorScreen);
        int centerX = anchorScreen.Left + anchorScreen.Width / 2 - w / 2;
        int clampedX = Math.Max(screenWork.Left + margin, Math.Min(screenWork.Right - w - margin, centerX));
        int centerY = anchorScreen.Top + anchorScreen.Height / 2 - h / 2;
        int clampedY = Math.Max(screenWork.Top + margin, Math.Min(screenWork.Bottom - h - margin, centerY));

        var candidates = new List<KeyValuePair<string, Rectangle>>();
        Rectangle above = new Rectangle(clampedX, safe.Top - h - gap, w, h);
        Rectangle below = new Rectangle(clampedX, safe.Bottom + gap, w, h);
        Rectangle left = new Rectangle(safe.Left - w - gap, clampedY, w, h);
        Rectangle right = new Rectangle(safe.Right + gap, clampedY, w, h);

        if (positionPref == "below") {
            candidates.Add(new KeyValuePair<string, Rectangle>("below", below));
            candidates.Add(new KeyValuePair<string, Rectangle>("above", above));
            candidates.Add(new KeyValuePair<string, Rectangle>("left", left));
            candidates.Add(new KeyValuePair<string, Rectangle>("right", right));
        } else {
            candidates.Add(new KeyValuePair<string, Rectangle>("above", above));
            candidates.Add(new KeyValuePair<string, Rectangle>("below", below));
            candidates.Add(new KeyValuePair<string, Rectangle>("left", left));
            candidates.Add(new KeyValuePair<string, Rectangle>("right", right));
        }

        foreach (var cand in candidates) {
            Rectangle r = cand.Value;
            bool insideScreen = r.Left >= screenWork.Left + margin
                && r.Top >= screenWork.Top + margin
                && r.Right <= screenWork.Right - margin
                && r.Bottom <= screenWork.Bottom - margin;
            if (insideScreen && !r.IntersectsWith(safe)) {
                placement = cand.Key;
                overlaps = false;
                return r;
            }
        }

        // Fallback: edge-docked compact panel strictly outside DialogueSafeArea (prefer top above safe area)
        int topAvail = safe.Top - screenWork.Top - margin - gap;
        if (topAvail >= 92) {
            int fh = Math.Min(h, topAvail);
            placement = "edge_top";
            overlaps = false;
            return new Rectangle(clampedX, safe.Top - fh - gap, w, fh);
        }
        int bottomAvail = screenWork.Bottom - safe.Bottom - margin - gap;
        if (bottomAvail >= 92) {
            int fh = Math.Min(h, bottomAvail);
            placement = "edge_bottom";
            overlaps = false;
            return new Rectangle(clampedX, safe.Bottom + gap, w, fh);
        }
        int leftAvail = safe.Left - screenWork.Left - margin - gap;
        if (leftAvail >= 240) {
            int fw = Math.Min(w, leftAvail);
            placement = "edge_left";
            overlaps = false;
            return new Rectangle(safe.Left - fw - gap, clampedY, fw, h);
        }
        int rightAvail = screenWork.Right - safe.Right - margin - gap;
        if (rightAvail >= 240) {
            int fw = Math.Min(w, rightAvail);
            placement = "edge_right";
            overlaps = false;
            return new Rectangle(safe.Right + gap, clampedY, fw, h);
        }

        // Last resort: pin to top edge of screenWork
        Rectangle fallback = new Rectangle(clampedX, screenWork.Top + margin, w, Math.Min(h, Math.Max(92, safe.Top - screenWork.Top - margin)));
        placement = "edge_fallback";
        overlaps = fallback.IntersectsWith(safe);
        return fallback;
    }

    public void Present(Rectangle anchorScreen, Rectangle dialogueSafeArea, Rectangle gameClientScreen, Rectangle screenWork, double alpha, float fontPt, string positionPref) {
        RefreshDpi();
        FontPt = Math.Max(8.5f, Math.Min(13.5f, fontPt));
        targetAlpha = Math.Max(0.70, Math.Min(0.95, alpha));
        scrollY = 0;

        bool detailMode = Expanded || IsPhraseCard;
        int desiredW = detailMode ? S(IsPhraseCard ? 420 : 388) : S(344);
        int w = Math.Min(desiredW, Math.Max(S(280), screenWork.Width - S(16)));
        int maxAllowedH = detailMode ? Math.Min(S(350), Math.Max(S(180), screenWork.Height - S(24))) : Math.Min(S(196), Math.Max(S(120), screenWork.Height - S(24)));
        int estH = Math.Min(maxAllowedH, EstimateHeight(w, maxAllowedH, detailMode));

        string placement;
        bool overlaps;
        Rectangle target = ComputeSmartBounds(new Size(w, estH), anchorScreen, dialogueSafeArea, gameClientScreen, screenWork, positionPref, out placement, out overlaps);
        ChosenPlacement = placement;
        OverlapsSafeArea = overlaps;

        if (target.Height != estH || target.Width != w) {
            EstimateHeight(target.Width, target.Height, detailMode);
        }

        if (Bounds != target) Bounds = target;
        using (var path = RoundedPath(new Rectangle(0, 0, Width, Height), S(8))) {
            var old = Region; Region = new Region(path); if (old != null) old.Dispose();
        }
        if (!Visible) {
            Opacity = 0.25;
            Show();
            SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x0013);
            fadeTimer.Start();
        } else {
            Opacity = targetAlpha;
        }
        Invalidate();
    }

    public void Dismiss() {
        fadeTimer.Stop();
        MouseInside = false;
        Locked = false;
        Expanded = false;
        if (Visible) Hide();
    }

    int EstimateHeight(int w, int maxAllowedH, bool detailMode) {
        using (var g = CreateGraphics())
        using (var hf = new Font("Segoe UI", FontPt + 1.4f, FontStyle.Bold))
        using (var sf = new Font("Microsoft YaHei UI", Math.Max(8.0f, FontPt - 1.4f)))
        using (var bf = new Font("Microsoft YaHei UI", FontPt - 0.5f)) {
            var wf = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix;
            int padX = S(12);
            int titleH = TextRenderer.MeasureText(g, "Ag", hf, Size.Empty, Flags).Height + S(2);
            int metaH = TextRenderer.MeasureText(g, "Ag", sf, Size.Empty, Flags).Height + S(2);
            int btnBarH = S(30);

            if (!detailMode) {
                string meaning = CompactMeaning != "" ? CompactMeaning : (BodyText != "" ? BodyText : "查询中…");
                int mh = Math.Min(S(56), TextRenderer.MeasureText(g, meaning, bf, new Size(Math.Max(80, w - padX * 2), S(120)), wf).Height + S(4));
                bool hasMeta = PhoneticLine != "" || PosText != "";
                int h = S(10) + titleH + S(2) + (hasMeta ? metaH + S(4) : S(4)) + mh + S(4);
                if (TopCollocation != "") h += metaH + S(3);
                if (Toast != "") h += metaH + S(2);
                h += btnBarH + S(6);
                maxScrollY = 0;
                return Math.Min(maxAllowedH, h);
            }

            int contentH = 0;
            if (ActiveTab == "sense" && Breakdown.Count > 0)
                contentH += Breakdown.Count * S(52) + S(6);
            if (ActiveTab == "grammar" && ColorSegments.Count > 0)
                contentH += ColorSegments.Count * S(24) + S(8);
            if (BodyText != "" || contentH == 0)
                contentH += TextRenderer.MeasureText(g, BodyText == "" ? "正在查询…" : BodyText, bf, new Size(Math.Max(80, w - S(30)), 2000), wf).Height + S(10);

            int chromeH = S(36) + titleH + metaH + S(12) + btnBarH + (Toast != "" ? metaH + S(4) : 0);
            int maxBodyH = Math.Max(S(68), maxAllowedH - chromeH);
            int bodyViewport = Math.Min(maxBodyH, Math.Max(S(56), contentH));
            maxScrollY = Math.Max(0, contentH - bodyViewport);
            return chromeH + bodyViewport;
        }
    }

    static GraphicsPath RoundedPath(Rectangle r, int rad) {
        var p = new GraphicsPath();
        int d = Math.Max(2, rad * 2);
        p.AddArc(r.X, r.Y, d, d, 180, 90);
        p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        p.CloseFigure();
        return p;
    }

    void DrawPillBtn(Graphics g, string id, string lbl, ref int x, int y, Color bgCol, Color fgCol, Color borderCol) {
        using (var f = new Font("Microsoft YaHei UI", 8.0f, bgCol == CtaBg ? FontStyle.Bold : FontStyle.Regular)) {
            Size sz = TextRenderer.MeasureText(g, lbl, f, Size.Empty, Flags);
            int w = sz.Width + S(12);
            int h = Math.Max(S(22), sz.Height + S(6));
            var r = new Rectangle(x, y, w, h);
            buttons[id] = r;
            using (var p = RoundedPath(r, S(5))) {
                using (var b = new SolidBrush(bgCol)) g.FillPath(b, p);
                if (borderCol != Color.Transparent) using (var pen = new Pen(borderCol, 1f)) g.DrawPath(pen, p);
            }
            TextRenderer.DrawText(g, lbl, f, r, fgCol, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            x += w + S(5);
        }
    }

    static Color RoleColor(string role) {
        if (role == "subject") return Color.FromArgb(134, 169, 214);
        if (role == "predicate") return RedSoft;
        if (role == "object") return Mint;
        if (role == "clause") return Gold;
        if (role == "collocation") return Color.FromArgb(232, 168, 124);
        return Color.FromArgb(182, 160, 224);
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        buttons.Clear();
        using (var bgb = new SolidBrush(Bg)) g.FillRectangle(bgb, ClientRectangle);
        using (var rim = RoundedPath(new Rectangle(0, 0, Width - 1, Height - 1), 8))
        using (var pen = new Pen(BorderCol, 1f)) g.DrawPath(pen, rim);

        bool detailMode = Expanded || IsPhraseCard;
        if (!detailMode) {
            PaintCompactCard(g);
            return;
        }
        PaintDetailPanel(g);
    }

    void PaintCompactCard(Graphics g) {
        using (var ap = new Pen(Color.FromArgb(140, Crimson.R, Crimson.G, Crimson.B), 1.5f))
            g.DrawLine(ap, S(12), 1, Width - S(12), 1);

        int padX = S(12);
        int y = S(10);

        using (var sf0 = new Font("Segoe UI Symbol", 9.0f))
        using (var hf = new Font("Segoe UI", FontPt + 1.4f, FontStyle.Bold))
        using (var sf = new Font("Microsoft YaHei UI", Math.Max(8.0f, FontPt - 1.4f)))
        using (var bf = new Font("Microsoft YaHei UI", FontPt - 0.5f)) {
            int titleH = TextRenderer.MeasureText(g, "Ag", hf, Size.Empty, Flags).Height + S(2);
            int metaH = TextRenderer.MeasureText(g, "Ag", sf, Size.Empty, Flags).Height + S(2);

            var spkRect = new Rectangle(padX, y, S(22), titleH);
            buttons["act_us"] = spkRect;
            TextRenderer.DrawText(g, "🔊", sf0, spkRect, Muted, Flags | TextFormatFlags.VerticalCenter);

            var closeRect = new Rectangle(Width - S(28), y, S(20), titleH);
            buttons["act_close"] = closeRect;
            var favRect = new Rectangle(Width - S(50), y, S(20), titleH);
            buttons["act_fav"] = favRect;

            TextRenderer.DrawText(g, Favorited ? "★" : "☆", sf, favRect, Favorited ? Gold : Muted, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            TextRenderer.DrawText(g, "×", sf, closeRect, Muted, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

            int titleX = padX + S(24);
            int titleMaxW = Math.Max(S(70), favRect.Left - titleX - S(6));
            TextRenderer.DrawText(g, HeaderTitle, hf, new Rectangle(titleX, y, titleMaxW, titleH), Color.White, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            y += titleH + S(2);

            string meta = PhoneticLine;
            if (PosText != "") meta = meta != "" ? (meta + "  ·  " + PosText) : PosText;
            if (meta != "") {
                TextRenderer.DrawText(g, meta, sf, new Rectangle(padX, y, Width - padX * 2, metaH), Muted, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                y += metaH + S(4);
            } else {
                y += S(4);
            }

            string meaning = CompactMeaning != "" ? CompactMeaning : (BodyText != "" ? BodyText : "查询中…");
            var wf = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis;
            int footerReserve = S(34) + (TopCollocation != "" ? metaH + S(3) : 0) + (Toast != "" ? metaH + S(2) : 0);
            int availMeaningH = Math.Max(metaH, Height - y - footerReserve);
            TextRenderer.DrawText(g, meaning, bf, new Rectangle(padX, y, Width - padX * 2, availMeaningH), Color.FromArgb(236, 239, 244), wf);
            y += availMeaningH + S(3);

            if (TopCollocation != "") {
                TextRenderer.DrawText(g, "搭配 · " + TopCollocation, sf, new Rectangle(padX, y, Width - padX * 2, metaH), RedSoft, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                y += metaH + S(3);
            }
            if (Toast != "") {
                TextRenderer.DrawText(g, Toast, sf, new Rectangle(padX, y, Width - padX * 2, metaH), Mint, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                y += metaH + S(2);
            }
        }

        int bx = S(10), by = Height - S(30);
        DrawPillBtn(g, "act_expand", "详细释义 ▾", ref bx, by, Color.FromArgb(30, 26, 32), Color.Gainsboro, BorderCol);
        DrawPillBtn(g, "act_open_analysis", "句子分析", ref bx, by, Color.FromArgb(24, 34, 46), Color.FromArgb(120, 206, 224), Color.FromArgb(48, 72, 92));
        DrawPillBtn(g, "act_anki", "+ Anki", ref bx, by, CtaBg, CtaFg, Color.Transparent);
    }

    void PaintDetailPanel(Graphics g) {
        using (var ap = new Pen(Color.FromArgb(140, Crimson.R, Crimson.G, Crimson.B), 1.5f))
            g.DrawLine(ap, S(12), 1, Width - S(12), 1);

        int padX = S(10);
        int tx = padX, ty = S(7);
        DrawPillBtn(g, "tab_sense", "详细释义", ref tx, ty,
            ActiveTab == "sense" ? Color.FromArgb(46, 34, 40) : Color.FromArgb(24, 27, 35), Color.Gainsboro, BorderCol);
        DrawPillBtn(g, "tab_context", "上下文", ref tx, ty,
            ActiveTab == "context" ? Color.FromArgb(46, 34, 40) : Color.FromArgb(24, 27, 35), Color.Gainsboro, BorderCol);
        DrawPillBtn(g, "tab_grammar", "句法拆解", ref tx, ty,
            ActiveTab == "grammar" ? Color.FromArgb(46, 34, 40) : Color.FromArgb(24, 27, 35), Gold, BorderCol);
        if (!IsPhraseCard) {
            DrawPillBtn(g, "act_collapse", "收起 ▴", ref tx, ty, Color.FromArgb(24, 27, 35), Muted, BorderCol);
        }
        int closeX = Width - S(28);
        DrawPillBtn(g, "act_close", "×", ref closeX, ty, Color.FromArgb(24, 27, 35), Color.WhiteSmoke, Color.Transparent);

        int divY = S(35);
        using (var div = new Pen(Color.FromArgb(36, 38, 46), 1f)) g.DrawLine(div, padX, divY, Width - padX, divY);

        int y = divY + S(6);
        int metaH;
        using (var sf0 = new Font("Segoe UI Symbol", 9.0f))
        using (var hf = new Font("Segoe UI", FontPt + 1.4f, FontStyle.Bold))
        using (var sf = new Font("Microsoft YaHei UI", Math.Max(8.0f, FontPt - 1.3f))) {
            int titleH = TextRenderer.MeasureText(g, "Ag", hf, Size.Empty, Flags).Height + S(2);
            metaH = TextRenderer.MeasureText(g, "Ag", sf, Size.Empty, Flags).Height + S(2);

            var spkRect = new Rectangle(padX, y, S(22), titleH);
            buttons["act_us"] = spkRect;
            TextRenderer.DrawText(g, "🔊", sf0, spkRect, Color.Silver, Flags | TextFormatFlags.VerticalCenter);

            string badge = QueryBadge;
            int rightReserve = S(34);
            if (badge != "") {
                int bw = TextRenderer.MeasureText(g, badge, sf, Size.Empty, Flags).Width + S(10);
                var br = new Rectangle(Width - bw - S(34), y + S(2), bw, metaH);
                using (var bp = RoundedPath(br, S(4)))
                using (var bb = new SolidBrush(Color.FromArgb(34, 36, 44))) g.FillPath(bb, bp);
                TextRenderer.DrawText(g, badge, sf, br, Muted, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                rightReserve += bw + S(6);
            }
            TextRenderer.DrawText(g, HeaderTitle, hf, new Rectangle(padX + S(24), y, Math.Max(S(80), Width - padX - S(26) - rightReserve), titleH), Color.White, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            var favRect = new Rectangle(Width - S(30), y, S(22), titleH);
            buttons["act_fav"] = favRect;
            TextRenderer.DrawText(g, Favorited ? "★" : "☆", sf, favRect, Favorited ? Gold : Color.Gray, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            y += titleH + S(2);
            string sub = PhoneticLine != "" ? PhoneticLine : SubtitleLine;
            TextRenderer.DrawText(g, sub, sf, new Rectangle(padX + S(2), y, Width - padX * 2 - S(4), metaH), Muted, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            y += metaH + S(4);
        }

        int footerH = S(32) + (Toast != "" ? metaH + S(4) : 0);
        Rectangle bodyRect = new Rectangle(S(12), y, Width - (maxScrollY > 0 ? S(28) : S(24)), Math.Max(S(44), Height - y - footerH));
        var state = g.Save();
        g.SetClip(bodyRect);
        int cy = bodyRect.Y - scrollY;
        using (var bf = new Font("Microsoft YaHei UI", FontPt - 0.5f))
        using (var bfb = new Font("Segoe UI", FontPt - 0.3f, FontStyle.Bold))
        using (var tagf = new Font("Microsoft YaHei UI", 7.6f, FontStyle.Bold)) {
            if (ActiveTab == "sense" && Breakdown.Count > 0) {
                foreach (var item in Breakdown) {
                    var card = new Rectangle(bodyRect.X, cy, bodyRect.Width, S(46));
                    using (var cp = RoundedPath(card, S(6)))
                    using (var cb = new SolidBrush(CardBg)) g.FillPath(cb, cp);
                    int hw = TextRenderer.MeasureText(g, item.Word, bfb, Size.Empty, Flags).Width + S(10);
                    var hr = new Rectangle(card.X + S(7), card.Y + S(5), Math.Min(hw, card.Width / 2), S(19));
                    using (var hp = RoundedPath(hr, S(4)))
                    using (var hb = new SolidBrush(Color.FromArgb(68, 28, 36))) g.FillPath(hb, hp);
                    TextRenderer.DrawText(g, item.Word, bfb, hr, RedSoft, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                    int rw = TextRenderer.MeasureText(g, item.Role, tagf, Size.Empty, Flags).Width + S(8);
                    var rr = new Rectangle(card.Right - rw - S(7), card.Y + S(5), rw, S(18));
                    using (var rp = RoundedPath(rr, S(4)))
                    using (var rb = new SolidBrush(Color.FromArgb(52, 26, 32))) g.FillPath(rb, rp);
                    TextRenderer.DrawText(g, item.Role, tagf, rr, RedSoft, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                    if (item.Phonetic != "" && rr.Left - hr.Right > S(20))
                        TextRenderer.DrawText(g, item.Phonetic, tagf, new Rectangle(hr.Right + S(5), card.Y + S(6), rr.Left - hr.Right - S(8), S(17)), Muted, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                    TextRenderer.DrawText(g, item.Meaning, bf, new Rectangle(card.X + S(7), card.Y + S(25), card.Width - S(14), S(19)), Color.Gainsboro, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                    cy += S(52);
                }
            }
            if (ActiveTab == "grammar" && ColorSegments.Count > 0) {
                foreach (var seg in ColorSegments) {
                    TextRenderer.DrawText(g, seg.Value, bf, new Rectangle(bodyRect.X, cy, bodyRect.Width, S(22)), RoleColor(seg.Key), Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                    cy += S(24);
                }
                cy += S(4);
            }
            if (BodyText != "" || (Breakdown.Count == 0 && ColorSegments.Count == 0)) {
                var wf = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix;
                string body = BodyText == "" ? "正在查询…" : BodyText;
                int bh = TextRenderer.MeasureText(g, body, bf, new Size(bodyRect.Width, 2000), wf).Height + S(8);
                TextRenderer.DrawText(g, body, bf, new Rectangle(bodyRect.X, cy, bodyRect.Width, bh), Color.Gainsboro, wf);
            }
        }
        g.Restore(state);

        if (maxScrollY > 0) {
            int trackX = Width - S(9), trackH = bodyRect.Height;
            using (var tb = new SolidBrush(Color.FromArgb(24, 28, 36))) g.FillRectangle(tb, trackX, bodyRect.Y, S(4), trackH);
            int thumbH = Math.Max(S(20), trackH * bodyRect.Height / (bodyRect.Height + maxScrollY));
            int thumbY = bodyRect.Y + (trackH - thumbH) * scrollY / maxScrollY;
            using (var sb = new SolidBrush(Color.FromArgb(110, 148, 156, 168))) g.FillRectangle(sb, trackX, thumbY, S(4), thumbH);
        }

        int fy = bodyRect.Bottom + S(3);
        if (Toast != "") {
            using (var tf = new Font("Microsoft YaHei UI", 8.0f))
                TextRenderer.DrawText(g, Toast, tf, new Rectangle(S(12), fy, Width - S(24), metaH), Mint, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            fy += metaH + S(2);
        }
        int bx = S(10);
        DrawPillBtn(g, "act_uk", "英音", ref bx, fy, Color.FromArgb(26, 29, 36), Color.Silver, Color.Transparent);
        DrawPillBtn(g, "act_us", "美音", ref bx, fy, Color.FromArgb(26, 29, 36), Color.Silver, Color.Transparent);
        DrawPillBtn(g, "act_known", "已掌握", ref bx, fy, Color.FromArgb(26, 29, 36), Color.Silver, Color.Transparent);
        DrawPillBtn(g, "act_save_sentence", "收藏句", ref bx, fy, Color.FromArgb(26, 29, 36), Color.Silver, Color.Transparent);
        DrawPillBtn(g, "act_anki", "+ Anki", ref bx, fy, CtaBg, CtaFg, Color.Transparent);
        DrawPillBtn(g, "act_copy", "复制", ref bx, fy, Color.FromArgb(26, 29, 36), Color.Silver, Color.Transparent);
    }

    protected override void OnMouseDown(MouseEventArgs e) {
        if (e.Button != MouseButtons.Left) return;
        foreach (var kv in buttons) {
            if (kv.Value.Contains(e.Location)) {
                if (OnAction != null) OnAction(kv.Key);
                return;
            }
        }
    }

    protected override void OnMouseWheel(MouseEventArgs e) {
        if (maxScrollY <= 0) return;
        scrollY = Math.Max(0, Math.Min(maxScrollY, scrollY - Math.Sign(e.Delta) * 28));
        Invalidate();
    }
}

// --- Form 3: Pure Transparent Per-Pixel Alpha Optical-Blur Translation Bar (Strictly Below English Text!) ---
sealed class TranslationBar : LayeredAlphaOverlay {
    public string Mode = "blurred"; // pure | blurred | hover | bilingual
    public bool HoverReveal = true;
    public string Translation = "";
    public float FontPt = 13.5f;
    public int BlurLevel = 2;
    public bool Revealed = false;
    bool hovering = false;
    Rectangle lastBounds = Rectangle.Empty;
    double lastAlpha = 0.95;
    string lastRenderKey = "";

    public TranslationBar() {
        Text = "EnglishQuest Translation";
    }

    public void ResetForNewLine() {
        Revealed = false;
        hovering = false;
        lastRenderKey = "";
    }

    public void Sync(Rectangle barScreen, double alpha) {
        if (Mode == "pure" || Translation == "" || barScreen.Width < 60 || barScreen.Height < 26) {
            if (Visible) Hide();
            return;
        }
        float effectivePt = barScreen.Height < 38 ? Math.Max(9.5f, FontPt - 2.5f) : (barScreen.Height < 48 ? Math.Max(10.5f, FontPt - 1.5f) : FontPt);
        bool showPlain = Mode == "bilingual" || (HoverReveal && hovering) || (Mode == "blurred" && Revealed);
        string rk = Translation + "|" + barScreen + "|" + showPlain + "|" + BlurLevel + "|" + effectivePt;
        if (Visible && rk == lastRenderKey) return;
        lastRenderKey = rk;
        lastBounds = barScreen;
        lastAlpha = alpha;
        RenderAndPresent(barScreen, showPlain, effectivePt, (byte)Math.Max(140, Math.Min(255, (int)(alpha * 255))));
    }

    void RenderAndPresent(Rectangle bounds, bool showPlain, float pt, byte masterAlpha) {
        int w = bounds.Width, h = bounds.Height;
        using (var canvas = new Bitmap(w, h, PixelFormat.Format32bppPArgb)) {
            using (var g = Graphics.FromImage(canvas)) {
                g.Clear(Color.Transparent);
                using (var hit = new SolidBrush(Color.FromArgb(1, 0, 0, 0))) g.FillRectangle(hit, 0, 0, w, h);
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                if (showPlain) {
                    DrawShadowedText(g, Translation, pt, w, h, 245);
                } else {
                    using (var blurred = BuildBlurredTextBitmap(Translation, pt, w, h, BlurLevel))
                        g.DrawImageUnscaled(blurred, 0, 0);
                }
            }
            PresentLayered(canvas, bounds.Location, masterAlpha);
        }
    }

    static void DrawShadowedText(Graphics g, string text, float pt, int w, int h, int textAlpha) {
        using (var f = new Font("Microsoft YaHei UI", pt, FontStyle.Regular))
        using (var sf = new StringFormat { Alignment = StringAlignment.Near, LineAlignment = StringAlignment.Near, Trimming = StringTrimming.EllipsisWord }) {
            var r = new RectangleF(4, 2, Math.Max(40, w - 8), Math.Max(18, h - 4));
            using (var sh = new SolidBrush(Color.FromArgb(205, 0, 0, 0))) {
                g.DrawString(text, f, sh, new RectangleF(r.X + 1.5f, r.Y + 1.5f, r.Width, r.Height), sf);
                g.DrawString(text, f, sh, new RectangleF(r.X - 1f, r.Y + 1f, r.Width, r.Height), sf);
                g.DrawString(text, f, sh, new RectangleF(r.X + 1f, r.Y - 1f, r.Width, r.Height), sf);
            }
            using (var fg = new SolidBrush(Color.FromArgb(textAlpha, 248, 250, 254)))
                g.DrawString(text, f, fg, r, sf);
        }
    }

    static Bitmap BuildBlurredTextBitmap(string text, float pt, int w, int h, int blurLevel) {
        using (var src = new Bitmap(w, h, PixelFormat.Format32bppPArgb)) {
            using (var sg = Graphics.FromImage(src)) {
                sg.Clear(Color.Transparent);
                sg.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                DrawShadowedText(sg, text, pt, w, h, 232);
            }
            int d1 = blurLevel <= 1 ? 4 : (blurLevel == 2 ? 6 : 8);
            int d2 = blurLevel <= 1 ? 3 : (blurLevel == 2 ? 5 : 7);
            int sw1 = Math.Max(8, w / d1), sh1 = Math.Max(6, h / d1);
            int sw2 = Math.Max(8, w / d2), sh2 = Math.Max(6, h / d2);
            using (var s1 = new Bitmap(sw1, sh1, PixelFormat.Format32bppPArgb))
            using (var m1 = new Bitmap(w, h, PixelFormat.Format32bppPArgb))
            using (var s2 = new Bitmap(sw2, sh2, PixelFormat.Format32bppPArgb)) {
                Resample(src, s1);
                Resample(s1, m1);
                Resample(m1, s2);
                var dst = new Bitmap(w, h, PixelFormat.Format32bppPArgb);
                Resample(s2, dst);
                return dst;
            }
        }
    }

    static void Resample(Bitmap from, Bitmap to) {
        using (var g = Graphics.FromImage(to)) {
            g.CompositingMode = CompositingMode.SourceCopy;
            g.CompositingQuality = CompositingQuality.HighQuality;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.DrawImage(from, new Rectangle(0, 0, to.Width, to.Height));
        }
    }

    public void SetObservedHover(bool isHover) {
        if (hovering == isHover) return;
        hovering = isHover;
        lastRenderKey = "";
        if (!lastBounds.IsEmpty) Sync(lastBounds, lastAlpha);
    }

    public void ToggleLock() {
        if (Mode != "blurred") return;
        Revealed = !Revealed;
        lastRenderKey = "";
        if (!lastBounds.IsEmpty) Sync(lastBounds, lastAlpha);
    }

    public Rectangle CurrentScreenBounds { get { return Visible ? lastBounds : Rectangle.Empty; } }

    protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { base.OnMouseDown(e); }
}

// --- Unified Token Identity, CoordinateMapper, HoverStateManager & HitTestDiagnostics ---
sealed class DialogueToken {
    public string DialogueId;
    public int DialogueRevision;
    public string TokenId;
    public int TokenIndex;
    public string OriginalText;
    public string NormalizedText;
    public int StartOffset;
    public int EndOffset;
    public int LineIndex;
    public Rectangle BoundingRect; // Overlay-local physical pixels
    public Rectangle ScreenRect;   // Screen physical pixels
    public int CoordinateVersion;
    public double Confidence;
}

sealed class CoordinateMapper {
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr hwnd);

    public IntPtr GameHwnd { get; private set; }
    public Point GameOriginScreen { get; private set; }
    public Size GameClientSize { get; private set; }
    public Point OverlayOriginScreen { get; private set; }
    public int Dpi { get; private set; }
    public int CoordinateVersion { get; private set; }

    public CoordinateMapper() {
        Dpi = 96;
        CoordinateVersion = 1;
    }

    public bool UpdateWindow(IntPtr hwnd, Point gameOriginScreen, Size gameClientSize, Rectangle overlayClientRect) {
        int newDpi = 96;
        try {
            if (hwnd != IntPtr.Zero) {
                uint d = GetDpiForWindow(hwnd);
                if (d >= 72 && d <= 480) newDpi = (int)d;
            }
        } catch (EntryPointNotFoundException) { }
        catch (Exception) { }

        Point newOverlayOrigin = new Point(gameOriginScreen.X + overlayClientRect.X, gameOriginScreen.Y + overlayClientRect.Y);
        bool changed = hwnd != GameHwnd
            || gameOriginScreen != GameOriginScreen
            || gameClientSize != GameClientSize
            || newOverlayOrigin != OverlayOriginScreen
            || newDpi != Dpi;

        if (changed) {
            GameHwnd = hwnd;
            GameOriginScreen = gameOriginScreen;
            GameClientSize = gameClientSize;
            OverlayOriginScreen = newOverlayOrigin;
            Dpi = newDpi;
            CoordinateVersion++;
        }
        return changed;
    }

    public void ForceDpi(int newDpi) {
        if (newDpi >= 72 && newDpi <= 480 && newDpi != Dpi) {
            Dpi = newDpi;
            CoordinateVersion++;
        }
    }

    public Point ScreenToGameClient(Point screenPt) {
        return new Point(screenPt.X - GameOriginScreen.X, screenPt.Y - GameOriginScreen.Y);
    }

    public Point ScreenToOverlayLocal(Point screenPt) {
        return new Point(screenPt.X - OverlayOriginScreen.X, screenPt.Y - OverlayOriginScreen.Y);
    }

    public Rectangle OverlayLocalToScreen(Rectangle localRect) {
        return new Rectangle(OverlayOriginScreen.X + localRect.X, OverlayOriginScreen.Y + localRect.Y, localRect.Width, localRect.Height);
    }

    public Rectangle GameClientToScreen(Rectangle clientRect) {
        return new Rectangle(GameOriginScreen.X + clientRect.X, GameOriginScreen.Y + clientRect.Y, clientRect.Width, clientRect.Height);
    }
}

sealed class HoverStateManager {
    public string CurrentDialogueId { get; private set; }
    public int CurrentRevision { get; private set; }
    public DialogueToken HoveredToken { get; private set; }
    public DialogueToken HighlightedToken { get; private set; }
    public DialogueToken PopupToken { get; private set; }
    public long RequestGeneration { get; private set; }
    public Point LastMouseScreen { get; set; }

    public HoverStateManager() {
        CurrentDialogueId = "";
        CurrentRevision = 0;
        RequestGeneration = 0;
    }

    public void OnDialogueChanged(string dialogueId, int revision) {
        CurrentDialogueId = dialogueId ?? "";
        CurrentRevision = revision;
        InvalidateAll();
    }

    public void InvalidateAll() {
        RequestGeneration++;
        HoveredToken = null;
        HighlightedToken = null;
        PopupToken = null;
    }

    public void SetHovered(DialogueToken tok, Point mouseScreen) {
        LastMouseScreen = mouseScreen;
        HoveredToken = tok;
        HighlightedToken = tok;
        RequestGeneration++;
    }

    public long BeginLookup(DialogueToken tok) {
        RequestGeneration++;
        HighlightedToken = tok;
        PopupToken = tok;
        return RequestGeneration;
    }

    public bool CanApplyLookup(string dialogueId, int revision, string tokenId, long reqGen) {
        if (reqGen != RequestGeneration) return false;
        if (dialogueId != CurrentDialogueId || revision != CurrentRevision) return false;
        if (PopupToken == null || PopupToken.TokenId != tokenId) return false;
        return true;
    }

    public bool HasMismatch(bool isPhrase) {
        if (isPhrase) return false;
        if (HighlightedToken != null && PopupToken != null && HighlightedToken.TokenId != PopupToken.TokenId)
            return true;
        return false;
    }
}

sealed class HitTestDiagnostics {
    readonly string dir;
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly Dictionary<string, string> lastDedupKeys = new Dictionary<string, string>();
    const long MaxFileBytes = 2 * 1024 * 1024; // 2 MB rotation threshold

    public HitTestDiagnostics(string rootDir) {
        try {
            dir = Path.Combine(rootDir, "diagnostics", "hit-test");
            Directory.CreateDirectory(dir);
        } catch (Exception) {
            dir = "";
        }
    }

    void RotateIfNeeded(string path) {
        try {
            if (!File.Exists(path)) return;
            var fi = new FileInfo(path);
            if (fi.Length < MaxFileBytes) return;
            string backup = path + ".1";
            if (File.Exists(backup)) File.Delete(backup);
            File.Move(path, backup);
        } catch (Exception) { }
    }

    public void Write(string fileName, object payload) {
        if (dir == "") return;
        try {
            string path = Path.Combine(dir, fileName);
            RotateIfNeeded(path);
            File.AppendAllText(path, json.Serialize(payload) + "\n", Encoding.UTF8);
        } catch (Exception) { }
    }

    public bool WriteDeduplicated(string fileName, string dedupKey, object payload) {
        if (dir == "") return false;
        string prev;
        if (lastDedupKeys.TryGetValue(fileName, out prev) && prev == dedupKey) {
            return false;
        }
        lastDedupKeys[fileName] = dedupKey;
        Write(fileName, payload);
        return true;
    }
}

// --- Form 4: V0.8.0 In-Game Collapsible Side Sentence Analysis Panel (Frosted Dark Slate, Safe-Area Aware) ---
sealed class InGameAnalysisPanel : NonActivatingOverlay {
    static readonly Color Bg = Color.FromArgb(18, 22, 30);
    static readonly Color Surface = Color.FromArgb(26, 32, 44);
    static readonly Color SurfaceAlt = Color.FromArgb(22, 27, 38);
    static readonly Color BorderCol = Color.FromArgb(52, 62, 82);
    static readonly Color Accent = Color.FromArgb(91, 184, 201);
    static readonly Color AccentBg = Color.FromArgb(30, 52, 66);
    static readonly Color Mint = Color.FromArgb(122, 199, 154);
    static readonly Color Amber = Color.FromArgb(226, 168, 86);
    static readonly Color TextMain = Color.FromArgb(236, 241, 248);
    static readonly Color TextSub = Color.FromArgb(164, 176, 194);
    static readonly Color TextMuted = Color.FromArgb(120, 132, 152);
    static readonly TextFormatFlags Flags = TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    public struct CollocationCard {
        public string Text, Category, Meaning, ContextMeaning, Structure, Restriction, ExampleEn, ExampleZh, Tip;
        public bool Verified;
        public double RelevanceScore;
    }
    public struct StructureNode {
        public string Label, Content;
        public Color TagColor;
    }

    public Action<string> OnAction;
    public Action<int, string, Point?> OnGeometryChanged;
    readonly Dictionary<string, Rectangle> buttons = new Dictionary<string, Rectangle>();
    readonly List<KeyValuePair<string, Rectangle>> collocationHitRects = new List<KeyValuePair<string, Rectangle>>();
    readonly System.Windows.Forms.Timer fadeTimer = new System.Windows.Forms.Timer { Interval = 16 };
    double targetAlpha = 0.95;
    Rectangle animTargetBounds = Rectangle.Empty;
    bool animBoundsActive = false;
    float dpiScale = 1.0f;
    int scrollY = 0, maxScrollY = 0;
    Rectangle scrollTrackRect = Rectangle.Empty, scrollThumbRect = Rectangle.Empty;
    bool draggingScrollbar = false;
    int scrollDragStartY = 0, scrollDragStartOffset = 0;

    // Drag-move & edge-resize state
    bool draggingHeader = false, resizingLeft = false;
    Point dragStartScreen;
    Rectangle dragStartBounds;
    public Point? ManualPosition = null;

    // State & content fields
    public string GameName = "";
    public string ActiveTab = "trans"; // trans | structure | collocations | notes
    public string LoadedDialogueId = "";
    public int LoadedRevision = 0;
    public string OriginalSentence = "";
    public string TranslatedText = "";
    public string LiteralGloss = "";
    public string ToneAndIntent = "";
    public string ContextSummary = "";
    public string ProviderLabel = "";
    public string Confidence = "high";
    public bool AmbiguityFlag = false;
    public string AmbiguityReason = "";
    public string TenseVoice = "";
    public string PatternType = "";
    public string SkeletonSubject = "";
    public string SkeletonPredicate = "";
    public string SkeletonObject = "";
    public List<StructureNode> ClausesAndModifiers = new List<StructureNode>();
    public List<CollocationCard> Collocations = new List<CollocationCard>();
    public List<string> TranslationNotes = new List<string>();
    public List<string> DisambiguationNotes = new List<string>();
    public List<string> GrammarNotes = new List<string>();
    public List<string> StudyTips = new List<string>();
    public bool IsLoading = false;
    public bool IsDeepStreaming = false;
    public bool FromCache = false;
    public float AnalysisProgress = 0.0f;
    public string AnalysisStageText = "";
    public string HighlightedPhrase = "";
    public bool Pinned = false;
    public bool Collapsed = false;
    public bool HasPendingNewDialogue = false;
    public string PendingDialoguePreview = "";
    public string Toast = "";
    public int DesiredWidthDip = 372;
    public string PreferredSide = "right"; // right | left
    public string ChosenPlacement { get; private set; }
    public bool OverlapsSafeArea { get; private set; }
    public bool MouseInside { get; private set; }

    static bool HasJapaneseKana(string text) {
        if (string.IsNullOrEmpty(text)) return false;
        foreach (char ch in text) {
            if ((ch >= '\u3040' && ch <= '\u30FF') || (ch >= '\uFF66' && ch <= '\uFF9F')) return true;
        }
        return false;
    }

    static Font CreateScriptFont(string sample, float pt, FontStyle style = FontStyle.Regular) {
        if (HasJapaneseKana(sample)) {
            try { return new Font("Yu Gothic UI", pt, style); } catch (Exception) { }
            try { return new Font("Meiryo UI", pt, style); } catch (Exception) { }
        }
        bool hasCjk = false;
        if (!string.IsNullOrEmpty(sample)) {
            foreach (char ch in sample) {
                if (ch >= '\u4E00' && ch <= '\u9FFF') { hasCjk = true; break; }
            }
        }
        if (hasCjk) return new Font("Microsoft YaHei UI", pt, style);
        return new Font("Segoe UI", pt, style);
    }

    public void SortCollocationsByRelevance() {
        Collocations.Sort((a, b) => {
            int vc = b.Verified.CompareTo(a.Verified);
            if (vc != 0) return vc;
            int sc = b.RelevanceScore.CompareTo(a.RelevanceScore);
            if (sc != 0) return sc;
            return (b.Text ?? "").Length.CompareTo((a.Text ?? "").Length);
        });
    }

    int S(int px) { return (int)Math.Round(px * dpiScale); }

    void RefreshDpi() {
        try {
            using (var g = CreateGraphics()) dpiScale = Math.Max(1.0f, Math.Min(2.5f, g.DpiX / 96.0f));
        } catch (Exception) { dpiScale = 1.0f; }
    }

    public InGameAnalysisPanel() {
        Text = "EnglishQuest Sentence Analysis";
        ChosenPlacement = "right";
        BackColor = Bg;
        ForeColor = TextMain;
        Font = new Font("Microsoft YaHei UI", 9.5f);
        fadeTimer.Tick += (s, e) => {
            bool doneAlpha = true;
            double diff = targetAlpha - Opacity;
            if (Math.Abs(diff) < 0.08) {
                Opacity = targetAlpha;
                if (targetAlpha <= 0.01) Hide();
            } else {
                Opacity = Math.Max(0.0, Math.Min(1.0, Opacity + Math.Sign(diff) * 0.18));
                doneAlpha = false;
            }
            bool doneBounds = true;
            if (animBoundsActive && !animTargetBounds.IsEmpty) {
                Rectangle cur = Bounds;
                int nx = cur.X + (int)Math.Round((animTargetBounds.X - cur.X) * 0.38);
                int ny = cur.Y + (int)Math.Round((animTargetBounds.Y - cur.Y) * 0.38);
                int nw = cur.Width + (int)Math.Round((animTargetBounds.Width - cur.Width) * 0.38);
                int nh = cur.Height + (int)Math.Round((animTargetBounds.Height - cur.Height) * 0.38);
                if (Math.Abs(animTargetBounds.Width - nw) <= 4 && Math.Abs(animTargetBounds.Height - nh) <= 4 &&
                    Math.Abs(animTargetBounds.X - nx) <= 4 && Math.Abs(animTargetBounds.Y - ny) <= 4) {
                    Bounds = animTargetBounds;
                    animBoundsActive = false;
                } else {
                    Bounds = new Rectangle(nx, ny, Math.Max(60, nw), Math.Max(28, nh));
                    doneBounds = false;
                }
                using (var path = RoundedPath(new Rectangle(0, 0, Width, Height), S(10))) {
                    var old = Region; Region = new Region(path); if (old != null) old.Dispose();
                }
                Invalidate();
            }
            if (doneAlpha && doneBounds) fadeTimer.Stop();
        };
    }

    public void NotifyNewDialogue(string newDlgId, int newRev, string preview) {
        if (!Visible) return;
        if (newDlgId == LoadedDialogueId && newRev == LoadedRevision) return;
        HasPendingNewDialogue = true;
        PendingDialoguePreview = (preview ?? "").Length > 34 ? preview.Substring(0, 34) + "…" : (preview ?? "");
        Invalidate();
    }

    public void ClearPendingDialogue() {
        HasPendingNewDialogue = false;
        PendingDialoguePreview = "";
    }

    public static Rectangle ComputePanelBounds(
        Size desiredSize,
        Rectangle dialogueSafeArea,
        Rectangle gameClientScreen,
        Rectangle screenWork,
        string preferredSide,
        Point? manualPos,
        bool collapsed,
        out string placement,
        out bool overlaps,
        out bool autoCollapsed
    ) {
        int margin = 10;
        int gap = 12;
        autoCollapsed = false;
        Rectangle safe = dialogueSafeArea;

        if (collapsed) {
            int pillW = Math.Min(126, Math.Max(96, desiredSize.Width));
            int pillH = 38;
            int px = preferredSide == "left"
                ? Math.Max(screenWork.Left + margin, gameClientScreen.Left + margin)
                : Math.Min(screenWork.Right - pillW - margin, gameClientScreen.Right - pillW - margin);
            int py = Math.Max(screenWork.Top + margin, gameClientScreen.Top + 16);
            Rectangle pill = new Rectangle(px, py, pillW, pillH);
            if (!safe.IsEmpty && pill.IntersectsWith(safe)) {
                pill.Y = Math.Max(screenWork.Top + margin, safe.Top - pillH - gap);
            }
            placement = "collapsed_pill";
            overlaps = !safe.IsEmpty && pill.IntersectsWith(safe);
            return pill;
        }

        int targetW = Math.Max(280, Math.Min(520, desiredSize.Width));
        int targetH = Math.Max(320, Math.Min(screenWork.Height - margin * 2, desiredSize.Height));

        // If user manually dragged panel and it doesn't cover DialogueSafeArea, honor it
        if (manualPos.HasValue) {
            int mx = Math.Max(screenWork.Left + margin, Math.Min(screenWork.Right - targetW - margin, manualPos.Value.X));
            int my = Math.Max(screenWork.Top + margin, Math.Min(screenWork.Bottom - targetH - margin, manualPos.Value.Y));
            Rectangle mr = new Rectangle(mx, my, targetW, targetH);
            if (safe.IsEmpty || !mr.IntersectsWith(safe)) {
                placement = "manual";
                overlaps = false;
                return mr;
            }
        }

        // Priority 1: Right of DialogueSafeArea (or right edge of game window / screen)
        int rightStart = !safe.IsEmpty ? safe.Right + gap : (gameClientScreen.Right - targetW - margin);
        int rightAvail = screenWork.Right - rightStart - margin;
        int leftAvail = !safe.IsEmpty ? (safe.Left - screenWork.Left - margin - gap) : (gameClientScreen.Left - screenWork.Left - margin);
        int topAvail = !safe.IsEmpty ? (safe.Top - screenWork.Top - margin - gap) : (screenWork.Height - margin * 2);

        int dockY = Math.Max(screenWork.Top + margin, Math.Min(screenWork.Bottom - targetH - margin, gameClientScreen.Top + 12));

        var order = preferredSide == "left" ? new[] { "left", "right" } : new[] { "right", "left" };
        foreach (string side in order) {
            if (side == "right" && rightAvail >= 270) {
                int w = Math.Min(targetW, rightAvail);
                Rectangle r = new Rectangle(rightStart, dockY, w, targetH);
                if (safe.IsEmpty || !r.IntersectsWith(safe)) {
                    placement = w < targetW ? "right_narrow" : "right";
                    overlaps = false;
                    return r;
                }
            }
            if (side == "left" && leftAvail >= 270) {
                int w = Math.Min(targetW, leftAvail);
                Rectangle r = new Rectangle(safe.Left - w - gap, dockY, w, targetH);
                if (safe.IsEmpty || !r.IntersectsWith(safe)) {
                    placement = w < targetW ? "left_narrow" : "left";
                    overlaps = false;
                    return r;
                }
            }
        }

        // Priority 2: Above DialogueSafeArea (anchored to right side of game window, strictly above dialogue text)
        if (topAvail >= 220) {
            int h = Math.Min(targetH, topAvail);
            int w = Math.Min(targetW, Math.Max(280, screenWork.Width - margin * 2));
            int rx = Math.Max(screenWork.Left + margin, Math.Min(screenWork.Right - w - margin, gameClientScreen.Right - w - margin));
            Rectangle above = new Rectangle(rx, safe.Top - h - gap, w, h);
            if (safe.IsEmpty || !above.IntersectsWith(safe)) {
                placement = "above_right";
                overlaps = false;
                return above;
            }
        }

        // Priority 3: Auto-collapse to non-overlapping slim pill so game dialogue is NEVER covered
        autoCollapsed = true;
        int cW = 122, cH = 36;
        int cx = Math.Max(screenWork.Left + margin, Math.Min(screenWork.Right - cW - margin, gameClientScreen.Right - cW - margin));
        int cy = screenWork.Top + margin;
        Rectangle fallback = new Rectangle(cx, cy, cW, cH);
        placement = "auto_collapsed";
        overlaps = !safe.IsEmpty && fallback.IntersectsWith(safe);
        return fallback;
    }

    public void Present(Rectangle dialogueSafeArea, Rectangle gameClientScreen, Rectangle screenWork) {
        RefreshDpi();
        int desiredW = S(DesiredWidthDip);
        int desiredH = Math.Min(S(560), Math.Max(S(360), gameClientScreen.Height - S(24)));
        string placement;
        bool overlaps;
        bool autoCol;
        Rectangle target = ComputePanelBounds(
            new Size(desiredW, desiredH),
            dialogueSafeArea,
            gameClientScreen,
            screenWork,
            PreferredSide,
            ManualPosition,
            Collapsed,
            out placement,
            out overlaps,
            out autoCol
        );
        if (autoCol) Collapsed = true;
        ChosenPlacement = placement;
        OverlapsSafeArea = overlaps;

        if (Visible && Bounds != target && !draggingHeader && !resizingLeft) {
            animTargetBounds = target;
            animBoundsActive = true;
            fadeTimer.Start();
        } else {
            animBoundsActive = false;
            animTargetBounds = target;
            if (Bounds != target) Bounds = target;
            using (var path = RoundedPath(new Rectangle(0, 0, Width, Height), S(10))) {
                var old = Region; Region = new Region(path); if (old != null) old.Dispose();
            }
        }
        if (!Visible) {
            Opacity = 0.20;
            Show();
            SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x0013);
            fadeTimer.Start();
        } else {
            Opacity = targetAlpha;
            SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x0013);
        }
        Invalidate();
    }

    public void Dismiss() {
        fadeTimer.Stop();
        animBoundsActive = false;
        MouseInside = false;
        draggingHeader = false;
        resizingLeft = false;
        draggingScrollbar = false;
        if (Visible) Hide();
    }

    static GraphicsPath RoundedPath(Rectangle r, int rad) {
        var p = new GraphicsPath();
        int d = Math.Max(2, rad * 2);
        p.AddArc(r.X, r.Y, d, d, 180, 90);
        p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        p.CloseFigure();
        return p;
    }

    void DrawBtn(Graphics g, string id, string lbl, ref int x, int y, Color bg, Color fg, Color border, bool bold = false) {
        using (var f = new Font("Microsoft YaHei UI", 8.0f, bold ? FontStyle.Bold : FontStyle.Regular)) {
            Size sz = TextRenderer.MeasureText(g, lbl, f, Size.Empty, Flags);
            int w = sz.Width + S(12);
            int h = Math.Max(S(24), sz.Height + S(6));
            var r = new Rectangle(x, y, w, h);
            buttons[id] = r;
            using (var p = RoundedPath(r, S(6))) {
                using (var b = new SolidBrush(bg)) g.FillPath(b, p);
                if (border != Color.Transparent) using (var pen = new Pen(border, 1f)) g.DrawPath(pen, p);
            }
            TextRenderer.DrawText(g, lbl, f, r, fg, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            x += w + S(5);
        }
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        buttons.Clear();
        collocationHitRects.Clear();
        scrollTrackRect = Rectangle.Empty;
        scrollThumbRect = Rectangle.Empty;

        using (var bgb = new SolidBrush(Bg)) g.FillRectangle(bgb, ClientRectangle);
        using (var rim = RoundedPath(new Rectangle(0, 0, Width - 1, Height - 1), S(10)))
        using (var pen = new Pen(Pinned ? Color.FromArgb(145, Accent.R, Accent.G, Accent.B) : BorderCol, Pinned ? 1.5f : 1f)) g.DrawPath(pen, rim);

        if (Collapsed) {
            using (var ap = new Pen(Accent, 2f)) g.DrawLine(ap, S(10), 1, Width - S(10), 1);
            var expandR = new Rectangle(S(6), S(4), Width - S(12), Height - S(8));
            buttons["panel_expand"] = expandR;
            using (var f = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Bold)) {
                string lbl = HasPendingNewDialogue ? "句子分析 ●" : (IsDeepStreaming ? "分析中 ◂" : "句子分析 ◂");
                TextRenderer.DrawText(g, lbl, f, expandR, HasPendingNewDialogue ? Amber : Accent, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            }
            return;
        }

        // Subtle cyan top accent hairline (turns Mint when Qwen3 deep analysis is cached/complete)
        Color topBarCol = IsDeepStreaming ? Amber : (FromCache ? Mint : Accent);
        using (var ap = new Pen(Color.FromArgb(185, topBarCol.R, topBarCol.G, topBarCol.B), 2f))
            g.DrawLine(ap, S(14), 1, Width - S(14), 1);

        int padX = S(12);
        int y = S(10);

        // --- Header ---
        using (var tf = new Font("Microsoft YaHei UI", 10.0f, FontStyle.Bold))
        using (var sf = new Font("Microsoft YaHei UI", 7.8f)) {
            int closeW = S(24), colW = S(34), pinW = S(Pinned ? 46 : 36);
            var closeR = new Rectangle(Width - padX - closeW, y, closeW, S(24));
            var colR = new Rectangle(closeR.Left - S(4) - colW, y, colW, S(24));
            var pinR = new Rectangle(colR.Left - S(4) - pinW, y, pinW, S(24));
            buttons["panel_close"] = closeR;
            buttons["panel_collapse"] = colR;
            buttons["panel_pin"] = pinR;

            using (var bPin = new SolidBrush(Pinned ? AccentBg : Surface))
            using (var pPin = RoundedPath(pinR, S(5))) g.FillPath(bPin, pPin);
            TextRenderer.DrawText(g, Pinned ? "固定旧句" : "固定", sf, pinR, Pinned ? Accent : TextMuted, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

            using (var bCol = new SolidBrush(Surface))
            using (var pCol = RoundedPath(colR, S(5))) g.FillPath(bCol, pCol);
            TextRenderer.DrawText(g, "收起", sf, colR, TextMuted, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

            using (var bCl = new SolidBrush(Surface))
            using (var pCl = RoundedPath(closeR, S(5))) g.FillPath(bCl, pCl);
            TextRenderer.DrawText(g, "×", tf, closeR, TextSub, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

            int titleW = Math.Max(S(70), pinR.Left - padX - S(6));
            string hdr = "句子分析" + (GameName != "" ? " · " + GameName : "");
            TextRenderer.DrawText(g, hdr, tf, new Rectangle(padX, y, titleW, S(24)), TextMain, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        }
        y += S(28);

        // --- Staged Progress Feedback Bar (Stage 3 + Stage 5) ---
        if (IsDeepStreaming || IsLoading || AnalysisStageText != "") {
            var track = new Rectangle(padX, y, Width - padX * 2, S(3));
            using (var tb = new SolidBrush(Color.FromArgb(36, 44, 58))) g.FillRectangle(tb, track);
            float pct = IsLoading ? 0.12f : Math.Max(0.08f, Math.Min(1.0f, AnalysisProgress));
            int fillW = (int)Math.Round(track.Width * pct);
            Color barCol = IsDeepStreaming ? Amber : (FromCache ? Mint : Accent);
            using (var fb = new SolidBrush(barCol)) g.FillRectangle(fb, track.X, track.Y, fillW, track.Height);
            y += S(5);
            if (AnalysisStageText != "") {
                using (var sf = new Font("Microsoft YaHei UI", 7.4f)) {
                    TextRenderer.DrawText(g, AnalysisStageText, sf, new Rectangle(padX, y, Width - padX * 2, S(15)), barCol, Flags | TextFormatFlags.EndEllipsis);
                }
                y += S(17);
            }
        }

        // --- Optional New Dialogue Banner ---
        if (HasPendingNewDialogue) {
            var banner = new Rectangle(padX, y, Width - padX * 2, S(28));
            using (var bp = RoundedPath(banner, S(6)))
            using (var bb = new SolidBrush(Color.FromArgb(46, 38, 22))) g.FillPath(bb, bp);
            using (var bp = RoundedPath(banner, S(6)))
            using (var bpen = new Pen(Color.FromArgb(140, Amber.R, Amber.G, Amber.B), 1f)) g.DrawPath(bpen, bp);
            var swBtn = new Rectangle(banner.Right - S(68), banner.Y + S(3), S(62), S(22));
            buttons["panel_switch_new"] = swBtn;
            using (var sp = RoundedPath(swBtn, S(4)))
            using (var sb = new SolidBrush(Amber)) g.FillPath(sb, sp);
            using (var f = new Font("Microsoft YaHei UI", 7.8f, FontStyle.Bold)) {
                TextRenderer.DrawText(g, "切换新句", f, swBtn, Color.FromArgb(18, 20, 26), Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                TextRenderer.DrawText(g, "新对白：" + PendingDialoguePreview, f, new Rectangle(banner.X + S(8), banner.Y, swBtn.Left - banner.X - S(12), banner.Height), Amber, Flags | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            }
            y += S(34);
        }

        // --- 4 Analysis Tabs ---
        int tx = padX;
        DrawBtn(g, "ptab_trans", "翻译", ref tx, y, ActiveTab == "trans" ? AccentBg : Surface, ActiveTab == "trans" ? Accent : TextSub, ActiveTab == "trans" ? Accent : BorderCol, ActiveTab == "trans");
        DrawBtn(g, "ptab_structure", "句子结构", ref tx, y, ActiveTab == "structure" ? AccentBg : Surface, ActiveTab == "structure" ? Accent : TextSub, ActiveTab == "structure" ? Accent : BorderCol, ActiveTab == "structure");
        DrawBtn(g, "ptab_collocations", "短语搭配", ref tx, y, ActiveTab == "collocations" ? AccentBg : Surface, ActiveTab == "collocations" ? Accent : TextSub, ActiveTab == "collocations" ? Accent : BorderCol, ActiveTab == "collocations");
        DrawBtn(g, "ptab_notes", "重点精讲", ref tx, y, ActiveTab == "notes" ? AccentBg : Surface, ActiveTab == "notes" ? Accent : TextSub, ActiveTab == "notes" ? Accent : BorderCol, ActiveTab == "notes");
        y += S(32);

        using (var div = new Pen(Color.FromArgb(40, 48, 64), 1f)) g.DrawLine(div, padX, y, Width - padX, y);
        y += S(8);

        // --- Scrollable Body Viewport ---
        int footerH = S(38) + (Toast != "" ? S(20) : 0);
        Rectangle bodyRect = new Rectangle(padX, y, Width - padX * 2 - S(6), Math.Max(S(80), Height - y - footerH));
        var state = g.Save();
        g.SetClip(bodyRect);
        int cy = bodyRect.Y - scrollY;
        int cw = bodyRect.Width;

        if (IsLoading) {
            using (var bf = new Font("Microsoft YaHei UI", 9.2f))
                TextRenderer.DrawText(g, "正在结合上下文分析当前句子…", bf, new Rectangle(bodyRect.X, cy + S(12), cw, S(28)), TextSub, Flags);
            cy += S(48);
        } else if (ActiveTab == "trans") {
            cy = PaintTranslationTab(g, bodyRect.X, cy, cw);
        } else if (ActiveTab == "structure") {
            cy = PaintStructureTab(g, bodyRect.X, cy, cw);
        } else if (ActiveTab == "collocations") {
            cy = PaintCollocationsTab(g, bodyRect.X, cy, cw);
        } else {
            cy = PaintNotesTab(g, bodyRect.X, cy, cw);
        }

        int totalContentH = (cy + scrollY) - bodyRect.Y + S(12);
        maxScrollY = Math.Max(0, totalContentH - bodyRect.Height);
        if (scrollY > maxScrollY) scrollY = maxScrollY;
        g.Restore(state);

        // Interactive scrollbar indicator (supports mouse dragging)
        if (maxScrollY > 0) {
            int sbW = S(5);
            int sbX = Width - S(9);
            scrollTrackRect = new Rectangle(sbX - S(3), bodyRect.Y, sbW + S(6), bodyRect.Height);
            int thumbH = Math.Max(S(26), (int)(bodyRect.Height * (bodyRect.Height / (double)Math.Max(1, totalContentH))));
            int thumbY = bodyRect.Y + (int)((bodyRect.Height - thumbH) * (scrollY / (double)maxScrollY));
            scrollThumbRect = new Rectangle(sbX, thumbY, sbW, thumbH);
            using (var tb = new SolidBrush(Color.FromArgb(30, 38, 52)))
                g.FillRectangle(tb, sbX, bodyRect.Y, sbW, bodyRect.Height);
            using (var sb = new SolidBrush(draggingScrollbar ? Accent : Color.FromArgb(88, 106, 136)))
            using (var sp = RoundedPath(scrollThumbRect, S(2)))
                g.FillPath(sb, sp);
        }

        // --- Toast + Bottom Action Bar (opaque mask prevents GDI TextRenderer bleed when scrolled) ---
        int footY = Height - S(34);
        int footMaskTop = footY - (Toast != "" ? S(22) : S(5));
        using (var fb = new SolidBrush(Bg)) g.FillRectangle(fb, 1, footMaskTop, Width - 2, Height - footMaskTop - 1);
        using (var bp = RoundedPath(new Rectangle(0, 0, Width - 1, Height - 1), S(10)))
        using (var pen = new Pen(Pinned ? Amber : BorderCol, Pinned ? 1.4f : 1.1f)) g.DrawPath(pen, bp);
        if (Toast != "") {
            using (var tf = new Font("Microsoft YaHei UI", 7.8f))
                TextRenderer.DrawText(g, Toast, tf, new Rectangle(padX, footY - S(19), Width - padX * 2, S(18)), Mint, Flags | TextFormatFlags.EndEllipsis);
        }
        using (var div2 = new Pen(Color.FromArgb(40, 48, 64), 1f)) g.DrawLine(div2, padX, footY - S(4), Width - padX, footY - S(4));
        int bx = padX;
        DrawBtn(g, "pact_save", "收藏句子", ref bx, footY, Surface, TextMain, BorderCol);
        DrawBtn(g, "pact_copy_en", "复制原文", ref bx, footY, Surface, TextSub, BorderCol);
        DrawBtn(g, "pact_copy_zh", "复制译文", ref bx, footY, Surface, TextSub, BorderCol);
        DrawBtn(g, "pact_anki", "+ Anki", ref bx, footY, Accent, Color.FromArgb(14, 18, 24), Color.Transparent, true);
    }

    int DrawSectionCard(Graphics g, int x, int y, int w, string title, string body, Color titleCol, Font titleFont, Font bodyFont, Color cardBg) {
        var wf = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.PreserveGraphicsClipping;
        var cf = Flags | TextFormatFlags.EndEllipsis | TextFormatFlags.PreserveGraphicsClipping;
        int th = title != "" ? TextRenderer.MeasureText(g, title, titleFont, Size.Empty, Flags).Height + S(4) : 0;
        int bh = body != "" ? TextRenderer.MeasureText(g, body, bodyFont, new Size(Math.Max(60, w - S(20)), 4000), TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix).Height + S(6) : 0;
        int h = S(14) + th + bh;
        var card = new Rectangle(x, y, w, h);
        using (var cp = RoundedPath(card, S(7)))
        using (var cb = new SolidBrush(cardBg)) g.FillPath(cb, cp);
        int iy = y + S(7);
        if (title != "") {
            TextRenderer.DrawText(g, title, titleFont, new Rectangle(x + S(10), iy, w - S(20), th), titleCol, cf);
            iy += th;
        }
        if (body != "") {
            TextRenderer.DrawText(g, body, bodyFont, new Rectangle(x + S(10), iy, w - S(20), bh), TextMain, wf);
        }
        return y + h + S(8);
    }

    int DrawSourceWithPhraseHighlights(Graphics g, int x, int y, int w, Font lblF, Font srcF) {
        string title = HasJapaneseKana(OriginalSentence) ? "日文原句" : "英文原句";
        if (HighlightedPhrase != "") title += "  ·  高亮：" + HighlightedPhrase;
        var wf = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix;
        string sentence = OriginalSentence ?? "";
        int innerW = Math.Max(60, w - S(20));
        int th = TextRenderer.MeasureText(g, title, lblF, Size.Empty, Flags).Height + S(4);
        int bh = sentence != "" ? TextRenderer.MeasureText(g, sentence, srcF, new Size(innerW, 4000), wf).Height + S(6) : S(20);

        // Collect phrase chips matched in the source sentence for visual correspondence
        var matchedSpans = new List<string>();
        if (HighlightedPhrase != "" && sentence.IndexOf(HighlightedPhrase, StringComparison.OrdinalIgnoreCase) >= 0) {
            matchedSpans.Add(HighlightedPhrase);
        }
        foreach (var c in Collocations) {
            if (!string.IsNullOrWhiteSpace(c.Text) && sentence.IndexOf(c.Text, StringComparison.OrdinalIgnoreCase) >= 0) {
                if (!matchedSpans.Any(s => string.Equals(s, c.Text, StringComparison.OrdinalIgnoreCase))) {
                    matchedSpans.Add(c.Text);
                }
            }
            if (matchedSpans.Count >= 4) break;
        }
        int chipsH = matchedSpans.Count > 0 ? S(24) : 0;
        int h = S(14) + th + bh + chipsH;
        var card = new Rectangle(x, y, w, h);
        using (var cp = RoundedPath(card, S(7)))
        using (var cb = new SolidBrush(SurfaceAlt)) g.FillPath(cb, cp);
        if (HighlightedPhrase != "") {
            using (var cp = RoundedPath(card, S(7)))
            using (var pen = new Pen(Color.FromArgb(140, Accent.R, Accent.G, Accent.B), 1f)) g.DrawPath(pen, cp);
        }
        int iy = y + S(7);
        TextRenderer.DrawText(g, title, lblF, new Rectangle(x + S(10), iy, innerW, th), HighlightedPhrase != "" ? Accent : TextMuted, Flags | TextFormatFlags.EndEllipsis);
        iy += th;

        // Render source text; highlight matched substring inline when single-line or clean wrap
        if (sentence != "") {
            // Paint subtle highlight markers behind matched phrases using segmented word draw when active
            if (matchedSpans.Count > 0 && sentence.Length <= 260) {
                DrawHighlightedSentence(g, sentence, matchedSpans, srcF, new Rectangle(x + S(10), iy, innerW, bh));
            } else {
                TextRenderer.DrawText(g, sentence, srcF, new Rectangle(x + S(10), iy, innerW, bh), TextMain, wf);
            }
            iy += bh;
        }

        // Interactive phrase-correspondence chips below source text
        if (matchedSpans.Count > 0) {
            int cx = x + S(10);
            using (var cf = new Font("Microsoft YaHei UI", 7.4f, FontStyle.Bold)) {
                foreach (string span in matchedSpans) {
                    bool active = string.Equals(span, HighlightedPhrase, StringComparison.OrdinalIgnoreCase);
                    Size sz = TextRenderer.MeasureText(g, span, cf, Size.Empty, Flags);
                    int cw = Math.Min(innerW, sz.Width + S(10));
                    if (cx + cw > x + w - S(10)) break;
                    var cr = new Rectangle(cx, iy, cw, S(19));
                    buttons["ph_focus:" + span] = cr;
                    using (var p = RoundedPath(cr, S(4)))
                    using (var b = new SolidBrush(active ? Color.FromArgb(52, 88, 108) : Color.FromArgb(46, 38, 24))) g.FillPath(b, p);
                    TextRenderer.DrawText(g, span, cf, cr, active ? Accent : Amber, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
                    cx += cw + S(5);
                }
            }
        }
        return y + h + S(8);
    }

    void DrawHighlightedSentence(Graphics g, string sentence, List<string> spans, Font font, Rectangle box) {
        // Compute highlighted character mask
        int len = sentence.Length;
        byte[] mask = new byte[len]; // 0=normal, 1=collocation(amber), 2=active(cyan)
        foreach (string sp in spans) {
            if (string.IsNullOrEmpty(sp)) continue;
            bool isPrimary = string.Equals(sp, HighlightedPhrase, StringComparison.OrdinalIgnoreCase);
            int idx = sentence.IndexOf(sp, StringComparison.OrdinalIgnoreCase);
            if (idx >= 0) {
                byte val = isPrimary ? (byte)2 : (byte)1;
                for (int k = idx; k < Math.Min(len, idx + sp.Length); k++) {
                    if (val > mask[k]) mask[k] = val;
                }
            }
        }
        int lineH = TextRenderer.MeasureText(g, "Ag", font, Size.Empty, Flags).Height + S(2);
        int curX = box.X, curY = box.Y;
        var clipFlags = Flags | TextFormatFlags.PreserveGraphicsClipping;
        var segments = new List<Tuple<string, byte>>();
        if (HasJapaneseKana(sentence) || sentence.IndexOf(' ') < 0) {
            // CJK/Japanese: split cleanly by mask runs + single characters for exact substring highlighting and clean wrap
            for (int k = 0; k < len; k++) {
                segments.Add(Tuple.Create(sentence[k].ToString(), mask[k]));
            }
        } else {
            var tokens = Regex.Matches(sentence, @"\s+|[^\s]+");
            foreach (Match m in tokens) {
                int start = m.Index, end = m.Index + m.Length;
                int cur = start;
                while (cur < end) {
                    byte tag = mask[cur];
                    int nxt = cur + 1;
                    while (nxt < end && mask[nxt] == tag) nxt++;
                    segments.Add(Tuple.Create(sentence.Substring(cur, nxt - cur), tag));
                    cur = nxt;
                }
            }
        }
        foreach (var seg in segments) {
            string tok = seg.Item1;
            byte tag = seg.Item2;
            Size sz = TextRenderer.MeasureText(g, tok, font, Size.Empty, Flags);
            if (curX > box.X && curX + sz.Width > box.Right && !string.IsNullOrWhiteSpace(tok)) {
                curX = box.X;
                curY += lineH;
                if (curY + lineH > box.Bottom + lineH) break;
            }
            if (curX == box.X && string.IsNullOrWhiteSpace(tok)) continue;
            if (tag > 0 && !string.IsNullOrWhiteSpace(tok)) {
                var hiR = new Rectangle(curX, curY, sz.Width, lineH - 1);
                Color fill = tag == 2 ? Color.FromArgb(62, Accent.R, Accent.G, Accent.B) : Color.FromArgb(46, Amber.R, Amber.G, Amber.B);
                using (var b = new SolidBrush(fill)) g.FillRectangle(b, hiR);
                using (var p = new Pen(tag == 2 ? Accent : Amber, 1.3f)) g.DrawLine(p, hiR.Left, hiR.Bottom, hiR.Right, hiR.Bottom);
            }
            TextRenderer.DrawText(g, tok, font, new Point(curX, curY), tag == 2 ? Color.White : TextMain, clipFlags);
            curX += sz.Width;
        }
    }

    int PaintTranslationTab(Graphics g, int x, int y, int w) {
        using (var lblF = new Font("Microsoft YaHei UI", 8.0f, FontStyle.Bold))
        using (var zhF = new Font("Microsoft YaHei UI", 11.0f, FontStyle.Bold))
        using (var srcF = CreateScriptFont(OriginalSentence, 9.6f))
        using (var bodyF = new Font("Microsoft YaHei UI", 8.8f)) {
            // 1. Prominent Natural Chinese Translation
            string confTag = AmbiguityFlag ? "自然译文 · 存在语境歧义" : ("自然译文" + (Confidence == "high" ? "" : " · 置信度中"));
            if (ProviderLabel != "") confTag += "  ·  " + ProviderLabel;
            y = DrawSectionCard(g, x, y, w, confTag, TranslatedText != "" ? TranslatedText : "暂无译文", AmbiguityFlag ? Amber : Accent, lblF, zhF, Surface);

            // 2. Original Sentence with CN/EN/JA Script Font & Correlated Phrase Highlighting
            y = DrawSourceWithPhraseHighlights(g, x, y, w, lblF, srcF);

            // 3. Tone & Intent + Context
            if (ToneAndIntent != "" || ContextSummary != "") {
                string meta = (ToneAndIntent != "" ? "语气：" + ToneAndIntent : "")
                    + (ContextSummary != "" ? ((ToneAndIntent != "" ? "\n" : "") + ContextSummary) : "");
                y = DrawSectionCard(g, x, y, w, "语境与语气", meta, Mint, lblF, bodyF, SurfaceAlt);
            }

            // 4. Ambiguity Notice if flagged
            if (AmbiguityFlag && AmbiguityReason != "") {
                y = DrawSectionCard(g, x, y, w, "歧义提示", AmbiguityReason, Amber, lblF, bodyF, Color.FromArgb(38, 32, 22));
            }

            // 5. Key Expressions Summary (Ranked by relevance & verification)
            if (Collocations.Count > 0) {
                var sb = new StringBuilder();
                foreach (var c in Collocations.Take(4)) {
                    sb.AppendLine("• " + c.Text + " [" + c.Category + "]：" + (c.ContextMeaning != "" && c.ContextMeaning != "Qwen3 语境精讲" ? c.ContextMeaning : c.Meaning));
                }
                y = DrawSectionCard(g, x, y, w, "语境核心表达（按相关性排序）", sb.ToString().Trim(), Amber, lblF, bodyF, SurfaceAlt);
            }

            // 6. Disambiguation & Translation Notes
            var allNotes = new List<string>();
            allNotes.AddRange(DisambiguationNotes);
            allNotes.AddRange(TranslationNotes);
            if (allNotes.Count > 0) {
                var sb = new StringBuilder();
                foreach (var n in allNotes.Distinct().Take(4)) sb.AppendLine("• " + n);
                y = DrawSectionCard(g, x, y, w, "翻译与消歧说明", sb.ToString().Trim(), TextSub, lblF, bodyF, SurfaceAlt);
            }
        }
        return y;
    }

    int PaintStructureTab(Graphics g, int x, int y, int w) {
        using (var lblF = new Font("Microsoft YaHei UI", 8.0f, FontStyle.Bold))
        using (var pillF = new Font("Microsoft YaHei UI", 7.8f, FontStyle.Bold))
        using (var srcF = CreateScriptFont(OriginalSentence, 8.8f))
        using (var bodyF = new Font("Microsoft YaHei UI", 8.8f)) {
            // 1. Visual Syntax Pill Chain (S -> V -> O / Japanese Topic-Predicate Flow)
            bool isJa = HasJapaneseKana(OriginalSentence);
            var pills = new List<Tuple<string, string, Color>>();
            pills.Add(Tuple.Create(isJa ? "主题/主语" : "主语 S", SkeletonSubject != "" ? SkeletonSubject : "（省略/隐含）", Accent));
            pills.Add(Tuple.Create(isJa ? "核心谓语" : "谓语 V", SkeletonPredicate != "" ? SkeletonPredicate : "（无显式谓语）", Amber));
            if (SkeletonObject != "" && SkeletonObject != "无") {
                pills.Add(Tuple.Create(isJa ? "宾语/补足" : "宾/表 O", SkeletonObject, Mint));
            }
            int cardTop = y;
            int headerH = S(22);
            int rowH = S(44);
            int cardH = S(16) + headerH + pills.Count * rowH;
            var skCard = new Rectangle(x, cardTop, w, cardH);
            using (var cp = RoundedPath(skCard, S(7)))
            using (var cb = new SolidBrush(Surface)) g.FillPath(cb, cp);
            string patTitle = "句法结构图谱 · " + (PatternType != "" ? PatternType : "基础句型");
            TextRenderer.DrawText(g, patTitle, lblF, new Rectangle(x + S(10), cardTop + S(7), w - S(20), headerH), Accent, Flags | TextFormatFlags.EndEllipsis);

            int py = cardTop + S(10) + headerH;
            for (int i = 0; i < pills.Count; i++) {
                var p = pills[i];
                var badgeR = new Rectangle(x + S(12), py + S(4), S(62), S(24));
                using (var bp = RoundedPath(badgeR, S(5)))
                using (var bb = new SolidBrush(Color.FromArgb(36, p.Item3.R, p.Item3.G, p.Item3.B))) g.FillPath(bb, bp);
                using (var bp = RoundedPath(badgeR, S(5)))
                using (var bpen = new Pen(Color.FromArgb(150, p.Item3.R, p.Item3.G, p.Item3.B), 1f)) g.DrawPath(bpen, bp);
                TextRenderer.DrawText(g, p.Item1, pillF, badgeR, p.Item3, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

                var valR = new Rectangle(badgeR.Right + S(8), py + S(2), w - (badgeR.Right - x) - S(18), S(32));
                TextRenderer.DrawText(g, p.Item2, srcF, valR, TextMain, TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);

                if (i < pills.Count - 1) {
                    using (var lpen = new Pen(Color.FromArgb(90, 120, 148), 1.2f)) {
                        int lx = badgeR.Left + badgeR.Width / 2;
                        g.DrawLine(lpen, lx, badgeR.Bottom + S(2), lx, py + rowH + S(2));
                    }
                }
                py += rowH;
            }
            y = cardTop + cardH + S(8);

            if (TenseVoice != "") {
                y = DrawSectionCard(g, x, y, w, "时态 / 语态 / 语气", TenseVoice, Mint, lblF, bodyF, SurfaceAlt);
            }

            // 2. Clause & Modifier Hierarchy Tree
            if (ClausesAndModifiers.Count > 0) {
                for (int idx = 0; idx < ClausesAndModifiers.Count; idx++) {
                    var node = ClausesAndModifiers[idx];
                    string branch = (idx == ClausesAndModifiers.Count - 1 ? "└─ " : "├─ ") + node.Label;
                    y = DrawSectionCard(g, x, y, w, branch, node.Content, node.TagColor, lblF, bodyF, SurfaceAlt);
                }
            } else {
                y = DrawSectionCard(g, x, y, w, "从句与修饰树", "当前句结构清晰，未包含复杂嵌套从句。", TextMuted, lblF, bodyF, SurfaceAlt);
            }
        }
        return y;
    }

    int PaintCollocationsTab(Graphics g, int x, int y, int w) {
        using (var lblF = new Font("Microsoft YaHei UI", 8.4f, FontStyle.Bold))
        using (var bodyF = new Font("Microsoft YaHei UI", 8.6f))
        using (var btnF = new Font("Microsoft YaHei UI", 7.4f, FontStyle.Bold)) {
            if (Collocations.Count == 0) {
                return DrawSectionCard(g, x, y, w, "短语搭配", "当前句未检测到需要整体记忆的特殊固定搭配或习语。", TextMuted, lblF, bodyF, SurfaceAlt);
            }
            for (int i = 0; i < Collocations.Count; i++) {
                var c = Collocations[i];
                var sb = new StringBuilder();
                if (!string.IsNullOrWhiteSpace(c.ContextMeaning) && c.ContextMeaning != "Qwen3 语境精讲") {
                    sb.AppendLine("语境义：" + c.ContextMeaning);
                    if (!string.IsNullOrWhiteSpace(c.Meaning) && c.Meaning != c.ContextMeaning) sb.AppendLine("基础义：" + c.Meaning);
                } else if (!string.IsNullOrWhiteSpace(c.Meaning)) {
                    sb.AppendLine("释义：" + c.Meaning);
                }
                if (!string.IsNullOrWhiteSpace(c.Structure) && !string.Equals(c.Structure, c.Text, StringComparison.OrdinalIgnoreCase)) sb.AppendLine("结构：" + c.Structure);
                if (!string.IsNullOrWhiteSpace(c.Restriction)) sb.AppendLine("注意：" + c.Restriction);
                if (!string.IsNullOrWhiteSpace(c.ExampleEn)) sb.AppendLine("例句：" + c.ExampleEn + (!string.IsNullOrWhiteSpace(c.ExampleZh) ? "\n译文：" + c.ExampleZh : ""));
                if (!string.IsNullOrWhiteSpace(c.Tip)) sb.AppendLine("提示：" + c.Tip);
                string title = c.Text + "  ·  " + c.Category + (c.Verified ? "" : "（可能搭配）");
                bool isFocused = string.Equals(c.Text, HighlightedPhrase, StringComparison.OrdinalIgnoreCase);
                int cardStartY = y;
                y = DrawSectionCard(g, x, y, w, title, sb.ToString().Trim(), isFocused ? Accent : (c.Verified ? Amber : TextSub), lblF, bodyF, isFocused ? Color.FromArgb(28, 42, 56) : Surface);
                var cardRect = new Rectangle(x, cardStartY, w, y - cardStartY - S(8));
                collocationHitRects.Add(new KeyValuePair<string, Rectangle>(c.Text, cardRect));
                // Compact on-demand Qwen3 phrase deep-dive button in top-right of each collocation card
                var deepBtn = new Rectangle(x + w - S(52), cardStartY + S(5), S(44), S(19));
                buttons["pact_phrase_deep:" + c.Text] = deepBtn;
                using (var dp = RoundedPath(deepBtn, S(4)))
                using (var db = new SolidBrush(AccentBg)) g.FillPath(db, dp);
                TextRenderer.DrawText(g, "精讲", btnF, deepBtn, Accent, Flags | TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            }
        }
        return y;
    }

    int PaintNotesTab(Graphics g, int x, int y, int w) {
        using (var lblF = new Font("Microsoft YaHei UI", 8.2f, FontStyle.Bold))
        using (var bodyF = new Font("Microsoft YaHei UI", 8.8f)) {
            bool any = false;
            if (GrammarNotes.Count > 0) {
                any = true;
                var sb = new StringBuilder();
                foreach (var n in GrammarNotes.Distinct()) sb.AppendLine("• " + n);
                y = DrawSectionCard(g, x, y, w, "语法难点与辨析", sb.ToString().Trim(), Accent, lblF, bodyF, Surface);
            }
            if (DisambiguationNotes.Count > 0) {
                any = true;
                var sb = new StringBuilder();
                foreach (var n in DisambiguationNotes.Distinct()) sb.AppendLine("• " + n);
                y = DrawSectionCard(g, x, y, w, "语境消歧", sb.ToString().Trim(), Amber, lblF, bodyF, SurfaceAlt);
            }
            if (StudyTips.Count > 0) {
                any = true;
                var sb = new StringBuilder();
                foreach (var n in StudyTips.Distinct()) sb.AppendLine("• " + n);
                y = DrawSectionCard(g, x, y, w, "学习建议与易错点", sb.ToString().Trim(), Mint, lblF, bodyF, SurfaceAlt);
            }
            if (!any) {
                y = DrawSectionCard(g, x, y, w, "重点精讲", "本句表达直观，暂无额外易错语法难点。", TextMuted, lblF, bodyF, SurfaceAlt);
            }
        }
        return y;
    }

    protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); MouseInside = true; }
    protected override void OnMouseLeave(EventArgs e) {
        base.OnMouseLeave(e);
        if (!ClientRectangle.Contains(PointToClient(Cursor.Position))) MouseInside = false;
    }

    protected override void OnMouseWheel(MouseEventArgs e) {
        base.OnMouseWheel(e);
        if (maxScrollY > 0 && !Collapsed) {
            scrollY = Math.Max(0, Math.Min(maxScrollY, scrollY - Math.Sign(e.Delta) * S(34)));
            Invalidate();
        }
    }

    protected override void OnMouseDown(MouseEventArgs e) {
        base.OnMouseDown(e);
        if (e.Button != MouseButtons.Left) return;
        foreach (var kv in buttons) {
            if (kv.Value.Contains(e.Location)) {
                if (kv.Key == "ptab_trans") { ActiveTab = "trans"; scrollY = 0; Invalidate(); return; }
                if (kv.Key == "ptab_structure") { ActiveTab = "structure"; scrollY = 0; Invalidate(); return; }
                if (kv.Key == "ptab_collocations") { ActiveTab = "collocations"; scrollY = 0; Invalidate(); return; }
                if (kv.Key == "ptab_notes") { ActiveTab = "notes"; scrollY = 0; Invalidate(); return; }
                if (kv.Key.StartsWith("ph_focus:", StringComparison.Ordinal)) {
                    string sp = kv.Key.Substring("ph_focus:".Length);
                    HighlightedPhrase = string.Equals(HighlightedPhrase, sp, StringComparison.OrdinalIgnoreCase) ? "" : sp;
                    Invalidate();
                    return;
                }
                if (OnAction != null) OnAction(kv.Key);
                return;
            }
        }
        // Interactive scrollbar drag
        if (!Collapsed && maxScrollY > 0 && !scrollTrackRect.IsEmpty && scrollTrackRect.Contains(e.Location)) {
            draggingScrollbar = true;
            scrollDragStartY = e.Y;
            scrollDragStartOffset = scrollY;
            Invalidate();
            return;
        }
        // Clicking a collocation card highlights its corresponding span in the source sentence
        foreach (var ch in collocationHitRects) {
            if (ch.Value.Contains(e.Location)) {
                HighlightedPhrase = ch.Key;
                Invalidate();
                return;
            }
        }
        if (!Collapsed && e.X <= S(8)) {
            resizingLeft = true;
            dragStartScreen = Cursor.Position;
            dragStartBounds = Bounds;
        } else if (!Collapsed && e.Y <= S(38)) {
            draggingHeader = true;
            dragStartScreen = Cursor.Position;
            dragStartBounds = Bounds;
        }
    }

    protected override void OnMouseMove(MouseEventArgs e) {
        base.OnMouseMove(e);
        if (draggingScrollbar && maxScrollY > 0 && !scrollTrackRect.IsEmpty) {
            int trackTravel = Math.Max(1, scrollTrackRect.Height - scrollThumbRect.Height);
            int dy = e.Y - scrollDragStartY;
            scrollY = Math.Max(0, Math.Min(maxScrollY, scrollDragStartOffset + (int)Math.Round(dy * (maxScrollY / (double)trackTravel))));
            Invalidate();
            return;
        }
        if (draggingHeader) {
            Point cur = Cursor.Position;
            int nx = dragStartBounds.X + (cur.X - dragStartScreen.X);
            int ny = dragStartBounds.Y + (cur.Y - dragStartScreen.Y);
            Location = new Point(nx, ny);
            ManualPosition = Location;
            return;
        }
        if (resizingLeft) {
            Point cur = Cursor.Position;
            int dx = cur.X - dragStartScreen.X;
            int newW = Math.Max(S(280), Math.Min(S(520), dragStartBounds.Width - dx));
            int newX = dragStartBounds.Right - newW;
            Bounds = new Rectangle(newX, dragStartBounds.Y, newW, dragStartBounds.Height);
            DesiredWidthDip = (int)Math.Round(newW / dpiScale);
            using (var path = RoundedPath(new Rectangle(0, 0, Width, Height), S(10))) {
                var old = Region; Region = new Region(path); if (old != null) old.Dispose();
            }
            Invalidate();
            return;
        }
        Cursor = (!Collapsed && e.X <= S(8)) ? Cursors.SizeWE : Cursors.Default;
    }

    protected override void OnMouseUp(MouseEventArgs e) {
        base.OnMouseUp(e);
        bool changed = draggingHeader || resizingLeft;
        draggingHeader = false;
        resizingLeft = false;
        if (draggingScrollbar) {
            draggingScrollbar = false;
            Invalidate();
        }
        if (changed && OnGeometryChanged != null) {
            OnGeometryChanged(DesiredWidthDip, PreferredSide, ManualPosition);
        }
    }
}

// --- Form 1: Unified-Token Per-Word Hit Layer, Hover Lookup, Independent Phrase Drag & Menu Auto-Hide ---
class ReadingLayer : LayeredAlphaOverlay {
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int l, t, r, b; }
    [StructLayout(LayoutKind.Sequential)] struct Pt { public int x, y; }
    [DllImport("user32")] static extern bool GetClientRect(IntPtr h, out Rect r);
    [DllImport("user32")] static extern bool ClientToScreen(IntPtr h, ref Pt p);
    [DllImport("user32")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32")] static extern bool RegisterHotKey(IntPtr h, int id, uint mod, uint key);
    [DllImport("user32")] static extern bool UnregisterHotKey(IntPtr h, int id);
    [DllImport("user32")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    [DllImport("user32")] static extern bool GetCursorPos(out Pt lpPoint);
    [DllImport("user32")] static extern short GetAsyncKeyState(int vKey);

    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 140 };
    readonly System.Windows.Forms.Timer pointerTimer = new System.Windows.Forms.Timer { Interval = 28 };
    readonly System.Windows.Forms.Timer hoverTimer = new System.Windows.Forms.Timer { Interval = 150 };
    readonly System.Windows.Forms.Timer closeTimer = new System.Windows.Forms.Timer { Interval = 260 };
    readonly ImmersivePopover popover = new ImmersivePopover();
    readonly InGameAnalysisPanel analysisPanel = new InGameAnalysisPanel();
    readonly TranslationBar transBar = new TranslationBar();

    readonly string exe, gameDir, layoutPath, key, authority;
    readonly int targetPid;
    readonly Process owner;
    Process game;
    string session, source = "";
    Dictionary<string, object> line = new Dictionary<string, object>();
    Dictionary<string, object> states = new Dictionary<string, object>();
    int seq = 0, pulse = 0, pollTick = 0, lineGen = 0, prefsTick = 0, probeTick = 0;
    long pendingPaint;
    string timingPath;
    bool modeHotkey, escHotkey, debugHotkey, emergencyHotkey, analysisHotkey, busyPoll;
    bool prevLeftDown = false;

    // V0.5.1 Preferences
    bool immersiveEnabled = true, learningMode = true, hoverLookup = true, clickLookup = true, phraseDrag = true;
    bool aiContext = false, newWordHighlight = false, transHoverReveal = true, debugHitboxes = false;
    int hoverDelayMs = 150, blurLevel = 2, transYOffset = 16;
    float boxX = 0.16375f, boxY = 0.600f, boxW = 0.675f, boxH = 0.36f; // Pixel-calibrated to Narcissu 800x600: X=131, Y=360, W=540
    float popupAlpha = 0.95f, popupFontPt = 10f, transFontPt = 13.5f, transAlpha = 0.95f;
    string translationMode = "blurred", translationPosition = "auto_below", popupPosition = "auto";
    string highlightColor = "crimson", phraseHighlightColor = "amber", accent = "en-US", ankiUrl = "http://127.0.0.1:8765";
    bool isNarcissu = false;

    // Non-dialogue menu detection, live bottom-text probe & pixel-exact word alignment
    bool gameShowsDialogue = true;
    bool screenHasVisibleText = true;
    int probedTextBottomClientY = 0;
    string lastPixelSig = "";
    bool pixelAligned = false;
    bool alignedFullLine = false;
    int dpRejectCount = 0;
    string activeDeepJob = "";
    string preanalyzedKey = "";

    // Dialogue lifecycle versioning, safe area & diagnostics
    string currentDialogueId = "";
    int currentRevision = 0;
    int layoutVersion = 0;
    int geometryVersion = 0;
    int rebuildCount = 0;
    Rectangle dialogueSafeAreaScreen = Rectangle.Empty;
    string diagLogPath = "";

    // Unified CoordinateMapper, HoverStateManager & HitTestDiagnostics
    readonly CoordinateMapper coordMapper = new CoordinateMapper();
    readonly HoverStateManager hoverState = new HoverStateManager();
    HitTestDiagnostics hitDiag;

    // Exact Word Hitboxes (unified DialogueToken objects, relative to tight textLinesClientRect)
    readonly List<DialogueToken> words = new List<DialogueToken>();
    readonly List<KeyValuePair<string, Rectangle>> renderTokens = new List<KeyValuePair<string, Rectangle>>();
    Rectangle textLinesClientRect = Rectangle.Empty;
    Point lastGameOrigin = Point.Empty;
    Size lastGameSize = Size.Empty;
    string lastLayoutKey = "", lastPaintKey = "";

    // Pointer state: strict separation between Word Hover/Click vs Phrase Drag
    bool mouseDown = false, isDraggingPhrase = false;
    Point dragOrigin = Point.Empty;
    int selStart = -1, selEnd = -1, hoverIdx = -1, activeWordIdx = -1;
    string activeTerm = "", activeSurface = "", activePhonetic = "", activeMeaning = "", autoJob = "", aiJob = "";
    Rectangle activeAnchorScreen = Rectangle.Empty;

    static string S(Dictionary<string, object> d, string k) {
        return d != null && d.ContainsKey(k) && d[k] != null ? Convert.ToString(d[k]) : "";
    }
    static bool B(Dictionary<string, object> d, string k, bool def) {
        return d != null && d.ContainsKey(k) && d[k] != null ? Convert.ToBoolean(d[k]) : def;
    }
    static float F(Dictionary<string, object> d, string k, float def) {
        return d != null && d.ContainsKey(k) && d[k] != null ? Convert.ToSingle(d[k]) : def;
    }

    string ActivePageText() {
        string pt = S(line, "page_text");
        return pt != "" ? pt : S(line, "text");
    }

    Dictionary<string, object> GetJson(string route) {
        using (var c = new WebClient { Proxy = null, Encoding = Encoding.UTF8 })
            return json.Deserialize<Dictionary<string, object>>(c.DownloadString(authority + "/" + route));
    }
    Dictionary<string, object> PostJson(string route, object data) {
        using (var c = new WebClient { Proxy = null, Encoding = Encoding.UTF8 }) {
            c.Headers["Content-Type"] = "application/json";
            c.Headers["Origin"] = authority;
            return json.Deserialize<Dictionary<string, object>>(c.UploadString(authority + "/" + route, json.Serialize(data)));
        }
    }

    static Color ResolveColor(string name, Color def) {
        if (name == "amber") return Color.FromArgb(228, 154, 38);
        if (name == "teal") return Color.FromArgb(42, 174, 154);
        if (name == "violet") return Color.FromArgb(156, 108, 232);
        if (name == "rose") return Color.FromArgb(232, 82, 128);
        if (name == "crimson") return Color.FromArgb(220, 56, 70);
        return def;
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x02E0) { // WM_DPICHANGED
            int newDpi = (int)(m.WParam.ToInt64() & 0xFFFF);
            coordMapper.ForceDpi(newDpi);
            lastLayoutKey = lastPixelSig = "";
            pixelAligned = false;
        }
        if (m.Msg == 0x0312) {
            int id = m.WParam.ToInt32();
            if (id == 4) { // Ctrl+Shift+F12: Global Emergency Input & Overlay Recovery (works regardless of foreground window)
                EmergencyRecover();
                return;
            }
            if (game != null && (GetForegroundWindow() == game.MainWindowHandle || (analysisPanel.IsHandleCreated && GetForegroundWindow() == analysisPanel.Handle))) {
                if (id == 1) { // Alt+L: Toggle Learning Mode vs Normal Click-Through Game Mode
                    learningMode = !learningMode;
                    if (!learningMode) { CancelDrag(); popover.Dismiss(); analysisPanel.Dismiss(); if (Visible) Hide(); if (transBar.Visible) transBar.Hide(); }
                    else { lastPaintKey = ""; }
                } else if (id == 2) { // Esc: Close popover first, else close analysis panel
                    CancelDrag();
                    if (popover.Visible || selStart >= 0) ClearSelection();
                    else if (analysisPanel.Visible) analysisPanel.Dismiss();
                } else if (id == 3) { // Alt+D: Toggle Word Hitbox Debug Mode
                    debugHitboxes = !debugHitboxes;
                    RepaintOverlay(true);
                } else if (id == 5) { // Alt+A: Toggle In-Game Sentence Analysis Panel
                    if (analysisPanel.Visible && !analysisPanel.Collapsed) {
                        analysisPanel.Dismiss();
                    } else {
                        OpenAnalysisPanel("trans");
                    }
                }
                return;
            }
        }
        base.WndProc(ref m);
    }

    void EmergencyRecover() {
        learningMode = false;
        mouseDown = false;
        isDraggingPhrase = false;
        hoverIdx = selStart = selEnd = activeWordIdx = -1;
        hoverTimer.Stop();
        closeTimer.Stop();
        popover.Dismiss();
        analysisPanel.Dismiss();
        if (transBar.Visible) transBar.Hide();
        if (Visible) Hide();
    }

    void Hotkeys(bool active) {
        if (active && !modeHotkey) modeHotkey = RegisterHotKey(Handle, 1, 0x4001, 0x4C); // Alt+L
        if (!active && modeHotkey) { UnregisterHotKey(Handle, 1); modeHotkey = false; }
        bool wantEsc = active && (popover.Visible || selStart >= 0 || analysisPanel.Visible);
        if (wantEsc && !escHotkey) escHotkey = RegisterHotKey(Handle, 2, 0x4000, 27);
        if (!wantEsc && escHotkey) { UnregisterHotKey(Handle, 2); escHotkey = false; }
        if (active && !debugHotkey) debugHotkey = RegisterHotKey(Handle, 3, 0x4001, 0x44); // Alt+D
        if (!active && debugHotkey) { UnregisterHotKey(Handle, 3); debugHotkey = false; }
        if (active && !analysisHotkey) analysisHotkey = RegisterHotKey(Handle, 5, 0x4001, 0x41); // Alt+A
        if (!active && analysisHotkey) { UnregisterHotKey(Handle, 5); analysisHotkey = false; }
        if (!emergencyHotkey) emergencyHotkey = RegisterHotKey(Handle, 4, 0x4006, 0x7B); // Ctrl+Shift+F12 (global recovery)
    }

    void CancelDrag() {
        if (!mouseDown && !isDraggingPhrase) return;
        mouseDown = false;
        isDraggingPhrase = false;
        RepaintOverlay(true);
    }

    void ClearSelection() {
        closeTimer.Stop();
        hoverTimer.Stop();
        mouseDown = false;
        isDraggingPhrase = false;
        hoverIdx = selStart = selEnd = activeWordIdx = -1;
        hoverState.InvalidateAll();
        popover.Dismiss();
        RepaintOverlay(true);
    }

    Rectangle GameClientScreenRect() {
        return new Rectangle(lastGameOrigin.X, lastGameOrigin.Y, lastGameSize.Width, lastGameSize.Height);
    }

    void UpdateDialogueSafeArea() {
        if (textLinesClientRect.IsEmpty) {
            dialogueSafeAreaScreen = Rectangle.Empty;
            return;
        }
        int left = lastGameOrigin.X + textLinesClientRect.Left - 8;
        int top = lastGameOrigin.Y + textLinesClientRect.Top - 6;
        int right = lastGameOrigin.X + textLinesClientRect.Right + 8;
        int bottomClient = Math.Max(textLinesClientRect.Bottom, probedTextBottomClientY);
        int bottom = lastGameOrigin.Y + bottomClient + 8;
        Rectangle safe = Rectangle.FromLTRB(left, top, right, bottom);
        Rectangle tb = transBar.CurrentScreenBounds;
        if (!tb.IsEmpty) safe = Rectangle.Union(safe, tb);
        dialogueSafeAreaScreen = safe;
    }

    void WriteOverlayDiag(string evt, Point mousePos, string hitWord) {
        if (diagLogPath == "") return;
        try {
            int dpi = 96;
            using (var g = CreateGraphics()) dpi = (int)Math.Round(g.DpiX);
            var payload = new {
                time = DateTime.UtcNow.ToString("o"),
                evt,
                dialogue_id = currentDialogueId,
                revision = currentRevision,
                lifecycle_state = S(line, "lifecycle_state"),
                raw_text = S(line, "raw_text"),
                visible_text = ActivePageText(),
                text_len = ActivePageText().Length,
                rebuild_count = rebuildCount,
                layout_version = layoutVersion,
                geometry_version = geometryVersion,
                word_count = words.Count,
                hitbox_count = words.Count,
                mouse = new { x = mousePos.X, y = mousePos.Y },
                hit_word = hitWord,
                popover_visible = popover.Visible,
                popover_expanded = popover.Expanded || popover.IsPhraseCard,
                popover_placement = popover.ChosenPlacement,
                popover_bounds = popover.Visible ? new { x = popover.Left, y = popover.Top, w = popover.Width, h = popover.Height } : null,
                dialogue_safe_area = !dialogueSafeAreaScreen.IsEmpty ? new { x = dialogueSafeAreaScreen.X, y = dialogueSafeAreaScreen.Y, w = dialogueSafeAreaScreen.Width, h = dialogueSafeAreaScreen.Height } : null,
                popover_overlaps_dialogue = popover.Visible && popover.OverlapsSafeArea,
                dpi,
                game_hwnd = game != null ? game.MainWindowHandle.ToInt64() : 0L
            };
            File.AppendAllText(diagLogPath, json.Serialize(payload) + "\n", Encoding.UTF8);
        } catch (Exception) { }
    }

    protected override void OnMouseCaptureChanged(EventArgs e) {
        base.OnMouseCaptureChanged(e);
        if (!Capture && (mouseDown || isDraggingPhrase)) CancelDrag();
    }

    void RecordPaint() {
        if (pendingPaint == 0 || timingPath == null) return;
        double elapsed = 1000.0 * (Stopwatch.GetTimestamp() - pendingPaint) / Stopwatch.Frequency;
        pendingPaint = 0;
        DateTimeOffset captured;
        double? c2p = DateTimeOffset.TryParse(S(line, "captured_at"), out captured)
            ? (double?)(DateTimeOffset.UtcNow - captured.ToUniversalTime()).TotalMilliseconds : null;
        try {
            File.AppendAllText(timingPath, json.Serialize(new {
                id = S(line, "id"),
                read_to_paint_ms = elapsed,
                gsm_capture_to_paint_ms = c2p,
                feed_processing_us = S(line, "feed_processing_us"),
                gsm_capture_to_feed_ms = S(line, "gsm_capture_to_feed_ms"),
                final = S(line, "text")
            }) + "\n");
        } catch (IOException) { }
    }

    void ResetGame() {
        CancelDrag();
        hoverTimer.Stop();
        closeTimer.Stop();
        popover.Dismiss();
        if (transBar.Visible) transBar.Hide();
        if (game != null) { game.Dispose(); game = null; }
        session = Guid.NewGuid().ToString("N");
        line.Clear();
        selStart = selEnd = hoverIdx = activeWordIdx = -1;
        autoJob = aiJob = "";
        lastLayoutKey = lastPaintKey = "";
        lastPixelSig = "";
        pixelAligned = false;
        screenHasVisibleText = true;
        gameShowsDialogue = true;
        probedTextBottomClientY = 0;
    }

    void Locate() {
        Process cand = null;
        foreach (var p in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(exe))) {
            if (targetPid != 0 && targetPid != p.Id) { p.Dispose(); continue; }
            bool match = false;
            try { match = p.MainWindowHandle != IntPtr.Zero && String.Equals(p.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase); }
            catch (System.ComponentModel.Win32Exception) { }
            catch (InvalidOperationException) { }
            if (!match) { p.Dispose(); continue; }
            if (cand != null) { cand.Dispose(); p.Dispose(); return; }
            cand = p;
        }
        if (cand != null) game = cand;
    }

    void SyncPrefsAsync() {
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var p = GetJson("reading/preferences");
                if (IsDisposed || !IsHandleCreated) return;
                BeginInvoke((Action)(() => {
                    immersiveEnabled = B(p, "immersive_enabled", true);
                    learningMode = B(p, "learning_mode", true);
                    hoverLookup = B(p, "hover_lookup", true);
                    hoverDelayMs = Math.Max(60, Math.Min(1200, (int)F(p, "hover_delay_ms", 150)));
                    hoverTimer.Interval = hoverDelayMs;
                    clickLookup = B(p, "click_lookup", true);
                    phraseDrag = B(p, "phrase_drag", true);
                    aiContext = B(p, "ai_context", false);
                    newWordHighlight = B(p, "new_word_highlight", false);
                    debugHitboxes = B(p, "debug_hitboxes", debugHitboxes);
                    translationMode = S(p, "translation_mode") != "" ? S(p, "translation_mode") : "blurred";
                    translationPosition = S(p, "translation_position") != "" ? S(p, "translation_position") : "auto_below";
                    transHoverReveal = B(p, "translation_hover_reveal", true);
                    popupPosition = S(p, "popup_position") != "" ? S(p, "popup_position") : "auto";
                    popupAlpha = F(p, "popup_alpha", 0.95f);
                    popupFontPt = F(p, "popup_font_size", 10f);
                    highlightColor = S(p, "highlight_color") != "" ? S(p, "highlight_color") : "crimson";
                    phraseHighlightColor = S(p, "phrase_highlight_color") != "" ? S(p, "phrase_highlight_color") : "amber";
                    accent = S(p, "accent") != "" ? S(p, "accent") : "en-US";
                    ankiUrl = S(p, "anki_url") != "" ? S(p, "anki_url") : "http://127.0.0.1:8765";
                    boxX = F(p, "box_x", 0.16375f);
                    boxY = F(p, "box_y", 0.600f);
                    boxW = F(p, "box_w", 0.675f);
                    boxH = F(p, "box_h", 0.36f);
                    transYOffset = (int)F(p, "trans_y_offset", 16);
                    transFontPt = F(p, "trans_font_size", 13.5f);
                    transAlpha = F(p, "trans_alpha", 0.95f);
                    blurLevel = (int)F(p, "blur_level", 2);
                    transBar.Mode = translationMode;
                    transBar.HoverReveal = transHoverReveal;
                    transBar.FontPt = transFontPt;
                    transBar.BlurLevel = blurLevel;
                }));
            } catch (WebException) { } catch (ObjectDisposedException) { } catch (InvalidOperationException) { }
        });
    }

    // --- Fast <0.4ms LockBits Pure-Game Screen Probe + Pixel-Exact Word Blob Alignment ---
    // WDA_EXCLUDEFROMCAPTURE hides our overlays automatically, so Narcissu renders pure white text on pure black.
    // Directly extracts exact pixel bounding boxes of every rendered line and word on screen -> ZERO line-wrap mismatch!
    void ProbeNarcissuScreen(Point origin, int cw, int ch) {
        if (!isNarcissu || cw < 320 || ch < 240) {
            gameShowsDialogue = true;
            screenHasVisibleText = true;
            probedTextBottomClientY = 0;
            return;
        }
        int topOffset = (int)(ch * 0.606f); // Strictly below scene artwork (ends at 0.593) with safe buffer
        int sx = origin.X;
        int sy = origin.Y + topOffset;
        int sw = cw;
        int sh = Math.Max(40, ch - topOffset);
        float scaleY = ch / 600f;
        try {
            using (var bmp = new Bitmap(sw, sh, PixelFormat.Format24bppRgb)) {
                using (var g = Graphics.FromImage(bmp)) g.CopyFromScreen(sx, sy, 0, 0, new Size(sw, sh));
                BitmapData bd = bmp.LockBits(new Rectangle(0, 0, sw, sh), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
                try {
                    int stride = bd.Stride;
                    byte[] buf = new byte[stride * sh];
                    Marshal.Copy(bd.Scan0, buf, 0, buf.Length);

                    // 1. Sample guaranteed-black side margins (2%..10% and 90%..98%) for menu detection
                    long marginLuma = 0;
                    int marginSamples = 0;
                    int leftEnd = Math.Max(8, (int)(sw * 0.10f));
                    int rightStart = Math.Min(sw - 8, (int)(sw * 0.90f));
                    int[] sampleXs = { 8, leftEnd / 2, rightStart, sw - 8 };
                    for (int y = 6; y < sh - 6; y += 14) {
                        int rowOff = y * stride;
                        for (int xi = 0; xi < sampleXs.Length; xi++) {
                            int x = sampleXs[xi];
                            if (x < 0 || x >= sw) continue;
                            int p = rowOff + x * 3;
                            marginLuma += (buf[p + 2] * 3 + buf[p + 1] * 6 + buf[p]) / 10;
                            marginSamples++;
                        }
                    }
                    double avgMargin = marginSamples > 0 ? (double)marginLuma / marginSamples : 0;
                    gameShowsDialogue = avgMargin < 42.0;
                    if (!gameShowsDialogue) {
                        probedTextBottomClientY = 0;
                        screenHasVisibleText = false;
                        return;
                    }

                    // 2. Horizontal row projection inside text region (12%..90% X, top 88% of dialogue band)
                    int tx0 = (int)(sw * 0.12f), tx1 = (int)(sw * 0.90f);
                    int scanH = Math.Min(sh - 6, (int)(ch * 0.34f));
                    int[] rowCounts = new int[scanH];
                    int totalBright = 0;
                    int lowestTextRow = 0;
                    for (int y = 0; y < scanH; y++) {
                        int rowOff = y * stride;
                        int cnt = 0;
                        for (int x = tx0; x < tx1; x++) {
                            int p = rowOff + x * 3;
                            if (buf[p + 2] > 135 && buf[p + 1] > 135 && buf[p] > 135) cnt++;
                        }
                        rowCounts[y] = cnt;
                        totalBright += cnt;
                        if (cnt >= 2) lowestTextRow = y;
                    }

                    probedTextBottomClientY = lowestTextRow > 0 ? topOffset + lowestTextRow + 4 : 0;
                    // Stale-page guard: if dialogue pixels vanished (blank/fade between pages), immediately clear old hitboxes!
                    if (totalBright < 25) {
                        screenHasVisibleText = false;
                        lastPixelSig = "";
                        if (words.Count > 0 || popover.Visible) {
                            words.Clear();
                            ClearSelection();
                            if (Visible) Hide();
                        }
                        return;
                    }
                    screenHasVisibleText = true;

                    // 3. Extract exact rendered line bands [y0, y1]
                    int rowMergeGap = Math.Max(2, (int)Math.Round(3.5f * scaleY));
                    int minLineH = Math.Max(6, (int)Math.Round(7.0f * scaleY));
                    var lineBands = new List<int[]>();
                    int curStart = -1, lastInk = -1;
                    for (int y = 0; y < scanH; y++) {
                        if (rowCounts[y] >= 2) {
                            if (curStart < 0) curStart = y;
                            lastInk = y;
                        } else if (curStart >= 0 && y - lastInk > rowMergeGap) {
                            if (lastInk - curStart + 1 >= minLineH) lineBands.Add(new[] { curStart, lastInk });
                            curStart = -1;
                        }
                    }
                    if (curStart >= 0 && lastInk - curStart + 1 >= minLineH) lineBands.Add(new[] { curStart, lastInk });

                    // 4. Extract exact word blobs per line via vertical column projection
                    int charMergeGap = Math.Max(2, (int)Math.Round(3.2f * scaleY));
                    var blobs = new List<Rectangle>(); // in game client coordinates!
                    var blobLines = new List<int>();
                    var sigSb = new StringBuilder();
                    sigSb.Append(lineBands.Count).Append(':');
                    for (int li = 0; li < lineBands.Count; li++) {
                        int y0 = lineBands[li][0], y1 = lineBands[li][1];
                        int bStart = -1, bLast = -1;
                        int lineBlobsStart = blobs.Count;
                        for (int x = tx0; x < tx1; x++) {
                            bool hasInk = false;
                            for (int y = y0; y <= y1; y++) {
                                int p = y * stride + x * 3;
                                if (buf[p + 2] > 135 && buf[p + 1] > 135 && buf[p] > 135) { hasInk = true; break; }
                            }
                            if (hasInk) {
                                if (bStart < 0) bStart = x;
                                bLast = x;
                            } else if (bStart >= 0 && x - bLast > charMergeGap) {
                                if (bLast - bStart + 1 >= 2) {
                                    blobs.Add(new Rectangle(bStart, topOffset + y0, bLast - bStart + 1, y1 - y0 + 1));
                                    blobLines.Add(li);
                                }
                                bStart = -1;
                            }
                        }
                        if (bStart >= 0 && bLast - bStart + 1 >= 2) {
                            blobs.Add(new Rectangle(bStart, topOffset + y0, bLast - bStart + 1, y1 - y0 + 1));
                            blobLines.Add(li);
                        }
                        // Artwork-seam guard: drop a single solid bar spanning > 80% of screen width at top
                        if (li == 0 && blobs.Count - lineBlobsStart == 1 && blobs[lineBlobsStart].Width > (int)(sw * 0.80f)) {
                            blobs.RemoveAt(lineBlobsStart);
                            blobLines.RemoveAt(lineBlobsStart);
                        }
                        sigSb.Append(y0).Append('-').Append(y1).Append(',');
                    }
                    sigSb.Append('|').Append(blobs.Count);
                    if (blobs.Count > 0) sigSb.Append('|').Append(blobs[blobs.Count - 1].Right);
                    string sig = sigSb.ToString();

                    if (sig != lastPixelSig || !pixelAligned) {
                        // Stage-1 fix: once full line is pixel-aligned, ignore blinking click-wait triangle ▼ churn!
                        if (pixelAligned && alignedFullLine) {
                            lastPixelSig = sig;
                        } else {
                            lastPixelSig = sig;
                            AlignWordsToPixelBlobs(ActivePageText(), blobs, blobLines, scaleY);
                        }
                    }
                } finally {
                    bmp.UnlockBits(bd);
                }
            }
        } catch (Exception) {
            gameShowsDialogue = true;
            screenHasVisibleText = true;
        }
    }

    // Width-aware DP alignment of Hook word tokens to Narcissu's live pixel blobs.
    // Handles 1-to-1, 2-words-in-1-merged-blob (e.g. "was just,"), 1-word-in-2-split-blobs (e.g. "wasn't" / "imagined."),
    // and stray punctuation/triangle blobs (leading quote / trailing ▼) with ZERO downstream word shift!
    void AlignWordsToPixelBlobs(string text, List<Rectangle> clientBlobs, List<int> blobLines, float scaleY) {
        if (string.IsNullOrWhiteSpace(text) || clientBlobs == null || clientBlobs.Count == 0) return;
        // Stage-1 fix: skip DP on numeric/symbol-only lines (e.g. `237. 237.') or repeated rejections
        if (!Regex.IsMatch(text, @"[A-Za-z]") || dpRejectCount >= 2) {
            pixelAligned = true;
            alignedFullLine = true;
            return;
        }

        var wsMatches = Regex.Matches(text, @"\S+");
        int N = wsMatches.Count;
        if (N == 0) return;

        var usable = new List<Rectangle>(clientBlobs);
        var usableLines = new List<int>(blobLines);
        int M = usable.Count;

        if (hitDiag != null) {
            string probeDedup = "probe|" + currentDialogueId + "#" + currentRevision + "|" + coordMapper.CoordinateVersion + "|" + N + "|" + M;
            hitDiag.WriteDeduplicated("token-layout.jsonl", probeDedup, new {
                time = DateTime.UtcNow.ToString("o"),
                stage = "pixel_blob_probe",
                dialogue_id = currentDialogueId,
                dialogue_revision = currentRevision,
                ws_groups = N,
                raw_blobs = clientBlobs.Count,
                usable_blobs = M,
                coordinate_version = coordMapper.CoordinateVersion
            });
        }

        if (M > N + 6 || M < Math.Max(1, N / 3)) {
            return;
        }

        // Compute proportional expected width units for each whitespace group
        double[] units = new double[N];
        double totalUnits = 0.0;
        for (int i = 0; i < N; i++) {
            double u = 0.0;
            foreach (char ch in wsMatches[i].Value) {
                if ("ilIjtfr.,;:'`!|".IndexOf(ch) >= 0) u += 0.48;
                else if ("mwMW".IndexOf(ch) >= 0) u += 1.45;
                else if (char.IsUpper(ch)) u += 1.18;
                else u += 1.0;
            }
            units[i] = Math.Max(0.5, u);
            totalUnits += units[i];
        }
        double totalBlobPx = 0.0;
        for (int j = 0; j < M; j++) totalBlobPx += usable[j].Width;
        double pxPerUnit = totalUnits > 0 ? (totalBlobPx / totalUnits) : (9.5 * scaleY);
        double spacePx = Math.Max(4.0, 5.2 * scaleY);
        double maxSplitGap = Math.Max(8.0, 9.5 * scaleY);
        double maxNoiseW = Math.Max(16.0, 14.0 * scaleY);

        // DP table: dp[i, j] = min cost to align words[0..i-1] with blobs[0..j-1]
        // op[i, j]: 1 = (1w->1b), 2 = (2w->1b split), 3 = (1w->2b merge), 4 = (skip noise blob)
        const double INF = 1e9;
        double[,] dp = new double[N + 1, M + 1];
        byte[,] op = new byte[N + 1, M + 1];
        for (int i = 0; i <= N; i++)
            for (int j = 0; j <= M; j++)
                dp[i, j] = INF;
        dp[0, 0] = 0.0;

        for (int i = 0; i <= N; i++) {
            for (int j = 0; j <= M; j++) {
                double cur = dp[i, j];
                if (cur >= INF * 0.5) continue;

                // Op 4: Skip 1 stray narrow noise blob (e.g. leading quote ` or trailing click-wait ▼)
                if (j < M && usable[j].Width <= maxNoiseW) {
                    double skipPenalty = (j == 0 || j == M - 1) ? 0.22 : 0.65;
                    if (cur + skipPenalty < dp[i, j + 1]) {
                        dp[i, j + 1] = cur + skipPenalty;
                        op[i, j + 1] = 4;
                    }
                }

                // Op 1: 1 word <-> 1 blob
                if (i < N && j < M) {
                    double expW = Math.Max(4.0, units[i] * pxPerUnit);
                    double actW = usable[j].Width;
                    double err = Math.Abs(actW - expW) / Math.Max(10.0, expW);
                    if (err > 0.85) err += 1.2; // strongly discourage shifted mismatches
                    if (cur + err < dp[i + 1, j + 1]) {
                        dp[i + 1, j + 1] = cur + err;
                        op[i + 1, j + 1] = 1;
                    }
                }

                // Op 2: 2 words <-> 1 merged blob (e.g. "was" + "just," merged into 100px blob)
                if (i + 1 < N && j < M) {
                    double expPair = Math.Max(8.0, (units[i] + units[i + 1]) * pxPerUnit + spacePx);
                    double actW = usable[j].Width;
                    if (actW >= Math.Max(10.0, units[i] * pxPerUnit * 1.25)) {
                        double err = Math.Abs(actW - expPair) / Math.Max(14.0, expPair) + 0.14;
                        if (cur + err < dp[i + 2, j + 1]) {
                            dp[i + 2, j + 1] = cur + err;
                            op[i + 2, j + 1] = 2;
                        }
                    }
                }

                // Op 3: 1 word <-> 2 split blobs on same line (e.g. "wasn" + "'t", "imagined" + ".")
                if (i < N && j + 1 < M && usableLines[j] == usableLines[j + 1]) {
                    int gapBetween = usable[j + 1].Left - usable[j].Right;
                    if (gapBetween >= 0 && gapBetween <= maxSplitGap) {
                        double expW = Math.Max(4.0, units[i] * pxPerUnit);
                        double actW = usable[j + 1].Right - usable[j].Left;
                        double err = Math.Abs(actW - expW) / Math.Max(10.0, expW) + 0.10;
                        if (cur + err < dp[i + 1, j + 2]) {
                            dp[i + 1, j + 2] = cur + err;
                            op[i + 1, j + 2] = 3;
                        }
                    }
                }
            }
        }

        // Choose best end state (prefer full N words aligned to M blobs; allow prefix alignment if typewriter is mid-sentence)
        int endI = N, endJ = M;
        if (dp[N, M] >= INF * 0.5) {
            double bestCost = INF;
            for (int i = Math.Max(1, N / 2); i <= N; i++) {
                if (dp[i, M] < bestCost) { bestCost = dp[i, M]; endI = i; endJ = M; }
            }
        }
        double avgCost = endI > 0 ? (dp[endI, endJ] / endI) : INF;
        if (dp[endI, endJ] >= INF * 0.5 || avgCost > 0.65) {
            dpRejectCount++;
            if (hitDiag != null) {
                string rejKey = "rej|" + currentDialogueId + "#" + currentRevision + "|" + N + "|" + M;
                hitDiag.WriteDeduplicated("mismatch-errors.jsonl", rejKey, new {
                    time = DateTime.UtcNow.ToString("o"),
                    stage = "pixel_blob_dp_rejected",
                    dialogue_id = currentDialogueId,
                    dialogue_revision = currentRevision,
                    ws_groups = N,
                    usable_blobs = M,
                    avg_cost = Math.Round(avgCost, 3)
                });
            }
            return;
        }

        // Backtrack DP to assign exact physical pixel Rectangle & line index for each aligned word 0..endI-1
        Rectangle[] alignedRects = new Rectangle[endI];
        int[] alignedLines = new int[endI];
        int ci = endI, cj = endJ;
        while (ci > 0 || cj > 0) {
            byte code = op[ci, cj];
            if (code == 1) {
                alignedRects[ci - 1] = usable[cj - 1];
                alignedLines[ci - 1] = usableLines[cj - 1];
                ci -= 1; cj -= 1;
            } else if (code == 2) {
                Rectangle merged = usable[cj - 1];
                int ln = usableLines[cj - 1];
                int gPx = Math.Max(2, (int)Math.Round(3.2 * scaleY));
                double r1 = units[ci - 2] / Math.Max(0.1, units[ci - 2] + units[ci - 1]);
                int w1 = Math.Max(4, (int)Math.Round((merged.Width - gPx) * r1));
                int w2 = Math.Max(4, merged.Width - w1 - gPx);
                alignedRects[ci - 2] = new Rectangle(merged.X, merged.Y, w1, merged.Height);
                alignedLines[ci - 2] = ln;
                alignedRects[ci - 1] = new Rectangle(merged.X + w1 + gPx, merged.Y, w2, merged.Height);
                alignedLines[ci - 1] = ln;
                ci -= 2; cj -= 1;
            } else if (code == 3) {
                Rectangle b1 = usable[cj - 2], b2 = usable[cj - 1];
                alignedRects[ci - 1] = Rectangle.Union(b1, b2);
                alignedLines[ci - 1] = usableLines[cj - 2];
                ci -= 1; cj -= 2;
            } else if (code == 4) {
                cj -= 1;
            } else {
                break;
            }
        }

        int alignedCount = endI;
        var rawTokensList = new List<DialogueToken>();
        int minX = int.MaxValue, minY = int.MaxValue, maxX = 0, maxY = 0;

        for (int gIdx = 0; gIdx < alignedCount; gIdx++) {
            Match wm = wsMatches[gIdx];
            Rectangle blob = alignedRects[gIdx];
            if (blob.IsEmpty) continue;
            int lnIdx = alignedLines[gIdx];
            if (blob.Left < minX) minX = blob.Left;
            if (blob.Top < minY) minY = blob.Top;
            if (blob.Right > maxX) maxX = blob.Right;
            if (blob.Bottom > maxY) maxY = blob.Bottom;

            var wordMatches = Regex.Matches(wm.Value, @"[A-Za-z]+(?:['’-][A-Za-z]+)*");
            if (wordMatches.Count == 0) continue;
            int gLen = Math.Max(1, wm.Value.Length);
            foreach (Match m in wordMatches) {
                int rx = blob.Left + (int)Math.Round(blob.Width * (m.Index / (double)gLen));
                int rw = Math.Max(6, (int)Math.Round(blob.Width * (m.Length / (double)gLen)));
                if (rx + rw > blob.Right) rw = Math.Max(4, blob.Right - rx);
                var hitRect = new Rectangle(rx, blob.Top - 2, rw, blob.Height + 4);
                int tIdx = rawTokensList.Count;
                rawTokensList.Add(new DialogueToken {
                    DialogueId = currentDialogueId,
                    DialogueRevision = currentRevision,
                    TokenId = currentDialogueId + "#" + currentRevision + ":" + tIdx,
                    TokenIndex = tIdx,
                    OriginalText = m.Value,
                    NormalizedText = m.Value.ToLowerInvariant().Replace("\u2019", "'"),
                    StartOffset = wm.Index + m.Index,
                    EndOffset = wm.Index + m.Index + m.Length,
                    LineIndex = lnIdx,
                    BoundingRect = hitRect,
                    CoordinateVersion = coordMapper.CoordinateVersion,
                    Confidence = 1.0
                });
            }
        }

        if (rawTokensList.Count == 0 || minX >= maxX || minY >= maxY) return;

        textLinesClientRect = new Rectangle(Math.Max(0, minX - 4), Math.Max(0, minY - 4), (maxX - minX) + 8, (maxY - minY) + 8);
        coordMapper.UpdateWindow(game != null ? game.MainWindowHandle : IntPtr.Zero, lastGameOrigin, lastGameSize, textLinesClientRect);
        words.Clear();
        foreach (var tok in rawTokensList) {
            Rectangle local = new Rectangle(tok.BoundingRect.X - textLinesClientRect.X, tok.BoundingRect.Y - textLinesClientRect.Y, tok.BoundingRect.Width, tok.BoundingRect.Height);
            tok.BoundingRect = local;
            tok.ScreenRect = coordMapper.OverlayLocalToScreen(local);
            tok.CoordinateVersion = coordMapper.CoordinateVersion;
            words.Add(tok);
        }
        pixelAligned = true;
        alignedFullLine = (alignedCount == N);
        UpdateDialogueSafeArea();
        RepaintOverlay(true);
        WriteOverlayDiag("pixel_aligned", Cursor.Position, "");
        if (hitDiag != null) {
            string commitDedup = "commit|" + currentDialogueId + "#" + currentRevision + "|" + coordMapper.CoordinateVersion + "|" + words.Count;
            hitDiag.WriteDeduplicated("token-layout.jsonl", commitDedup, new {
                time = DateTime.UtcNow.ToString("o"),
                stage = "pixel_aligned_commit",
                dialogue_id = currentDialogueId,
                dialogue_revision = currentRevision,
                coordinate_version = coordMapper.CoordinateVersion,
                token_count = words.Count,
                tokens = words.Select(t => new { id = t.TokenId, text = t.OriginalText, ln = t.LineIndex, sx = t.ScreenRect.X, sy = t.ScreenRect.Y, sw = t.ScreenRect.Width, sh = t.ScreenRect.Height, conf = t.Confidence }).ToArray()
            });
        }
    }

    void Tick() {
        if (owner.HasExited) { Close(); return; }
        if (game != null && game.HasExited) { ResetGame(); if (Visible) Hide(); return; }
        if (game == null && pulse++ % 4 == 0) Locate();
        if (game != null) game.Refresh();
        IntPtr hwnd = game == null ? IntPtr.Zero : game.MainWindowHandle;
        IntPtr fgHwnd = GetForegroundWindow();
        if (Visible && hwnd != IntPtr.Zero && fgHwnd == Handle) SetForegroundWindow(hwnd);
        bool fg = hwnd != IntPtr.Zero && (
            fgHwnd == hwnd
            || (IsHandleCreated && fgHwnd == Handle)
            || (popover.IsHandleCreated && fgHwnd == popover.Handle)
            || (analysisPanel.IsHandleCreated && fgHwnd == analysisPanel.Handle)
            || (transBar.IsHandleCreated && fgHwnd == transBar.Handle)
        ) && !IsIconic(hwnd);
        Hotkeys(fg);
        if (!fg) {
            CancelDrag();
            hoverTimer.Stop();
            closeTimer.Stop();
            if (popover.Visible) popover.Dismiss();
            if (analysisPanel.Visible && !analysisPanel.Pinned) analysisPanel.Dismiss();
            if (transBar.Visible) transBar.Hide();
            if (Visible) Hide();
            return;
        }

        if (prefsTick++ % 20 == 0) SyncPrefsAsync();

        string text = S(line, "text");
        string pageText = ActivePageText();
        Rect cr;
        if (GetClientRect(hwnd, out cr)) {
            int cw = Math.Max(320, cr.r - cr.l), ch = Math.Max(240, cr.b - cr.t);
            Pt origin = new Pt { x = 0, y = 0 };
            ClientToScreen(hwnd, ref origin);
            lastGameOrigin = new Point(origin.x, origin.y);
            lastGameSize = new Size(cw, ch);
            if (coordMapper.UpdateWindow(hwnd, lastGameOrigin, lastGameSize, textLinesClientRect)) {
                lastPixelSig = "";
                pixelAligned = false;
                if (hitDiag != null) {
                    hitDiag.Write("coordinate-mapping.jsonl", new {
                        time = DateTime.UtcNow.ToString("o"),
                        coordinate_version = coordMapper.CoordinateVersion,
                        game_hwnd = hwnd.ToInt64(),
                        game_origin = new { x = lastGameOrigin.X, y = lastGameOrigin.Y },
                        game_size = new { w = cw, h = ch },
                        overlay_origin = new { x = coordMapper.OverlayOriginScreen.X, y = coordMapper.OverlayOriginScreen.Y },
                        dpi = coordMapper.Dpi
                    });
                }
            }

            if (text != "" && (!pixelAligned || probeTick++ % 2 == 0)) ProbeNarcissuScreen(lastGameOrigin, cw, ch);

            if (!learningMode || text == "" || !gameShowsDialogue || !screenHasVisibleText) {
                if (Visible) Hide();
                if (popover.Visible && (!gameShowsDialogue || !screenHasVisibleText || text == "")) popover.Dismiss();
                if (transBar.Visible) transBar.Hide();
            } else {
                if (!pixelAligned) RebuildLayout(pageText, cw, ch);
                RepaintOverlay(false);

                // Strictly guarantee TranslationBar NEVER overlaps game dialogue text or word hitboxes!
                int textBottomClient = Math.Max(textLinesClientRect.Bottom, probedTextBottomClientY);
                int textTopClient = textLinesClientRect.IsEmpty ? (int)(ch * boxY) : textLinesClientRect.Top;
                int tx = origin.x + (int)(cw * boxX);
                int tw = Math.Max(220, (int)(cw * boxW));
                int safeGap = Math.Max(12, transYOffset);
                int ty = translationPosition == "bottom_fixed"
                    ? Math.Max(origin.y + textBottomClient + 10, origin.y + ch - 68)
                    : origin.y + textBottomClient + safeGap;
                int availH = origin.y + ch - ty - 8;
                if (availH >= 26) {
                    int th = Math.Min(78, availH);
                    transBar.Sync(new Rectangle(tx, ty, tw, th), transAlpha);
                } else {
                    // For bottom-docked VN textboxes (Higurashi / Raging Loop / Danganronpa), float cleanly ABOVE dialogue safe area
                    int aboveH = Math.Min(68, Math.Max(0, textTopClient - 18));
                    if (aboveH >= 28) {
                        int aboveY = origin.y + textTopClient - aboveH - 10;
                        transBar.Sync(new Rectangle(tx, aboveY, tw, aboveH), transAlpha);
                    } else if (transBar.Visible) {
                        transBar.Hide(); // Auto-hide if space insufficient; NEVER cover dialogue!
                    }
                }
            }
        }

        if (++pollTick % 2 != 0 || busyPoll) return;
        PollBackendAsync(game.MainWindowTitle);
    }

    void PollBackendAsync(string title) {
        busyPoll = true;
        string curAuto = autoJob, curAi = aiJob, prevId = S(line, "id"), prevText = S(line, "text");
        string prevPageText = ActivePageText();
        string prevDlgId = currentDialogueId;
        int prevRev = currentRevision;
        bool isDrag = isDraggingPhrase;
        int genSnapshot = lineGen;
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                Dictionary<string, object> autoRes = curAuto != "" ? PostJson("reading/result", new { job = curAuto }) : null;
                Dictionary<string, object> aiRes = curAi != "" ? PostJson("reading/result", new { job = curAi }) : null;
                Dictionary<string, object> fresh = null;
                long received = 0;
                if (!isDrag) {
                    received = Stopwatch.GetTimestamp();
                    fresh = PostJson("reading/current", new { game = key, session, title });
                }
                if (IsDisposed || !IsHandleCreated) return;
                BeginInvoke((Action)(() => ApplyPoll(autoRes, aiRes, fresh, received, prevId, prevText, prevPageText, prevDlgId, prevRev, genSnapshot)));
            } catch (WebException) {
            } catch (ObjectDisposedException) {
            } catch (InvalidOperationException) {
            } finally { busyPoll = false; }
        });
    }

    int observedGeneration = -1;

    void ApplyPoll(Dictionary<string, object> autoRes, Dictionary<string, object> aiRes,
        Dictionary<string, object> fresh, long received, string prevId, string prevText,
        string prevPageText, string prevDlgId, int prevRev, int genSnapshot) {
        if (autoRes != null && genSnapshot == lineGen) {
            if (autoRes.ContainsKey("text")) {
                transBar.Translation = S(autoRes, "text");
                autoJob = "";
                // Stage 3: trigger low-priority background Qwen3 pre-analysis once per settled dialogue
                string pKey = currentDialogueId + "#" + currentRevision;
                string fullTxt = ActivePageText();
                if (!string.IsNullOrWhiteSpace(fullTxt) && pKey != preanalyzedKey) {
                    preanalyzedKey = pKey;
                    string gName = S(line, "game"), dId = currentDialogueId, trText = transBar.Translation;
                    int dRev = currentRevision, sSeq = seq;
                    ThreadPool.QueueUserWorkItem(_ => {
                        try {
                            PostJson("v08/analysis/preanalyze", new {
                                sentence = fullTxt,
                                dialogue_id = dId,
                                dialogue_revision = dRev,
                                game = gName,
                                game_id = key,
                                seq = sSeq,
                                current_translation = trText
                            });
                        } catch (WebException) { }
                    });
                }
            } else if (autoRes.ContainsKey("error")) autoJob = "";
        }
        if (aiRes != null && genSnapshot == lineGen) {
            if (aiRes.ContainsKey("text")) { popover.BodyText = S(aiRes, "text"); aiJob = ""; popover.Invalidate(); }
            else if (aiRes.ContainsKey("error")) { popover.BodyText = S(aiRes, "error"); aiJob = ""; popover.Invalidate(); }
        }
        if (fresh != null) {
            source = S(fresh, "source");
            if (S(fresh, "hook") == "waiting" || S(fresh, "hook") == "disconnected") {
                if (line.Count != 0) {
                    lineGen++;
                    CancelJob(autoJob); autoJob = "";
                    line.Clear();
                    currentDialogueId = "";
                    currentRevision++;
                    words.Clear();
                    ClearSelection();
                    transBar.Translation = "";
                    if (transBar.Visible) transBar.Hide();
                    if (Visible) Hide();
                    WriteOverlayDiag("dialogue_cleared", Cursor.Position, "");
                }
            } else {
                string newText = S(fresh, "text");
                string newPage = S(fresh, "page_text");
                if (newPage == "") newPage = newText;
                string newId = S(fresh, "id");
                string newDlgId = S(fresh, "dialogue_id");
                if (newDlgId == "") newDlgId = newId;
                int newRev = fresh.ContainsKey("revision") && fresh["revision"] != null ? Convert.ToInt32(fresh["revision"]) : 0;

                bool changed = !String.IsNullOrWhiteSpace(newText) && (
                    newText != prevText
                    || newPage != prevPageText
                    || newId != prevId
                    || (newDlgId != "" && newDlgId != prevDlgId)
                    || (newRev > 0 && newRev != prevRev)
                );
                if (changed) {
                    bool sameInstanceExpansion = newDlgId != "" && newDlgId == prevDlgId && newPage.Length >= prevPageText.Length;
                    lineGen++;
                    CancelJob(autoJob); autoJob = "";
                    CancelJob(aiJob); aiJob = "";
                    pendingPaint = received;
                    line = fresh;
                    currentDialogueId = newDlgId;
                    currentRevision = newRev > 0 ? newRev : (currentRevision + 1);
                    hoverState.OnDialogueChanged(currentDialogueId, currentRevision);
                    // Always clear stale hover/selection/locked popover so next dialogue or updated layout hovers immediately
                    ClearSelection();
                    transBar.Translation = "";
                    if (!sameInstanceExpansion) {
                        transBar.ResetForNewLine();
                        probedTextBottomClientY = 0;
                    }
                    lastLayoutKey = lastPaintKey = "";
                    lastPixelSig = "";
                    pixelAligned = false;
                    alignedFullLine = false;
                    dpRejectCount = 0;
                    screenHasVisibleText = true;
                    gameShowsDialogue = true;
                    if (analysisPanel.Visible) {
                        analysisPanel.NotifyNewDialogue(currentDialogueId, currentRevision, ActivePageText());
                    }
                    if (!lastGameSize.IsEmpty) {
                        RebuildLayout(ActivePageText(), lastGameSize.Width, lastGameSize.Height);
                        ProbeNarcissuScreen(lastGameOrigin, lastGameSize.Width, lastGameSize.Height);
                        RepaintOverlay(true);
                    }
                    WriteOverlayDiag(sameInstanceExpansion ? "dialogue_updated" : "dialogue_advanced", Cursor.Position, "");
                }
                bool ready = !fresh.ContainsKey("is_complete") || B(fresh, "is_complete", false) ||
                    S(fresh, "lifecycle_state") == "Stable";
                if (ready && !String.IsNullOrWhiteSpace(newText) && observedGeneration != lineGen) {
                    observedGeneration = lineGen;
                    ObserveAndTranslateAsync(fresh, lineGen);
                }
            }
        }
    }

    void CancelJob(string jid) {
        if (jid != "") ThreadPool.QueueUserWorkItem(_ => { try { PostJson("reading/cancel", new { job = jid }); } catch (WebException) { } });
    }

    void ObserveAndTranslateAsync(Dictionary<string, object> fresh, int gen) {
        string text = S(fresh, "text"), gname = S(fresh, "game"), eid = S(fresh, "id"), hev = S(fresh, "hook_event");
        string dialogueId = currentDialogueId;
        int revision = currentRevision;
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var seen = PostJson("qa/observe", new { game = gname, session, sentence = text, id = eid });
                int newSeq = Convert.ToInt32(seen["seq"]);
                var newStates = (Dictionary<string, object>)seen["states"];
                string jid = translationMode != "pure"
                    ? S(PostJson("reading/lesson", new { sentence = text, game = gname, game_id = key, seq = newSeq, provider = "offline", word = "", teacher = false, id = eid, hook_event = hev, dialogue_id = dialogueId, dialogue_revision = revision }), "job")
                    : "";
                if (IsDisposed || !IsHandleCreated) return;
                BeginInvoke((Action)(() => {
                    if (gen != lineGen) { CancelJob(jid); return; }
                    seq = newSeq; states = newStates; autoJob = jid;
                    RepaintOverlay(true);
                }));
            } catch (WebException) { } catch (ObjectDisposedException) { } catch (InvalidOperationException) { }
        });
    }

    // Normalize PONScripter ASCII quote markup (` / '') to rendered glyph equivalents for accurate GDI+ width measurement
    static string NormalizeTokenForMeasure(string tok) {
        if (tok == "`") return "\u201C";
        if (tok == "``") return "\u201C";
        if (tok == "''") return "\u201D";
        return tok;
    }

    // --- Exact Per-Word Layout using Narcissu's Real face0.ttf & Revision-Gated Hitboxes ---
    void RebuildLayout(string text, int cw, int ch) {
        if (isNarcissu && !screenHasVisibleText) return;
        string lk = currentDialogueId + "#" + currentRevision + "|" + text + "|" + cw + "x" + ch + "|" + lastGameOrigin.X + "," + lastGameOrigin.Y + "|" + boxX + "," + boxY + "," + boxW;
        if (lk == lastLayoutKey && (words.Count > 0 || pixelAligned)) return;
        lastLayoutKey = lk;
        rebuildCount++;
        layoutVersion++;
        geometryVersion++;
        words.Clear();
        renderTokens.Clear();
        textLinesClientRect = Rectangle.Empty;
        dialogueSafeAreaScreen = Rectangle.Empty;
        if (text == "") return;

        float scaleY = ch / 600f;
        int startX = (int)Math.Round(cw * boxX);
        int startY = (int)Math.Round(ch * boxY);
        int wrapW = Math.Max(220, (int)Math.Round(cw * boxW * 0.955f));
        // Calibrated to real narci2.exe screenshot (FreeType fs_main=19 + wrap boundary)
        float pxFont = Math.Max(11f, 18.0f * scaleY);
        int lineH = Math.Max(16, (int)Math.Round(24f * scaleY));

        var rawTokens = new List<KeyValuePair<string, Rectangle>>();
        var rawWords = new List<DialogueToken>();
        int maxRight = startX, curY = startY, lineNo = 0;

        using (var tmp = new Bitmap(Math.Max(16, cw), Math.Max(16, lineH + 8)))
        using (var g = Graphics.FromImage(tmp))
        using (var font = NarcissuFontLoader.CreateDialogueFont(gameDir, pxFont))
        using (var sf = (StringFormat)StringFormat.GenericTypographic.Clone()) {
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            sf.FormatFlags |= StringFormatFlags.MeasureTrailingSpaces | StringFormatFlags.NoWrap;

            // Step 1: Split into exact visual lines matching PONScripter word wrapping inside wrapW
            var lineBuckets = new List<List<Match>>();
            var curBucket = new List<Match>();
            string curLineStr = "";
            foreach (Match m in Regex.Matches(text, @"\r?\n|[^\S\r\n]+|[A-Za-z]+(?:['’-][A-Za-z]+)*|[^\sa-zA-Z]")) {
                if (m.Value.Contains("\n")) {
                    lineBuckets.Add(curBucket);
                    curBucket = new List<Match>();
                    curLineStr = "";
                    continue;
                }
                string probe = curLineStr + m.Value;
                float probeW = g.MeasureString(probe, font, 10000, sf).Width;
                if (probeW > wrapW && curBucket.Count > 0 && !String.IsNullOrWhiteSpace(m.Value)) {
                    lineBuckets.Add(curBucket);
                    curBucket = new List<Match>();
                    curLineStr = "";
                }
                if (curBucket.Count == 0 && String.IsNullOrWhiteSpace(m.Value)) continue; // trim wrapped leading space
                curBucket.Add(m);
                curLineStr += m.Value;
            }
            if (curBucket.Count > 0) lineBuckets.Add(curBucket);

            // Step 2: Measure each token on its exact line via cumulative prefix MeasureString
            // (100% compatible with PrivateFontCollection.AddMemoryFont face0.ttf, zero accumulated drift!)
            foreach (var bucket in lineBuckets) {
                if (bucket.Count == 0) { curY += lineH; lineNo++; continue; }
                var sb = new StringBuilder();
                var spans = new List<int[]>(); // [localStart, localLen, origIndex, isWord]
                foreach (var m in bucket) {
                    int ls = sb.Length;
                    string meas = NormalizeTokenForMeasure(m.Value);
                    sb.Append(meas);
                    spans.Add(new[] { ls, meas.Length, m.Index, Char.IsLetter(m.Value[0]) ? 1 : 0 });
                }
                string lineStr = sb.ToString();
                for (int k = 0; k < spans.Count; k++) {
                    int ls = spans[k][0], ll = spans[k][1];
                    float x0 = ls == 0 ? 0f : g.MeasureString(lineStr.Substring(0, ls), font, 10000, sf).Width;
                    float x1 = g.MeasureString(lineStr.Substring(0, ls + ll), font, 10000, sf).Width;
                    int rx = startX + (int)Math.Round(x0);
                    int rw = Math.Max(4, (int)Math.Round(x1 - x0));
                    var rect = new Rectangle(rx, curY, rw, lineH);
                    string val = bucket[k].Value;
                    rawTokens.Add(new KeyValuePair<string, Rectangle>(val, rect));
                    if (spans[k][3] == 1) {
                        var hitRect = rw >= 8 ? new Rectangle(rx + 1, curY + 1, rw - 2, lineH - 2) : rect;
                        int tIdx = rawWords.Count;
                        rawWords.Add(new DialogueToken {
                            DialogueId = currentDialogueId,
                            DialogueRevision = currentRevision,
                            TokenId = currentDialogueId + "#" + currentRevision + ":" + tIdx,
                            TokenIndex = tIdx,
                            OriginalText = val,
                            NormalizedText = val.ToLowerInvariant().Replace("\u2019", "'"),
                            StartOffset = spans[k][2],
                            EndOffset = spans[k][2] + val.Length,
                            LineIndex = lineNo,
                            BoundingRect = hitRect,
                            CoordinateVersion = coordMapper.CoordinateVersion,
                            Confidence = 0.85
                        });
                    }
                    if (rx + rw > maxRight) maxRight = rx + rw;
                }
                curY += lineH;
                lineNo++;
            }
        }

        int totalH = Math.Max(lineH + 4, curY - startY + 4);
        textLinesClientRect = new Rectangle(startX - 4, startY - 2, Math.Max(80, maxRight - startX + 10), totalH);
        coordMapper.UpdateWindow(game != null ? game.MainWindowHandle : IntPtr.Zero, lastGameOrigin, lastGameSize, textLinesClientRect);
        foreach (var rt in rawTokens)
            renderTokens.Add(new KeyValuePair<string, Rectangle>(rt.Key, new Rectangle(rt.Value.X - textLinesClientRect.X, rt.Value.Y - textLinesClientRect.Y, rt.Value.Width, rt.Value.Height)));
        foreach (var rw in rawWords) {
            Rectangle local = new Rectangle(rw.BoundingRect.X - textLinesClientRect.X, rw.BoundingRect.Y - textLinesClientRect.Y, rw.BoundingRect.Width, rw.BoundingRect.Height);
            rw.BoundingRect = local;
            rw.ScreenRect = coordMapper.OverlayLocalToScreen(local);
            rw.CoordinateVersion = coordMapper.CoordinateVersion;
            words.Add(rw);
        }
        UpdateDialogueSafeArea();
        WriteOverlayDiag("layout_rebuilt", Cursor.Position, "");
        if (hitDiag != null) {
            string fontDedup = "font|" + currentDialogueId + "#" + currentRevision + "|" + coordMapper.CoordinateVersion + "|" + words.Count;
            hitDiag.WriteDeduplicated("token-layout.jsonl", fontDedup, new {
                time = DateTime.UtcNow.ToString("o"),
                stage = "font_layout_fallback",
                dialogue_id = currentDialogueId,
                dialogue_revision = currentRevision,
                coordinate_version = coordMapper.CoordinateVersion,
                token_count = words.Count,
                tokens = words.Select(t => new { id = t.TokenId, text = t.OriginalText, ln = t.LineIndex, sx = t.ScreenRect.X, sy = t.ScreenRect.Y, sw = t.ScreenRect.Width, sh = t.ScreenRect.Height, conf = t.Confidence }).ToArray()
            });
        }
        if (timingPath != null) {
            try {
                var wdump = words.Select(x => new { w = x.OriginalText, x = x.BoundingRect.X, y = x.BoundingRect.Y, bw = x.BoundingRect.Width, bh = x.BoundingRect.Height, ln = x.LineIndex }).ToArray();
                File.WriteAllText(Path.Combine(Path.GetDirectoryName(timingPath), "layout-debug.json"), json.Serialize(new {
                    cw, ch, originX = lastGameOrigin.X, originY = lastGameOrigin.Y,
                    rect = new { x = textLinesClientRect.X, y = textLinesClientRect.Y, w = textLinesClientRect.Width, h = textLinesClientRect.Height },
                    fontLoaded = NarcissuFontLoader.LoadFromGameDir(gameDir) != null,
                    text, words = wdump
                }));
            } catch (IOException) { }
        }
    }

    void RepaintOverlay(bool force) {
        string text = ActivePageText();
        if (text == "" || textLinesClientRect.IsEmpty || !learningMode || !gameShowsDialogue) return;
        // For non-Tier-A games without pixel-calibrated glyph boxes, NEVER paint an opaque box over native game dialogue!
        if (!isNarcissu) {
            if (Visible) Hide();
            return;
        }
        Point screenPos = new Point(lastGameOrigin.X + textLinesClientRect.X, lastGameOrigin.Y + textLinesClientRect.Y);
        int w = textLinesClientRect.Width, h = textLinesClientRect.Height;
        bool inPlaceMode = immersiveEnabled && isNarcissu;
        string pk = text + "|" + screenPos + "|" + w + "x" + h + "|" + hoverIdx + "|" + selStart + "|" + selEnd + "|" + activeWordIdx + "|" + inPlaceMode + "|" + highlightColor + "|" + phraseHighlightColor + "|" + newWordHighlight + "|" + debugHitboxes + "|" + isDraggingPhrase;
        if (!force && Visible && pk == lastPaintKey) return;
        lastPaintKey = pk;

        int minSel = selStart >= 0 && selEnd >= 0 ? Math.Min(selStart, selEnd) : -1;
        int maxSel = selStart >= 0 && selEnd >= 0 ? Math.Max(selStart, selEnd) : -1;
        bool isPhraseSel = minSel >= 0 && maxSel > minSel;
        Color wordHi = ResolveColor(highlightColor, Color.FromArgb(220, 56, 70));
        Color phraseHi = ResolveColor(phraseHighlightColor, Color.FromArgb(228, 154, 38));
        float scaleY = lastGameSize.Height > 0 ? lastGameSize.Height / 600f : 1f;
        float pxFont = Math.Max(11f, 19f * scaleY);

        using (var bmp = new Bitmap(w, h, PixelFormat.Format32bppPArgb)) {
            using (var g = Graphics.FromImage(bmp)) {
                g.Clear(Color.Transparent);
                g.CompositingMode = CompositingMode.SourceCopy;
                using (var bg = new SolidBrush(inPlaceMode ? Color.FromArgb(4, 0, 0, 0) : Color.FromArgb(228, 16, 18, 24)))
                    g.FillRectangle(bg, 0, 0, w, h);
                g.CompositingMode = CompositingMode.SourceOver;
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;

                for (int i = 0; i < words.Count; i++) {
                    var wt = words[i];
                    Rectangle r = wt.BoundingRect;
                    bool inSel = minSel >= 0 && i >= minSel && i <= maxSel;
                    bool isActive = (hoverState.PopupToken != null && hoverState.PopupToken.TokenId == wt.TokenId) || (activeWordIdx >= 0 && i == activeWordIdx);
                    bool isHover = (hoverState.HighlightedToken != null && hoverState.HighlightedToken.TokenId == wt.TokenId) || (hoverIdx >= 0 && i == hoverIdx);

                    if (inSel) {
                        Color c = isPhraseSel ? phraseHi : wordHi;
                        using (var hb = new SolidBrush(Color.FromArgb(92, c.R, c.G, c.B))) g.FillRectangle(hb, r);
                        using (var up = new Pen(Color.FromArgb(238, c.R, c.G, c.B), 2.2f)) g.DrawLine(up, r.Left, r.Bottom - 1, r.Right, r.Bottom - 1);
                    } else if (isActive) {
                        using (var hb = new SolidBrush(Color.FromArgb(80, wordHi.R, wordHi.G, wordHi.B))) g.FillRectangle(hb, r);
                        using (var up = new Pen(Color.FromArgb(235, wordHi.R, wordHi.G, wordHi.B), 2.2f)) g.DrawLine(up, r.Left, r.Bottom - 1, r.Right, r.Bottom - 1);
                    } else if (isHover && !isDraggingPhrase) {
                        using (var hb = new SolidBrush(Color.FromArgb(46, wordHi.R, wordHi.G, wordHi.B))) g.FillRectangle(hb, r);
                        using (var up = new Pen(Color.FromArgb(235, wordHi.R, wordHi.G, wordHi.B), 2.2f)) g.DrawLine(up, r.Left, r.Bottom - 1, r.Right, r.Bottom - 1);
                    } else if (newWordHighlight && S(states, wt.NormalizedText) == "new") {
                        using (var np = new Pen(Color.FromArgb(160, 137, 231, 203), 1.4f)) g.DrawLine(np, r.Left, r.Bottom - 1, r.Right, r.Bottom - 1);
                    }

                    if (debugHitboxes) {
                        bool isPopupTok = hoverState.PopupToken != null && hoverState.PopupToken.TokenId == wt.TokenId;
                        Color dbgCol = isPopupTok ? Color.Gold : (isHover ? Color.Lime : (wt.DialogueRevision != currentRevision ? Color.OrangeRed : Color.FromArgb(200, 0, 220, 255)));
                        using (var dp = new Pen(dbgCol, isHover || isPopupTok ? 1.5f : 1f))
                            g.DrawRectangle(dp, r.X, r.Y, Math.Max(1, r.Width - 1), Math.Max(1, r.Height - 1));
                        using (var df = new Font("Consolas", 7f))
                        using (var db = new SolidBrush(Color.FromArgb(235, 255, 240, 100)))
                            g.DrawString(wt.TokenIndex + ":" + wt.OriginalText, df, db, r.X, r.Y - 1);
                    }
                }

                if (debugHitboxes) {
                    using (var areaPen = new Pen(Color.FromArgb(210, 96, 175, 255), 1.2f) { DashStyle = DashStyle.Dash })
                        g.DrawRectangle(areaPen, 1, 1, Math.Max(2, w - 3), Math.Max(2, h - 3));
                    using (var df = new Font("Consolas", 7.5f, FontStyle.Bold))
                    using (var db = new SolidBrush(popover.Visible && popover.OverlapsSafeArea ? Color.OrangeRed : Color.LimeGreen)) {
                        string hTok = hoverState.HighlightedToken != null ? hoverState.HighlightedToken.OriginalText : "-";
                        string pTok = hoverState.PopupToken != null ? hoverState.PopupToken.OriginalText : "-";
                        string status = "rev=" + currentRevision + " cv=" + coordMapper.CoordinateVersion + " dpi=" + coordMapper.Dpi
                            + " " + (pixelAligned ? "PIXEL" : "FONT") + " hi=" + hTok + " pop=" + pTok + " gen=" + hoverState.RequestGeneration;
                        g.DrawString(status, df, db, 3, Math.Max(0, h - 13));
                    }
                }

                if (!inPlaceMode) {
                    using (var font = NarcissuFontLoader.CreateDialogueFont(gameDir, pxFont)) {
                        foreach (var tok in renderTokens) {
                            Color ink = (Char.IsLetter(tok.Key[0]) && S(states, tok.Key.ToLowerInvariant()) == "known") ? Color.Silver : Color.WhiteSmoke;
                            using (var tb = new SolidBrush(ink)) g.DrawString(tok.Key, font, tb, tok.Value.X, tok.Value.Y, StringFormat.GenericTypographic);
                        }
                    }
                }
            }
            PresentLayered(bmp, screenPos, 255);
            if (timingPath != null) {
                try {
                    File.WriteAllText(Path.Combine(Path.GetDirectoryName(timingPath), "present-debug.json"), json.Serialize(new {
                        ulwOk = lastUlwOk, ulwErr = lastUlwErr, visible = Visible, x = screenPos.X, y = screenPos.Y, w, h, debugHitboxes, wordCount = words.Count
                    }));
                } catch (IOException) { }
            }
        }
        RecordPaint();
        AccessibleName = "EnglishQuest Reading";
        AccessibleDescription = source + " | " + S(line, "text");
    }

    // Strict exact hitbox: revision-gated and returns unified DialogueToken (NEVER adjacent word for spaces/punctuation)
    DialogueToken HitTokenExact(Point localPt) {
        for (int i = 0; i < words.Count; i++) {
            var tok = words[i];
            if (tok.DialogueRevision != currentRevision || tok.DialogueId != currentDialogueId) continue;
            if (tok.BoundingRect.Contains(localPt)) return tok;
        }
        return null;
    }

    int HitWordExact(Point p) {
        var tok = HitTokenExact(p);
        return tok != null ? tok.TokenIndex : -1;
    }

    // Drag-only row snap (only used AFTER user has dragged >= 6px in phrase mode)
    int HitWordForDrag(Point p) {
        int exact = HitWordExact(p);
        if (exact >= 0) return exact;
        int best = -1, bestDist = 28;
        for (int i = 0; i < words.Count; i++) {
            var tok = words[i];
            if (tok.DialogueRevision != currentRevision || tok.DialogueId != currentDialogueId) continue;
            var r = tok.BoundingRect;
            if (p.Y >= r.Top - 2 && p.Y <= r.Bottom + 2) {
                int d = p.X < r.Left ? r.Left - p.X : (p.X > r.Right ? p.X - r.Right : 0);
                if (d < bestDist) { bestDist = d; best = i; }
            }
        }
        return best;
    }

    // --- Pure Non-Intrusive Pointer Observer (GetCursorPos + GetAsyncKeyState, ZERO SetCapture / ClipCursor / Hooks!) ---
    void PollPointerObserver() {
        if (!Visible || !learningMode || !gameShowsDialogue || textLinesClientRect.IsEmpty) {
            prevLeftDown = false;
            return;
        }
        Pt cur;
        if (!GetCursorPos(out cur)) return;
        bool leftDown = (GetAsyncKeyState(0x01) & 0x8000) != 0;
        bool justPressed = leftDown && !prevLeftDown;
        bool justReleased = !leftDown && prevLeftDown;
        prevLeftDown = leftDown;

        // 1. Observe hover/click over click-through TranslationBar
        Rectangle tbRect = transBar.CurrentScreenBounds;
        bool inTrans = !tbRect.IsEmpty && tbRect.Contains(cur.x, cur.y);
        transBar.SetObservedHover(inTrans);
        if (inTrans && justPressed) transBar.ToggleLock();

        // 2. If cursor is inside the non-activating Popover card or Analysis Panel, do not disturb hover/drag state
        if (popover.Visible && popover.Bounds.Contains(cur.x, cur.y)) {
            closeTimer.Stop();
            return;
        }
        if (analysisPanel.Visible && analysisPanel.Bounds.Contains(cur.x, cur.y)) {
            return;
        }

        // 3. Map screen cursor -> ReadingLayer local coordinates via unified CoordinateMapper
        Point screenCursor = new Point(cur.x, cur.y);
        Point local = coordMapper.ScreenToOverlayLocal(screenCursor);
        bool inTextBox = local.X >= 0 && local.Y >= 0 && local.X < textLinesClientRect.Width && local.Y < textLinesClientRect.Height;

        if (justPressed) {
            int wIdx = inTextBox ? HitWordExact(local) : -1;
            if (wIdx >= 0 && (clickLookup || phraseDrag)) {
                hoverTimer.Stop();
                closeTimer.Stop();
                dragOrigin = local;
                selStart = selEnd = wIdx;
                mouseDown = true;
                isDraggingPhrase = false;
                RepaintOverlay(true);
            } else if (!inTrans && popover.Visible) {
                ClearSelection();
            }
            return;
        }

        if (leftDown && mouseDown && phraseDrag && selStart >= 0) {
            if (!isDraggingPhrase && (Math.Abs(local.X - dragOrigin.X) >= 6 || Math.Abs(local.Y - dragOrigin.Y) >= 6)) {
                isDraggingPhrase = true;
                hoverTimer.Stop();
                closeTimer.Stop();
            }
            if (isDraggingPhrase) {
                int hit = HitWordForDrag(local);
                if (hit >= 0 && hit != selEnd) { selEnd = hit; RepaintOverlay(true); }
            }
            return;
        }

        if (justReleased && mouseDown) {
            bool wasPhrase = isDraggingPhrase;
            mouseDown = false;
            isDraggingPhrase = false;
            if (selStart >= 0 && selEnd >= 0 && words.Count > Math.Max(selStart, selEnd)) {
                int lo = Math.Min(selStart, selEnd), hi = Math.Max(selStart, selEnd);
                if (wasPhrase && lo != hi && phraseDrag) {
                    OpenSelectionPopover(lo, hi, true);
                } else if (clickLookup && lo == hi) {
                    if (popover.Visible && popover.Locked && activeWordIdx == lo) ClearSelection();
                    else { selStart = selEnd = lo; OpenSelectionPopover(lo, lo, true); }
                }
            }
            return;
        }

        DialogueToken hitTok = inTextBox ? HitTokenExact(local) : null;
        int h = hitTok != null ? hitTok.TokenIndex : -1;
        if (h != hoverIdx) {
            hoverIdx = h;
            hoverTimer.Stop();
            hoverState.SetHovered(hitTok, screenCursor);
            if (hitDiag != null) {
                hitDiag.Write("hover-state.jsonl", new {
                    time = DateTime.UtcNow.ToString("o"),
                    dialogue_id = currentDialogueId,
                    dialogue_revision = currentRevision,
                    request_generation = hoverState.RequestGeneration,
                    mouse_screen = new { x = screenCursor.X, y = screenCursor.Y },
                    mouse_local = new { x = local.X, y = local.Y },
                    token_id = hitTok != null ? hitTok.TokenId : "",
                    token_text = hitTok != null ? hitTok.OriginalText : ""
                });
            }
            if (h >= 0) {
                closeTimer.Stop();
                if (hoverLookup && !isDraggingPhrase && (!popover.Locked || h != activeWordIdx)) {
                    hoverTimer.Interval = hoverDelayMs;
                    hoverTimer.Start();
                }
            } else if (popover.Visible && !popover.Locked && !popover.MouseInside) {
                closeTimer.Stop();
                closeTimer.Start();
            }
            RepaintOverlay(true);
        }
    }

    void OpenSelectionPopover(int lo, int hi, bool lockCard) {
        if (lo < 0 || hi >= words.Count || lo > hi) return;
        closeTimer.Stop();
        DialogueToken a = words[lo];
        DialogueToken b = words[hi];
        if (a.DialogueRevision != currentRevision || a.DialogueId != currentDialogueId) return;
        string full = ActivePageText();
        if (a.StartOffset < 0 || b.EndOffset > full.Length) return;
        string span = lo == hi ? a.OriginalText : full.Substring(a.StartOffset, b.EndOffset - a.StartOffset);
        Rectangle union = a.BoundingRect;
        for (int i = lo + 1; i <= hi; i++) union = Rectangle.Union(union, words[i].BoundingRect);
        activeAnchorScreen = coordMapper.OverlayLocalToScreen(union);
        activeWordIdx = lo == hi ? lo : -1;
        activeSurface = span;
        activeTerm = span;

        long reqGen = hoverState.BeginLookup(a);
        string boundDlgId = a.DialogueId;
        int boundRev = a.DialogueRevision;
        string boundTokenId = a.TokenId;

        if (hoverState.HasMismatch(lo != hi) && hitDiag != null) {
            hitDiag.Write("mismatch-errors.jsonl", new {
                time = DateTime.UtcNow.ToString("o"),
                stage = "open_selection",
                highlight_token = hoverState.HighlightedToken != null ? hoverState.HighlightedToken.TokenId : "",
                popup_token = hoverState.PopupToken != null ? hoverState.PopupToken.TokenId : ""
            });
        }

        UpdateDialogueSafeArea();
        popover.Locked = lockCard;
        popover.IsPhraseCard = lo != hi;
        popover.Expanded = lo != hi; // Single-word hover opens Level-1 compact card; phrase opens detail panel
        popover.HeaderTitle = span;
        popover.PhoneticLine = "";
        popover.PosText = "";
        popover.CompactMeaning = lo != hi ? "" : "查询中…";
        popover.TopCollocation = "";
        popover.QueryBadge = "";
        popover.SubtitleLine = lo != hi ? "短语整体释义与逐词拆解…" : "查询中…";
        popover.BodyText = "";
        popover.Toast = "";
        popover.ActiveTab = "sense";
        popover.Breakdown.Clear();
        popover.ColorSegments.Clear();
        popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
        WriteOverlayDiag("popover_opened", Cursor.Position, span);
        if (hitDiag != null) {
            hitDiag.Write("dictionary-request.jsonl", new {
                time = DateTime.UtcNow.ToString("o"),
                evt = "request_start",
                dialogue_id = boundDlgId,
                dialogue_revision = boundRev,
                token_id = boundTokenId,
                token_text = span,
                request_generation = reqGen
            });
        }

        int gen = lineGen;
        string gname = S(line, "game"), eid = S(line, "id"), hev = S(line, "hook_event");
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var d = PostJson("reading/lookup", new { word = span, sentence = full, offset = a.StartOffset, seq, id = eid, hook_event = hev, game = gname });
                if (IsDisposed || !IsHandleCreated) return;
                BeginInvoke((Action)(() => {
                    // Strict 4-tuple async out-of-order guard: dialogue_id + revision + token_id + request_generation
                    if (gen != lineGen || !hoverState.CanApplyLookup(boundDlgId, boundRev, boundTokenId, reqGen)) {
                        if (hitDiag != null) {
                            hitDiag.Write("dictionary-request.jsonl", new {
                                time = DateTime.UtcNow.ToString("o"),
                                evt = "stale_response_dropped",
                                dialogue_id = boundDlgId,
                                dialogue_revision = boundRev,
                                token_id = boundTokenId,
                                request_generation = reqGen,
                                latest_generation = hoverState.RequestGeneration
                            });
                        }
                        return;
                    }
                    activeTerm = S(d, "word");
                    activePhonetic = S(d, "phonetic");
                    activeMeaning = S(d, "meaning");
                    bool isPh = B(d, "is_phrase", lo != hi);
                    bool phVerified = B(d, "phrase_verified", false);
                    popover.IsPhraseCard = isPh;
                    if (isPh) popover.Expanded = true;
                    popover.HeaderTitle = isPh ? span : (activeTerm + (activeTerm != span ? " (" + span + ")" : ""));
                    popover.PhoneticLine = activePhonetic;
                    popover.PosText = S(d, "pos");
                    string cm = S(d, "compact_meaning");
                    popover.CompactMeaning = cm != "" ? cm : (activeMeaning != "" ? activeMeaning.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)[0] : "词典未收录");
                    popover.TopCollocation = S(d, "top_collocation");
                    string qs = S(d, "queries");
                    popover.QueryBadge = qs != "" && qs != "0" ? ("查询 " + qs + " 次") : "首次查询";
                    popover.Favorited = B(d, "favorited", false);
                    popover.Breakdown.Clear();
                    var bd = d.ContainsKey("breakdown") ? d["breakdown"] as System.Collections.ArrayList : null;
                    if (isPh && bd != null && bd.Count > 0) {
                        foreach (Dictionary<string, object> it in bd) {
                            popover.Breakdown.Add(new ImmersivePopover.BreakdownItem {
                                Word = S(it, "word"),
                                Phonetic = S(it, "phonetic"),
                                Role = S(it, "role"),
                                Meaning = S(it, "meaning")
                            });
                        }
                        var pat = d.ContainsKey("phrase_pattern") ? d["phrase_pattern"] as Dictionary<string, object> : null;
                        if (pat != null) {
                            popover.SubtitleLine = "固定句型：" + S(pat, "pattern");
                            popover.BodyText = "整体释义：" + S(pat, "overall_meaning") + "\n语法用法：" + S(pat, "usage");
                        } else if (phVerified && activeMeaning != "") {
                            popover.SubtitleLine = "词典短语 · 整体释义与逐词拆解";
                            popover.BodyText = "整体释义：" + activeMeaning;
                        } else {
                            popover.SubtitleLine = "暂无固定短语词条，以下为逐词拆解";
                            popover.BodyText = "";
                        }
                    } else {
                        popover.SubtitleLine = S(d, "pos") != "" ? ("词性：" + S(d, "pos")) : "";
                        popover.BodyText = S(d, "display");
                    }
                    UpdateDialogueSafeArea();
                    popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
                    WriteOverlayDiag("popover_loaded", Cursor.Position, span);
                    if (hitDiag != null) {
                        hitDiag.Write("popup-binding.jsonl", new {
                            time = DateTime.UtcNow.ToString("o"),
                            dialogue_id = boundDlgId,
                            dialogue_revision = boundRev,
                            token_id = boundTokenId,
                            token_text = span,
                            popup_title = popover.HeaderTitle,
                            request_generation = reqGen,
                            overlaps_dialogue = popover.OverlapsSafeArea,
                            placement = popover.ChosenPlacement
                        });
                    }
                }));
            } catch (WebException) {
                if (!IsDisposed && IsHandleCreated) BeginInvoke((Action)(() => {
                    if (gen == lineGen && hoverState.CanApplyLookup(boundDlgId, boundRev, boundTokenId, reqGen)) {
                        popover.CompactMeaning = "本地服务连接失败"; popover.BodyText = "本地服务连接失败"; popover.Invalidate();
                    }
                }));
            }
        });
    }

    void HandlePopoverAction(string act) {
        if (act == "act_close") { ClearSelection(); return; }
        if (act == "act_open_analysis") { OpenAnalysisPanel("trans"); return; }
        if (act == "act_expand") {
            popover.Expanded = true;
            popover.Locked = true;
            popover.ActiveTab = "sense";
            UpdateDialogueSafeArea();
            popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
            WriteOverlayDiag("popover_expanded", Cursor.Position, activeSurface);
            return;
        }
        if (act == "act_collapse") {
            popover.Expanded = false;
            UpdateDialogueSafeArea();
            popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
            return;
        }
        if (act == "act_uk") { Speak(activeTerm != "" ? activeTerm : activeSurface, "en-GB"); return; }
        if (act == "act_us") { Speak(activeTerm != "" ? activeTerm : activeSurface, "en-US"); return; }
        if (act == "act_copy") {
            try { Clipboard.SetText(activeSurface != "" ? activeSurface : S(line, "text")); popover.Toast = "已复制"; popover.Invalidate(); } catch (ExternalException) { }
            return;
        }
        if (act == "act_fav" && activeTerm != "") {
            var d = new Dictionary<string, object>(line); d["word"] = activeTerm;
            ThreadPool.QueueUserWorkItem(_ => {
                try { PostJson("reading/save", d); BeginInvoke((Action)(() => { popover.Favorited = true; popover.Toast = "已收藏 · " + activeTerm; popover.Invalidate(); })); } catch (WebException) { }
            });
            return;
        }
        if (act == "act_known" && activeTerm != "") {
            string w = activeTerm;
            ThreadPool.QueueUserWorkItem(_ => {
                try { PostJson("reading/master", new { word = w }); BeginInvoke((Action)(() => { states[w.ToLowerInvariant()] = "known"; popover.Toast = "已标记掌握"; popover.Invalidate(); })); } catch (WebException) { }
            });
            return;
        }
        if (act == "act_save_sentence") {
            var d = new Dictionary<string, object>(line); d["seq"] = seq; d["translation"] = transBar.Translation; d["analysis"] = ""; d["words"] = "";
            ThreadPool.QueueUserWorkItem(_ => {
                try { PostJson("reading/sentence-save", d); BeginInvoke((Action)(() => { popover.Toast = "整句已收藏"; popover.Invalidate(); })); } catch (WebException) { }
            });
            return;
        }
        if (act == "act_anki") {
            string w = activeTerm, ph = activePhonetic, mn = activeMeaning != "" ? activeMeaning : popover.BodyText, sent = S(line, "text"), gm = S(line, "game");
            popover.Toast = "正在发送到 Anki…"; popover.Invalidate();
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    var res = PostJson("anki/add", new { word = w, phonetic = ph, meaning = mn, sentence = sent, game = gm, url = ankiUrl });
                    BeginInvoke((Action)(() => { popover.Toast = S(res, "message"); popover.Invalidate(); }));
                } catch (WebException) { }
            });
            return;
        }
        if (act == "tab_grammar") {
            popover.Expanded = true;
            popover.Locked = true;
            popover.ActiveTab = "grammar";
            popover.BodyText = "正在解析句法…"; popover.ColorSegments.Clear();
            UpdateDialogueSafeArea();
            popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
            int gen = lineGen;
            string tgt = activeSurface, full = S(line, "text");
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    var res = PostJson("reading/analyze", new { text = tgt, sentence = full });
                    BeginInvoke((Action)(() => {
                        if (gen != lineGen) return;
                        popover.ColorSegments.Clear();
                        var segs = res.ContainsKey("segments") ? res["segments"] as System.Collections.ArrayList : null;
                        if (segs != null) {
                            foreach (Dictionary<string, object> sg in segs)
                                popover.ColorSegments.Add(new KeyValuePair<string, string>(S(sg, "role"), "[" + S(sg, "label") + "] " + S(sg, "text")));
                        }
                        var sbBody = new StringBuilder();
                        string tr = S(res, "translation");
                        if (tr != "") sbBody.AppendLine("① 整句翻译：" + tr);
                        var sk = res.ContainsKey("skeleton") ? res["skeleton"] as Dictionary<string, object> : null;
                        if (sk != null) {
                            sbBody.AppendLine("② 句子主干（" + S(sk, "pattern_type") + "）：主语 " + S(sk, "subject") + " · 谓语 " + S(sk, "predicate") + (S(sk, "object_or_predicative") != "" ? " · 宾/表 " + S(sk, "object_or_predicative") : ""));
                        }
                        sbBody.AppendLine("时态与语态：" + S(res, "tense_voice"));
                        var notes = res.ContainsKey("key_grammar_notes") ? res["key_grammar_notes"] as System.Collections.ArrayList : null;
                        if (notes != null && notes.Count > 0) {
                            sbBody.AppendLine("④ 重点语法：");
                            foreach (object n in notes) sbBody.AppendLine("• " + Convert.ToString(n));
                        }
                        var tips = res.ContainsKey("study_tips") ? res["study_tips"] as System.Collections.ArrayList : null;
                        if (tips != null && tips.Count > 0) {
                            sbBody.AppendLine("⑤ 学习重点：" + Convert.ToString(tips[0]));
                        }
                        popover.BodyText = sbBody.ToString().Trim();
                        UpdateDialogueSafeArea();
                        popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
                    }));
                } catch (WebException) { }
            });
            return;
        }
        if (act == "tab_context") {
            popover.Expanded = true;
            popover.Locked = true;
            popover.ActiveTab = "context";
            popover.BodyText = aiContext ? "正在请求语境精讲…" : "离线精讲生成中…";
            UpdateDialogueSafeArea();
            popover.Present(activeAnchorScreen, dialogueSafeAreaScreen, GameClientScreenRect(), Screen.FromRectangle(activeAnchorScreen).WorkingArea, popupAlpha, popupFontPt, popupPosition);
            int gen = lineGen;
            string prov = aiContext ? "openai" : "offline", full = S(line, "text"), gname = S(line, "game"), eid = S(line, "id"), hev = S(line, "hook_event");
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    string jid = S(PostJson("reading/lesson", new { sentence = full, game = gname, seq, provider = prov, word = activeSurface, teacher = true, id = eid, hook_event = hev }), "job");
                    BeginInvoke((Action)(() => { if (gen == lineGen) aiJob = jid; }));
                } catch (WebException) { }
            });
            return;
        }
        if (act == "tab_sense" && activeWordIdx >= 0) {
            OpenSelectionPopover(activeWordIdx, activeWordIdx, popover.Locked);
        } else if (act == "tab_sense" && selStart >= 0 && selEnd >= 0) {
            OpenSelectionPopover(Math.Min(selStart, selEnd), Math.Max(selStart, selEnd), popover.Locked);
        }
    }

    void OpenAnalysisPanel(string initialTab) {
        string full = ActivePageText();
        if (String.IsNullOrWhiteSpace(full)) return;
        // Stage 4 coordination: dismiss compact hover popover so the two panels never overlap
        if (popover.Visible) popover.Dismiss();
        analysisPanel.Collapsed = false;
        analysisPanel.ActiveTab = initialTab;
        analysisPanel.GameName = S(line, "game");
        analysisPanel.Toast = "";
        UpdateDialogueSafeArea();
        Rectangle gameRect = GameClientScreenRect();
        Rectangle screenWork = Screen.FromRectangle(gameRect.IsEmpty ? Screen.PrimaryScreen.WorkingArea : gameRect).WorkingArea;
        analysisPanel.Present(dialogueSafeAreaScreen, gameRect, screenWork);
        LoadAnalysisForCurrentDialogue();
        WriteOverlayDiag("analysis_panel_opened", Cursor.Position, full);
    }

    void CancelAnalysisJobAsync(string jobId, string activeDlgId = "", int activeRev = 0) {
        if (string.IsNullOrEmpty(jobId) && string.IsNullOrEmpty(activeDlgId)) return;
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                PostJson("v08/analysis/cancel", new { job = jobId, dialogue_id = activeDlgId, dialogue_revision = activeRev });
            } catch (WebException) { }
        });
    }

    void MergeValidatedDeepFields(Dictionary<string, object> structured) {
        if (structured == null) return;
        string nat = S(structured, "natural_translation");
        if (nat != "" && analysisPanel.TranslatedText == "") analysisPanel.TranslatedText = nat;
        string sStruct = S(structured, "sentence_structure");
        if (sStruct != "") analysisPanel.PatternType = sStruct;
        string subj = S(structured, "subject");
        string pred = S(structured, "predicate");
        string obj = S(structured, "object");
        if (subj != "") analysisPanel.SkeletonSubject = subj;
        if (pred != "") analysisPanel.SkeletonPredicate = pred;
        if (obj != "") analysisPanel.SkeletonObject = obj;

        var sClauses = structured.ContainsKey("clauses") ? structured["clauses"] as System.Collections.ArrayList : null;
        if (sClauses != null && sClauses.Count > 0) {
            foreach (object cItem in sClauses) {
                string cTxt = Convert.ToString(cItem);
                if (!String.IsNullOrWhiteSpace(cTxt) && !analysisPanel.ClausesAndModifiers.Any(n => n.Content == cTxt)) {
                    analysisPanel.ClausesAndModifiers.Add(new InGameAnalysisPanel.StructureNode {
                        Label = "Qwen3 结构",
                        Content = cTxt,
                        TagColor = Color.FromArgb(91, 184, 201)
                    });
                }
            }
        }
        var sCols = structured.ContainsKey("collocations") ? structured["collocations"] as System.Collections.ArrayList : null;
        var sPhrases = structured.ContainsKey("phrases") ? structured["phrases"] as System.Collections.ArrayList : null;
        Action<System.Collections.ArrayList, string> mergeCol = (arr, catLabel) => {
            if (arr == null) return;
            foreach (object item in arr) {
                string raw = Convert.ToString(item);
                if (String.IsNullOrWhiteSpace(raw)) continue;
                bool dup = false;
                foreach (var existing in analysisPanel.Collocations) {
                    if (raw.IndexOf(existing.Text, StringComparison.OrdinalIgnoreCase) >= 0) { dup = true; break; }
                }
                if (dup) continue;
                string head = raw;
                string body = "";
                int sep = raw.IndexOf('：');
                if (sep < 0) sep = raw.IndexOf(':');
                if (sep > 0) {
                    head = raw.Substring(0, sep).Trim();
                    body = raw.Substring(sep + 1).Trim();
                }
                analysisPanel.Collocations.Add(new InGameAnalysisPanel.CollocationCard {
                    Text = head,
                    Category = catLabel,
                    Meaning = body != "" ? body : raw,
                    ContextMeaning = "Qwen3 语境精讲",
                    Structure = head,
                    Restriction = "",
                    ExampleEn = "",
                    ExampleZh = "",
                    Tip = "",
                    Verified = true,
                    RelevanceScore = 0.92
                });
            }
        };
        mergeCol(sCols, "固定搭配");
        mergeCol(sPhrases, "短语表达");
        analysisPanel.SortCollocationsByRelevance();

        var sGram = structured.ContainsKey("grammar_points") ? structured["grammar_points"] as System.Collections.ArrayList : null;
        if (sGram != null) {
            foreach (object gItem in sGram) {
                string gt = Convert.ToString(gItem);
                string lineItem = "语法 · " + gt;
                if (!String.IsNullOrWhiteSpace(gt) && !analysisPanel.GrammarNotes.Contains(lineItem)) analysisPanel.GrammarNotes.Add(lineItem);
            }
        }
        var sCtx = structured.ContainsKey("contextual_meanings") ? structured["contextual_meanings"] as System.Collections.ArrayList : null;
        if (sCtx != null) {
            foreach (object mItem in sCtx) {
                string mt = Convert.ToString(mItem);
                string lineItem = "语境 · " + mt;
                if (!String.IsNullOrWhiteSpace(mt) && !analysisPanel.GrammarNotes.Contains(lineItem)) analysisPanel.GrammarNotes.Add(lineItem);
            }
        }
        var sMis = structured.ContainsKey("common_mistakes") ? structured["common_mistakes"] as System.Collections.ArrayList : null;
        if (sMis != null) {
            foreach (object eItem in sMis) {
                string et = Convert.ToString(eItem);
                string lineItem = "易错点 · " + et;
                if (!String.IsNullOrWhiteSpace(et) && !analysisPanel.StudyTips.Contains(lineItem)) analysisPanel.StudyTips.Add(lineItem);
            }
        }
        string lNote = S(structured, "learning_notes");
        string lItem = "精讲要点 · " + lNote;
        if (lNote != "" && !analysisPanel.StudyTips.Contains(lItem)) analysisPanel.StudyTips.Add(lItem);
    }

    void LoadAnalysisForCurrentDialogue() {
        string full = ActivePageText();
        if (String.IsNullOrWhiteSpace(full)) return;
        string dlgId = currentDialogueId;
        int rev = currentRevision;
        string gname = S(line, "game");
        string rawText = S(line, "text");
        string currentTranslation = transBar.Translation;
        int curSeq = seq;

        // Cancel any obsolete in-flight Qwen3 stream immediately
        if (activeDeepJob != "") {
            CancelAnalysisJobAsync(activeDeepJob, dlgId, rev);
            activeDeepJob = "";
        }

        // Immediate Stage-0 display: NEVER wait for Qwen3 before showing source text & existing translation!
        analysisPanel.IsLoading = false;
        analysisPanel.IsDeepStreaming = true;
        analysisPanel.FromCache = false;
        analysisPanel.AnalysisProgress = 0.14f;
        analysisPanel.AnalysisStageText = "正在加载本地基础语法分析…";
        analysisPanel.HighlightedPhrase = activeSurface;
        analysisPanel.ClearPendingDialogue();
        analysisPanel.LoadedDialogueId = dlgId;
        analysisPanel.LoadedRevision = rev;
        analysisPanel.OriginalSentence = full;
        if (currentTranslation != "") analysisPanel.TranslatedText = currentTranslation;
        analysisPanel.Invalidate();

        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var res = PostJson("reading/analyze", new {
                    sentence = full,
                    displayed_text = full,
                    page_text = full,
                    text = rawText != "" ? rawText : full,
                    selection = activeSurface,
                    dialogue_id = dlgId,
                    dialogue_revision = rev,
                    game = gname,
                    game_id = key,
                    seq = curSeq,
                    source_kind = "displayed",
                    deep_analysis = true,
                    current_translation = currentTranslation
                });
                if (IsDisposed || !IsHandleCreated) return;
                string deepJob = S(res, "analysis_job");
                BeginInvoke((Action)(() => {
                    if (analysisPanel.LoadedDialogueId != dlgId || analysisPanel.LoadedRevision != rev) return;
                    activeDeepJob = deepJob;
                    analysisPanel.IsLoading = false;
                    analysisPanel.OriginalSentence = S(res, "sentence") != "" ? S(res, "sentence") : full;
                    analysisPanel.TranslatedText = currentTranslation != "" ? currentTranslation : S(res, "translation");
                    analysisPanel.TenseVoice = S(res, "tense_voice");
                    analysisPanel.Confidence = S(res, "confidence") != "" ? S(res, "confidence") : "high";
                    analysisPanel.ContextSummary = S(res, "context_note");

                    var tr = res.ContainsKey("translation_result") ? res["translation_result"] as Dictionary<string, object> : null;
                    analysisPanel.LiteralGloss = tr != null ? S(tr, "literal_gloss") : "";
                    analysisPanel.ToneAndIntent = tr != null ? S(tr, "tone_and_intent") : "";
                    analysisPanel.ProviderLabel = tr != null ? S(tr, "provider") : "";
                    analysisPanel.AmbiguityFlag = tr != null && B(tr, "ambiguity_flag", false);
                    analysisPanel.AmbiguityReason = tr != null ? S(tr, "ambiguity_reason") : "";

                    analysisPanel.TranslationNotes.Clear();
                    var tns = (tr != null && tr.ContainsKey("translation_notes")) ? tr["translation_notes"] as System.Collections.ArrayList : null;
                    if (tns != null) {
                        foreach (object item in tns) analysisPanel.TranslationNotes.Add(Convert.ToString(item));
                    }
                    analysisPanel.DisambiguationNotes.Clear();
                    var dns = (tr != null && tr.ContainsKey("disambiguation_notes")) ? tr["disambiguation_notes"] as System.Collections.ArrayList : null;
                    if (dns != null) {
                        foreach (object item in dns) analysisPanel.DisambiguationNotes.Add(Convert.ToString(item));
                    }

                    var sk = res.ContainsKey("skeleton") ? res["skeleton"] as Dictionary<string, object> : null;
                    analysisPanel.PatternType = sk != null ? S(sk, "pattern_type") : "";
                    analysisPanel.SkeletonSubject = sk != null ? S(sk, "subject") : "";
                    analysisPanel.SkeletonPredicate = sk != null ? S(sk, "predicate") : "";
                    analysisPanel.SkeletonObject = sk != null ? S(sk, "object_or_predicative") : "";

                    analysisPanel.ClausesAndModifiers.Clear();
                    var cls = (sk != null && sk.ContainsKey("clauses")) ? sk["clauses"] as System.Collections.ArrayList : null;
                    if (cls != null) {
                        foreach (Dictionary<string, object> c in cls) {
                            analysisPanel.ClausesAndModifiers.Add(new InGameAnalysisPanel.StructureNode {
                                Label = S(c, "label") != "" ? S(c, "label") : "从句",
                                Content = S(c, "span") + "\n" + S(c, "explanation"),
                                TagColor = Color.FromArgb(226, 168, 86)
                            });
                        }
                    }
                    var mods = (sk != null && sk.ContainsKey("modifiers")) ? sk["modifiers"] as System.Collections.ArrayList : null;
                    if (mods != null) {
                        foreach (Dictionary<string, object> m in mods) {
                            analysisPanel.ClausesAndModifiers.Add(new InGameAnalysisPanel.StructureNode {
                                Label = S(m, "label") != "" ? S(m, "label") : "修饰成分",
                                Content = S(m, "span") + "\n" + S(m, "explanation"),
                                TagColor = Color.FromArgb(148, 178, 224)
                            });
                        }
                    }

                    analysisPanel.Collocations.Clear();
                    var cols = res.ContainsKey("collocations") ? res["collocations"] as System.Collections.ArrayList : null;
                    if (cols != null) {
                        foreach (Dictionary<string, object> c in cols) {
                            analysisPanel.Collocations.Add(new InGameAnalysisPanel.CollocationCard {
                                Text = S(c, "text"),
                                Category = S(c, "category"),
                                Meaning = S(c, "meaning"),
                                ContextMeaning = S(c, "context_meaning"),
                                Structure = S(c, "structure"),
                                Restriction = S(c, "restriction"),
                                ExampleEn = S(c, "example_en"),
                                ExampleZh = S(c, "example_zh"),
                                Tip = S(c, "tip"),
                                Verified = B(c, "verified", true),
                                RelevanceScore = (double)F(c, "relevance_score", 0.8f)
                            });
                        }
                        analysisPanel.SortCollocationsByRelevance();
                    }

                    analysisPanel.GrammarNotes.Clear();
                    var gns = res.ContainsKey("key_grammar_notes") ? res["key_grammar_notes"] as System.Collections.ArrayList : null;
                    if (gns != null) {
                        foreach (object item in gns) analysisPanel.GrammarNotes.Add(Convert.ToString(item));
                    }
                    analysisPanel.StudyTips.Clear();
                    var sts = res.ContainsKey("study_tips") ? res["study_tips"] as System.Collections.ArrayList : null;
                    if (sts != null) {
                        foreach (object item in sts) analysisPanel.StudyTips.Add(Convert.ToString(item));
                    }

                    if (transBar.Translation == "" && analysisPanel.TranslatedText != "") {
                        transBar.Translation = analysisPanel.TranslatedText;
                    }
                    if (deepJob != "") {
                        analysisPanel.IsDeepStreaming = true;
                        analysisPanel.AnalysisProgress = 0.25f;
                        analysisPanel.AnalysisStageText = "基础分析已就绪 · Qwen3 流式精讲中…";
                    } else {
                        analysisPanel.IsDeepStreaming = false;
                        analysisPanel.AnalysisProgress = 1.0f;
                        analysisPanel.AnalysisStageText = "本地语法分析已就绪";
                    }
                    analysisPanel.Invalidate();
                }));

                // Stage 3 progressive validated streaming poll (200 ms interval; never renders unvalidated JSON)
                for (int attempt = 0; deepJob != "" && attempt < 300 && !IsDisposed; attempt++) {
                    Thread.Sleep(attempt == 0 ? 120 : 220);
                    var update = PostJson("v08/local-models/poll", new { job = deepJob });
                    if (B(update, "cancelled", false)) {
                        if (IsHandleCreated && !IsDisposed) BeginInvoke((Action)(() => {
                            if (analysisPanel.LoadedDialogueId == dlgId && analysisPanel.LoadedRevision == rev) {
                                analysisPanel.IsDeepStreaming = false;
                                analysisPanel.AnalysisStageText = "";
                                analysisPanel.Invalidate();
                            }
                        }));
                        break;
                    }
                    if (B(update, "pending", false)) {
                        var partial = update.ContainsKey("partial_fields") ? update["partial_fields"] as Dictionary<string, object> : null;
                        float prog = F(update, "progress", 0.25f);
                        if (partial != null && partial.Count > 0 && IsHandleCreated && !IsDisposed) {
                            BeginInvoke((Action)(() => {
                                if (!analysisPanel.Visible ||
                                    analysisPanel.LoadedDialogueId != dlgId || analysisPanel.LoadedRevision != rev) return;
                                if (!analysisPanel.Pinned && (currentDialogueId != dlgId || currentRevision != rev)) return;
                                MergeValidatedDeepFields(partial);
                                analysisPanel.IsDeepStreaming = true;
                                analysisPanel.AnalysisProgress = Math.Max(0.28f, Math.Min(0.95f, prog));
                                analysisPanel.AnalysisStageText = "Qwen3 深度精讲流式校验中 " + ((int)Math.Round(analysisPanel.AnalysisProgress * 100)) + "%";
                                analysisPanel.Invalidate();
                            }));
                        }
                        continue;
                    }
                    var tips = update.ContainsKey("result") ? update["result"] as Dictionary<string, object> : null;
                    bool isCached = B(update, "cached", false);
                    int totalMs = update.ContainsKey("total_ms") && update["total_ms"] != null ? Convert.ToInt32(update["total_ms"]) : 0;
                    if (tips != null && IsHandleCreated && !IsDisposed) BeginInvoke((Action)(() => {
                        if (!analysisPanel.Visible ||
                            analysisPanel.LoadedDialogueId != dlgId || analysisPanel.LoadedRevision != rev) return;
                        if (!analysisPanel.Pinned && (currentDialogueId != dlgId || currentRevision != rev)) return;
                        var structured = tips.ContainsKey("structured") ? tips["structured"] as Dictionary<string, object> : null;
                        if (structured != null) {
                            MergeValidatedDeepFields(structured);
                        } else {
                            foreach (var tip in tips) {
                                if (tip.Key == "structured") continue;
                                analysisPanel.StudyTips.Add(tip.Key + " · " + Convert.ToString(tip.Value));
                            }
                        }
                        analysisPanel.IsDeepStreaming = false;
                        analysisPanel.FromCache = isCached;
                        analysisPanel.AnalysisProgress = 1.0f;
                        analysisPanel.AnalysisStageText = isCached
                            ? "缓存命中 · Qwen3 深度精讲已就绪"
                            : ("Qwen3 深度精讲已完成" + (totalMs > 0 ? " (" + (totalMs / 1000.0).ToString("0.1") + "s)" : ""));
                        analysisPanel.Toast = isCached ? "深度精讲缓存秒开" : "Qwen3 深度精讲已更新";
                        analysisPanel.Invalidate();
                    }));
                    break;
                }
            } catch (WebException) {
                if (!IsDisposed && IsHandleCreated) BeginInvoke((Action)(() => {
                    analysisPanel.IsLoading = false;
                    analysisPanel.IsDeepStreaming = false;
                    analysisPanel.AnalysisStageText = "本地语言分析服务暂不可用";
                    if (analysisPanel.TranslatedText == "") analysisPanel.TranslatedText = "本地语言分析服务暂不可用";
                    analysisPanel.Invalidate();
                }));
            }
        });
    }

    void RequestPhraseDeepAnalysis(string phraseText) {
        if (string.IsNullOrWhiteSpace(phraseText) || string.IsNullOrWhiteSpace(analysisPanel.OriginalSentence)) return;
        string sent = analysisPanel.OriginalSentence;
        string dlgId = analysisPanel.LoadedDialogueId;
        int rev = analysisPanel.LoadedRevision;
        analysisPanel.HighlightedPhrase = phraseText;
        analysisPanel.Toast = "正在精讲短语「" + phraseText + "」…";
        analysisPanel.Invalidate();
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var started = PostJson("v08/analysis/phrase", new {
                    sentence = sent,
                    phrase = phraseText,
                    dialogue_id = dlgId,
                    dialogue_revision = rev,
                    game = analysisPanel.GameName,
                    game_id = key
                });
                string pJob = S(started, "job");
                for (int i = 0; pJob != "" && i < 120 && !IsDisposed; i++) {
                    Thread.Sleep(200);
                    var pollRes = PostJson("v08/local-models/poll", new { job = pJob });
                    if (B(pollRes, "pending", false)) continue;
                    var res = pollRes.ContainsKey("result") ? pollRes["result"] as Dictionary<string, object> : null;
                    if (res != null && IsHandleCreated && !IsDisposed) {
                        BeginInvoke((Action)(() => {
                            if (analysisPanel.LoadedDialogueId != dlgId || analysisPanel.LoadedRevision != rev) return;
                            string meaning = S(res, "meaning");
                            string role = S(res, "grammar_role");
                            string nuance = S(res, "contextual_nuance");
                            string mis = S(res, "common_mistake");
                            for (int idx = 0; idx < analysisPanel.Collocations.Count; idx++) {
                                var c = analysisPanel.Collocations[idx];
                                if (string.Equals(c.Text, phraseText, StringComparison.OrdinalIgnoreCase)) {
                                    c.ContextMeaning = meaning != "" ? meaning : c.ContextMeaning;
                                    c.Structure = role != "" ? role : c.Structure;
                                    c.Tip = (nuance != "" ? nuance : "") + (mis != "" ? (nuance != "" ? "｜易错：" : "易错：") + mis : "");
                                    c.RelevanceScore = 1.0;
                                    analysisPanel.Collocations[idx] = c;
                                    break;
                                }
                            }
                            analysisPanel.SortCollocationsByRelevance();
                            analysisPanel.Toast = "短语「" + phraseText + "」精讲已更新";
                            analysisPanel.Invalidate();
                        }));
                    }
                    break;
                }
            } catch (WebException) { }
        });
    }

    void HandleAnalysisPanelAction(string act) {
        if (act == "panel_close") {
            if (activeDeepJob != "") { CancelAnalysisJobAsync(activeDeepJob); activeDeepJob = ""; }
            analysisPanel.Dismiss();
            return;
        }
        if (act.StartsWith("pact_phrase_deep:", StringComparison.Ordinal)) {
            RequestPhraseDeepAnalysis(act.Substring("pact_phrase_deep:".Length));
            return;
        }
        if (act == "panel_pin") { analysisPanel.Pinned = !analysisPanel.Pinned; analysisPanel.Invalidate(); return; }
        if (act == "panel_collapse") {
            analysisPanel.Collapsed = true;
            UpdateDialogueSafeArea();
            Rectangle gr = GameClientScreenRect();
            analysisPanel.Present(dialogueSafeAreaScreen, gr, Screen.FromRectangle(gr.IsEmpty ? Screen.PrimaryScreen.WorkingArea : gr).WorkingArea);
            return;
        }
        if (act == "panel_expand") {
            analysisPanel.Collapsed = false;
            UpdateDialogueSafeArea();
            Rectangle gr = GameClientScreenRect();
            analysisPanel.Present(dialogueSafeAreaScreen, gr, Screen.FromRectangle(gr.IsEmpty ? Screen.PrimaryScreen.WorkingArea : gr).WorkingArea);
            if (analysisPanel.HasPendingNewDialogue) LoadAnalysisForCurrentDialogue();
            return;
        }
        if (act == "panel_switch_new") {
            LoadAnalysisForCurrentDialogue();
            return;
        }
        if (act == "pact_copy_en") {
            try { Clipboard.SetText(analysisPanel.OriginalSentence); analysisPanel.Toast = "已复制英文原句"; analysisPanel.Invalidate(); } catch (ExternalException) { }
            return;
        }
        if (act == "pact_copy_zh") {
            try { Clipboard.SetText(analysisPanel.TranslatedText); analysisPanel.Toast = "已复制中文译文"; analysisPanel.Invalidate(); } catch (ExternalException) { }
            return;
        }
        if (act == "pact_save") {
            var d = new Dictionary<string, object>(line);
            d["seq"] = seq;
            d["text"] = analysisPanel.OriginalSentence;
            d["translation"] = analysisPanel.TranslatedText;
            d["analysis"] = analysisPanel.PatternType + " | " + analysisPanel.TenseVoice;
            d["words"] = String.Join(", ", analysisPanel.Collocations.Select(c => c.Text).ToArray());
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    PostJson("reading/sentence-save", d);
                    if (!IsDisposed && IsHandleCreated) BeginInvoke((Action)(() => { analysisPanel.Toast = "句子已收藏"; analysisPanel.Invalidate(); }));
                } catch (WebException) { }
            });
            return;
        }
        if (act == "pact_anki") {
            string sent = analysisPanel.OriginalSentence;
            string tr = analysisPanel.TranslatedText;
            string gm = S(line, "game");
            analysisPanel.Toast = "正在发送到 Anki…"; analysisPanel.Invalidate();
            ThreadPool.QueueUserWorkItem(_ => {
                try {
                    var res = PostJson("anki/add", new { word = sent, phonetic = "", meaning = tr, sentence = sent, game = gm, url = ankiUrl });
                    if (!IsDisposed && IsHandleCreated) BeginInvoke((Action)(() => { analysisPanel.Toast = S(res, "message"); analysisPanel.Invalidate(); }));
                } catch (WebException) { }
            });
            return;
        }
    }

    void Speak(string text, string culture) {
        if (String.IsNullOrWhiteSpace(text)) return;
        ThreadPool.QueueUserWorkItem(_ => {
            try {
                var sp = new SpeechSynthesizer();
                var v = sp.GetInstalledVoices().FirstOrDefault(x => x.Enabled && x.VoiceInfo.Culture.Name == culture)
                    ?? sp.GetInstalledVoices().FirstOrDefault(x => x.Enabled && x.VoiceInfo.Culture.Name.StartsWith("en"));
                if (v == null) { sp.Dispose(); return; }
                sp.SelectVoice(v.VoiceInfo.Name);
                sp.SpeakCompleted += (s, ev) => sp.Dispose();
                sp.SpeakAsync(text);
            } catch (Exception) { }
        });
    }

    ReadingLayer(string[] args) {
        try { SetThreadDpiAwarenessContext(new IntPtr(-4)); }
        catch (EntryPointNotFoundException) { }
        catch (System.ComponentModel.Win32Exception) { }

        exe = Path.GetFullPath(args[0]);
        gameDir = Path.GetDirectoryName(exe);
        isNarcissu = String.Equals(Path.GetFileName(exe), "narci2.exe", StringComparison.OrdinalIgnoreCase);
        layoutPath = args[1];
        owner = Process.GetProcessById(int.Parse(args[2]));
        key = args[3];
        authority = args.Length == 6 ? args[4] : "http://127.0.0.1:17841";
        targetPid = args.Length == 6 ? int.Parse(args[5]) : 0;

        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string homeRoot = Environment.GetEnvironmentVariable("ENGLISHQUEST_HOME");
        if (String.IsNullOrEmpty(homeRoot)) homeRoot = Environment.GetEnvironmentVariable("EQ_ROOT");
        if (String.IsNullOrEmpty(homeRoot)) homeRoot = appDir;
        string testRoot = Environment.GetEnvironmentVariable("ENGLISHQUEST_TEST_ROOT");
        if (!String.IsNullOrEmpty(testRoot))
            timingPath = Path.Combine(testRoot, "reading-timing.jsonl");

        string diagBase = !String.IsNullOrEmpty(testRoot) ? testRoot : homeRoot;
        hitDiag = new HitTestDiagnostics(diagBase);
        try {
            string diagDir = Path.Combine(diagBase, "diagnostics", "dialogue-overlay");
            Directory.CreateDirectory(diagDir);
            diagLogPath = Path.Combine(diagDir, "overlay-diag.jsonl");
        } catch (Exception) { }

        session = Guid.NewGuid().ToString("N");
        Text = "EnglishQuest Reading";
        popover.OnAction = HandlePopoverAction;
        analysisPanel.OnAction = HandleAnalysisPanelAction;
        analysisPanel.OnGeometryChanged = (wDip, side, manualPos) => {
            WriteOverlayDiag("analysis_panel_geometry", Cursor.Position, side + ":" + wDip);
        };
        popover.OnHoverChanged = inside => {
            if (inside) closeTimer.Stop();
            else if (popover.Visible && !popover.Locked && hoverIdx < 0) { closeTimer.Stop(); closeTimer.Start(); }
        };

        hoverTimer.Tick += (s, e) => {
            hoverTimer.Stop();
            if (hoverLookup && hoverIdx >= 0 && hoverIdx < words.Count && !isDraggingPhrase && (!popover.Locked || hoverIdx != activeWordIdx))
                OpenSelectionPopover(hoverIdx, hoverIdx, false);
        };
        closeTimer.Tick += (s, e) => {
            closeTimer.Stop();
            if (popover.Visible && !popover.Locked && !popover.MouseInside && hoverIdx < 0)
                popover.Dismiss();
        };
        pointerTimer.Tick += (s, e) => PollPointerObserver();
        timer.Tick += (s, e) => { try { Tick(); } catch (WebException) { } catch (IOException) { } catch (ArgumentException) { } };
        FormClosed += (s, e) => {
            timer.Stop(); pointerTimer.Stop(); hoverTimer.Stop(); closeTimer.Stop();
            Hotkeys(false);
            if (emergencyHotkey) { UnregisterHotKey(Handle, 4); emergencyHotkey = false; }
            ResetGame();
            popover.Dispose(); analysisPanel.Dispose(); transBar.Dispose();
            Application.ExitThread();
        };
        SyncPrefsAsync();
        timer.Start();
        pointerTimer.Start();
    }

    [STAThread]
    static void Main(string[] args) {
        if (args.Length != 4 && args.Length != 6) return;
        try { SetThreadDpiAwarenessContext(new IntPtr(-4)); }
        catch (EntryPointNotFoundException) { }
        catch (System.ComponentModel.Win32Exception) { }
        Application.EnableVisualStyles();
        using (var form = new ReadingLayer(args)) {
            var h = form.Handle;
            Application.Run();
        }
    }
}
