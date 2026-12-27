param(
    [Parameter(Mandatory)][string]$GameRoot,
    [string]$Python = "$PSScriptRoot\.venv-manager\Scripts\python.exe",
    [switch]$RuntimeOnly,
    [switch]$Release
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $env:PYTHONUTF8 = '1'
    New-Item -ItemType Directory -Path dist/runtime -Force | Out-Null
    $runtime = "$PSScriptRoot\dist\runtime\BazaarSkinManager.Runtime.dll"
    & ./build-runtime.ps1 -SourceRoot $PSScriptRoot -GameRoot $GameRoot -OutputDll $runtime
    $dll = Get-Item -LiteralPath $runtime
    @{schema_version=1;component='runtime-adapter';version='2.0.0';executable=$dll.Name;sha256=(Get-FileHash -LiteralPath $runtime).Hash.ToLowerInvariant();bytes=$dll.Length} |
        ConvertTo-Json | Set-Content dist/runtime/runtime-build.json -Encoding utf8
    if (!$RuntimeOnly) {
        & ./build-preview.ps1 -GameRoot $GameRoot
        $site = & $Python -c "import sysconfig; print(sysconfig.get_path('purelib'))"
        $options = @('--clean','--noconfirm','--onefile','--windowed','--name','大巴扎皮肤管理器',
            '--version-file','version.txt','--collect-all','UnityPy','--collect-all','archspec','--hidden-import','_cffi_backend','--hidden-import','_miniaudio','--hidden-import','unity_bundle_texture_patch',
            '--add-binary',"$site\fmod_toolkit\libfmod\Windows\x64\fmod.dll;fmod_toolkit\libfmod\Windows\x64",
            '--add-data','dist/preview;dist/preview','--add-data','manager;manager','--add-data','dist/runtime;dist/runtime',
            '--add-data','third_party;third_party','--add-data','spine-converter;spine-converter',
            '--add-data','tools/unity_bundle_texture_patch.py;tools','tools/manager_v2.py')
        $env:PYTHONHASHSEED = "42"
        & $Python -m PyInstaller @options
        if ($LASTEXITCODE) {throw "Build failed"}
        if ($Release) {
            & $Python tools/publish_update.py
            if ($LASTEXITCODE) {throw "Release signing failed"}
        }
    }
} finally { Pop-Location }



