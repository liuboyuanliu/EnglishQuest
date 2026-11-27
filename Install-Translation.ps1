$ErrorActionPreference='Stop'
$root = if ($env:ENGLISHQUEST_HOME) { $env:ENGLISHQUEST_HOME } elseif ($env:EQ_ROOT) { $env:EQ_ROOT } else { $PSScriptRoot }
$env:UV_CACHE_DIR="$root\cache\uv"; $env:UV_PYTHON_INSTALL_DIR="$root\cache\uv-python"
$env:TEMP=$env:TMP="$root\temp"
$env:UV_TOOL_DIR="$root\cache\uv-tools"
$venv="$root\cache\reading-translation"
if (!(Test-Path "$venv\Scripts\python.exe")) {
    uv venv --python 3.12 "$venv"
    if ($LASTEXITCODE -ne 0){throw '无法创建翻译环境'}
}
uv pip install --python "$venv\Scripts\python.exe" ctranslate2==4.9.0 sentencepiece==0.2.3
if ($LASTEXITCODE -ne 0){throw '翻译依赖安装失败'}
$archive="$root\cache\translate-en-zh.argosmodel"
if (!(Test-Path $archive)){Invoke-WebRequest 'https://argos-net.com/v1/translate-en_zh-1_9.argosmodel' -OutFile $archive}
if ((Get-FileHash $archive).Hash -ne '433E7C4F034D87FBE2353161E05F18646D7999452F801A4E1F0378522B9850AB'){throw '翻译模型校验失败'}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$dest="$root\models\reading-translation"
if (!(Test-Path "$dest\translate-en_zh-1_9\model\model.bin")){
    [IO.Compression.ZipFile]::ExtractToDirectory($archive,$dest)
}
