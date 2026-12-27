#requires -Version 7.0
[CmdletBinding()]
param([switch]$Offline)
$ErrorActionPreference = 'Stop'

function Get-VerifiedBuildDependency([string]$RelativePath, [string]$Url, [string]$Sha256) {
    $target = Join-Path $PSScriptRoot $RelativePath
    if (Test-Path -LiteralPath $target) {
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $Sha256) {
            throw "Unexpected SHA-256. Check the existing file before replacing it: $target"
        }
    } else {
        if ($Offline) { throw "Missing dependency: $target" }
        $tmp = "$target.$([guid]::NewGuid().ToString('N')).tmp"
        try {
            Invoke-WebRequest -Uri $Url -OutFile $tmp -TimeoutSec 120
            if ((Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash -ne $Sha256) {
                throw "Unexpected SHA-256 from $Url"
            }
            [IO.File]::Move($tmp, $target)
        } finally {
            if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp }
        }
    }
    Write-Output "Verified $RelativePath"
}

Get-VerifiedBuildDependency 'third_party/BepInEx/BepInEx_win_x64_5.4.23.5.zip' 'https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.5/BepInEx_win_x64_5.4.23.5.zip' '82f9878551030f54657792c0740d9d51a09500eeae1fba21106b0c441e6732c4'
Get-VerifiedBuildDependency 'spine-converter/SpineSkeletonDataConverter.exe' 'https://github.com/wang606/SpineSkeletonDataConverter/releases/download/v3.8/SpineSkeletonDataConverter.exe' 'b2ca82e46f1f4ca463abf0ccfab32e3c01eb0dd89fc7289b6478f728ca8ed68a'
