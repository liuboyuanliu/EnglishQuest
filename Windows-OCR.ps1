param([long]$Window = 0,[double[]]$Region,[ValidateRange(0.25,10)][double]$Interval = 0.75,[switch]$Once,[string]$Session="windows-ocr",[int]$Owner=0,[switch]$Narcissu,[switch]$QuietLayer)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$root = if ($env:ENGLISHQUEST_HOME) { $env:ENGLISHQUEST_HOME } elseif ($env:EQ_ROOT) { $env:EQ_ROOT } else { $PSScriptRoot }
if ($env:ENGLISHQUEST_TEST_ROOT) {
    $test = [IO.Path]::GetFullPath($env:ENGLISHQUEST_TEST_ROOT)
    $root = $test
}
$data = Join-Path $root 'data'
foreach ($n in 'data','temp','logs','screenshots') {[IO.Directory]::CreateDirectory((Join-Path $root $n)) | Out-Null}
$env:TEMP = $env:TMP = Join-Path $root 'temp'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing,System.Runtime.WindowsRuntime
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class EQWindow {
    [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left,Top,Right,Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct Point { public int X,Y; }
        [DllImport("user32",CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string cls,string title);
    [DllImport("user32")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] public static extern bool GetWindowRect(IntPtr h,out Rect rect);
    [DllImport("user32")] public static extern bool GetClientRect(IntPtr h,out Rect r);
    [DllImport("user32")] public static extern bool ClientToScreen(IntPtr h,ref Point p);
    [DllImport("user32")] public static extern bool IsWindow(IntPtr h);
    [DllImport("user32")] public static extern bool PrintWindow(IntPtr h,IntPtr dc,uint flags);
    [DllImport("user32")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr c);
    [DllImport("user32")] public static extern uint GetDpiForWindow(IntPtr h);
}
"@
[void][EQWindow]::SetThreadDpiAwarenessContext([IntPtr](-4))
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'} | Select-Object -First 1
function Await-Result($operation,[Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null,@($operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if (!$engine) {
    $lang=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Select-Object -First 1
    if (!$lang) {throw '系统没有本地 OCR 语言包，请使用 GSM。'}
    $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    Write-Host ("当前系统 OCR 语言为 "+$lang.LanguageTag+"，拉丁字母识别效果依字体而异。")
}
if (!$Window) {Write-Host '请在 4 秒内切换到游戏窗口。'; Start-Sleep 4; $Window=[EQWindow]::GetForegroundWindow().ToInt64()}
$handle=[IntPtr]$Window
$game=Get-Process | Where-Object {$_.MainWindowHandle -eq $handle} | Select-Object -First 1
if (!$game) {throw '请选择具有主窗口的游戏。'}
function Bounds {
    $rect=New-Object EQWindow+Rect
    $origin=New-Object EQWindow+Point
    if (![EQWindow]::GetClientRect($handle,[ref]$rect) -or ![EQWindow]::ClientToScreen($handle,[ref]$origin)) {throw '游戏窗口已关闭。'}
    [Drawing.Rectangle]::new($origin.X,$origin.Y,$rect.Right,$rect.Bottom)
}
if ($Narcissu) {$Region=@(0.02,0.57,0.96,0.25)}
if (!$Region) {
    $bounds=Bounds
    $form=[Windows.Forms.Form]::new()
     $form.Text="EnglishQuest 字幕区域"; $form.FormBorderStyle='None'; $form.StartPosition='Manual'; $form.Bounds=$bounds
    $form.TopMost=$true; $form.BackColor='Black'; $form.Opacity=0.35; $form.Cursor='Cross'; $form.KeyPreview=$true
    $form.Add_KeyDown({if($_.KeyCode -eq 'Escape') {$form.Close()}})
    $form.Add_MouseDown({$script:start=$_.Location})
    $form.Add_MouseUp({
        if (!$script:start) {return}
        $w=[Math]::Abs($_.X-$script:start.X); $h=[Math]::Abs($_.Y-$script:start.Y)
        if($w -lt 12 -or $h -lt 8){return}
        $script:selection=@(([Math]::Min($_.X,$script:start.X)/$form.ClientSize.Width),([Math]::Min($_.Y,$script:start.Y)/$form.ClientSize.Height),($w/$form.ClientSize.Width),($h/$form.ClientSize.Height))
        $form.Close()
    })
    Write-Host '在游戏客户区拖选字幕。Esc 取消。'
    [void]$form.ShowDialog(); $form.Dispose()
    if (!$script:selection) {return}
    $Region=$script:selection
    [void][EQWindow]::SetForegroundWindow($handle)
}
if ($Region.Count -ne 4 -or ($Region | Where-Object {$_ -lt 0 -or $_ -gt 1}) -or $Region[2] -le 0 -or $Region[3] -le 0 -or $Region[0]+$Region[2] -gt 1.001 -or $Region[1]+$Region[3] -gt 1.001) {throw '字幕区域超出客户区'}
if ($Session -notmatch '^[a-z0-9-]+$') {throw '无效捕获会话'}
$state=Join-Path $data "$Session.json"
$card=$null
if (!$QuietLayer -and !$Once -and (Test-Path "$PSScriptRoot/GameCard.exe")) {
    $card=Start-Process "$PSScriptRoot/GameCard.exe" -ArgumentList "$Window",('"'+$state+'"'),"$PID" -PassThru
}
$utf8=[Text.UTF8Encoding]::new($false)
$lastHash=''; $lastText=''
function Publish($value) {
    $tmp="$state.$PID.tmp"
    [IO.File]::WriteAllText($tmp,($value | ConvertTo-Json -Compress),$utf8)
    if ([IO.File]::Exists($state)) {[IO.File]::Replace($tmp,$state,[System.Management.Automation.Language.NullString]::Value)} else {[IO.File]::Move($tmp,$state)}
}
try {
    while ([EQWindow]::IsWindow($handle)) {
        if($Owner -and !(Get-Process -Id $Owner -ErrorAction SilentlyContinue)){break}
        if ([EQWindow]::IsIconic($handle) -or (!$Once -and [EQWindow]::GetForegroundWindow() -ne $handle)) {
            if($Once){throw '游戏未处于前台'}
            Start-Sleep -Milliseconds 300; continue
        }
        $bounds=Bounds
        $nativeW=$bounds.Width; $nativeH=$bounds.Height; 
        $w=[Math]::Max(1,[int]($nativeW*$Region[2])); $h=[Math]::Max(1,[int]($nativeH*$Region[3]))
        if ($QuietLayer -and $Narcissu) {
            $reader=[EQWindow]::FindWindow($null,'EnglishQuest Reading')
            $rect=New-Object EQWindow+Rect
            if ([EQWindow]::IsWindowVisible($reader) -and [EQWindow]::GetWindowRect($reader,[ref]$rect)) {
                $overlay=[Drawing.Rectangle]::FromLTRB($rect.Left,$rect.Top,$rect.Right,$rect.Bottom)
                $band=[Drawing.Rectangle]::new(($bounds.Left+[int]($nativeW*$Region[0])),($bounds.Top+[int]($nativeH*$Region[1])),$w,$h)
                if ($overlay.IntersectsWith($band)) {Start-Sleep -Milliseconds 160;continue}
            }
        }
        $bmp=[Drawing.Bitmap]::new($w,$h)
        $g=[Drawing.Graphics]::FromImage($bmp); $ms=[IO.MemoryStream]::new()
        try {
            $frame=[Drawing.Bitmap]::new($bounds.Width,$bounds.Height)
            $frameGraphics=[Drawing.Graphics]::FromImage($frame)
            try {
                if ($Narcissu) {$frameGraphics.CopyFromScreen($bounds.Left,$bounds.Top,0,0,$bounds.Size)} else {
                $dc=$frameGraphics.GetHdc()
                try {if (![EQWindow]::PrintWindow($handle,$dc,3)){throw '游戏没有提供可读窗口帧，请使用 GSM 捕获。'}} finally {$frameGraphics.ReleaseHdc($dc)}}
                $g.DrawImage($frame,[Drawing.Rectangle]::new(0,0,$w,$h),[Drawing.Rectangle]::new([int]($nativeW*$Region[0]),[int]($nativeH*$Region[1]),$w,$h),[Drawing.GraphicsUnit]::Pixel)
            } finally {$frameGraphics.Dispose();$frame.Dispose()}
            $bmp.Save($ms,[Drawing.Imaging.ImageFormat]::Png)
            $bytes=$ms.ToArray()
            $sha=[Security.Cryptography.SHA256]::Create()
            try {$hash=[BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','')} finally {$sha.Dispose()}
            if ($hash -ne $lastHash) {
                $ms.Position=0
                $ras=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
                try {
                    $decoder=Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
                    $software=Await-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime])
                    try {$recognized=Await-Result ($engine.RecognizeAsync($software)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])} finally {$software.Dispose()}
                } finally {$ras.Dispose()}
                $text=($recognized.Lines | ForEach-Object {$_.Text.Trim()}) -join " "
                if($text -and $text -ne $lastText){
                    $snapshot=Join-Path $root "screenshots\ocr-$hash.png"
                    if (![IO.File]::Exists($snapshot)){[IO.File]::WriteAllBytes($snapshot,$bytes)}
                    Publish @{id=$hash;text=$text;game=$game.MainWindowTitle;screenshot=$snapshot;audio='';dpi=[EQWindow]::GetDpiForWindow($handle);width=$bounds.Width;height=$bounds.Height}
                    $lastText=$text
                }
                $lastHash=$hash
                if ($Once) {if(!$text){throw '该区域未识别出文字'}; Write-Output $text; break}
            }
        } finally {$g.Dispose();$bmp.Dispose();$ms.Dispose()}
        Start-Sleep -Milliseconds ([int](1000*$Interval))
    }
} finally {if ($card -and !$card.HasExited){$card.CloseMainWindow() | Out-Null}; if (!$Once) {Publish @{status='Windows OCR 已停止，请重新选择游戏。'}}}










