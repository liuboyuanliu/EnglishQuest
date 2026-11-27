$baseRoot = if ($env:ENGLISHQUEST_HOME) { $env:ENGLISHQUEST_HOME } elseif ($env:EQ_ROOT) { $env:EQ_ROOT } else { $PSScriptRoot }
$portable = Join-Path $baseRoot 'cache\gsm-2026.11.0\GameSentenceMiner.exe'
if (Test-Path -LiteralPath $portable) {
    & (Join-Path $PSScriptRoot 'runtime/python.exe') -B (Join-Path $PSScriptRoot 'gsm_profile.py') $portable
    exit $LASTEXITCODE
}
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Title = '选择已安装的 GameSentenceMiner 程序'
$dialog.Filter = 'GSM desktop (*.exe)|*.exe'
if ($dialog.ShowDialog() -eq 'OK') {
    & (Join-Path $PSScriptRoot 'runtime/python.exe') (Join-Path $PSScriptRoot 'gsm_profile.py') $dialog.FileName
}

