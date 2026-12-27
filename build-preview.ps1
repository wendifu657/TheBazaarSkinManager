param([Parameter(Mandatory)][string]$GameRoot)
$ErrorActionPreference = 'Stop'
Add-Type -Path (Join-Path $PSHOME 'Microsoft.CodeAnalysis.dll')
Add-Type -Path (Join-Path $PSHOME 'Microsoft.CodeAnalysis.CSharp.dll')
$net = Get-ChildItem -LiteralPath "$env:ProgramFiles\dotnet\shared\Microsoft.NETCore.App" -Directory |
    Where-Object { $_.Name -like '6.*' } | Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (!$net) { throw '.NET 6 runtime is needed for the animation player build' }
$spine = Join-Path $GameRoot 'TheBazaar_Data\Managed\spine-csharp.dll'
$refs = [System.Collections.Generic.List[Microsoft.CodeAnalysis.MetadataReference]]::new()
foreach ($name in @('System.Private.CoreLib','netstandard','System.Runtime','System.Collections','System.Console','System.Text.RegularExpressions')) {
    $refs.Add([Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile((Join-Path $net.FullName "$name.dll")))
}
$refs.Add([Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile($spine))
$tree = [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([IO.File]::ReadAllText("$PSScriptRoot\src\Preview\Player.cs"))
$geometry = [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([IO.File]::ReadAllText("$PSScriptRoot\src\BazaarSkinManager.Runtime\PortraitGeometry.cs"))
$opts = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new(
    [Microsoft.CodeAnalysis.OutputKind]::ConsoleApplication
).WithOptimizationLevel([Microsoft.CodeAnalysis.OptimizationLevel]::Release).WithDeterministic($true)
$job = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create('SkinPreview',[Microsoft.CodeAnalysis.SyntaxTree[]]@($tree,$geometry),$refs,$opts)
$output = New-Item -ItemType Directory -Path "$PSScriptRoot\dist\preview" -Force
$stream = [IO.MemoryStream]::new()
try {
    $result = $job.Emit($stream)
    if (!$result.Success) {
        $result.Diagnostics | Where-Object Severity -eq 'Error' | ForEach-Object ToString
        throw 'Preview build failed'
    }
    [IO.File]::WriteAllBytes((Join-Path $output 'SkinPreview.dll'), $stream.ToArray())
} finally { $stream.Dispose() }
@{runtimeOptions=@{tfm='net6.0';framework=@{name='Microsoft.NETCore.App';version='6.0.0'}}} |
    ConvertTo-Json -Depth 4 | Set-Content (Join-Path $output 'SkinPreview.runtimeconfig.json') -Encoding utf8
(Get-FileHash -LiteralPath $spine).Hash.ToLowerInvariant() | Set-Content (Join-Path $output 'spine.sha256') -Encoding ascii

