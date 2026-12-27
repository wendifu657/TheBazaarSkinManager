param(
    [Parameter(Mandatory)][string]$SourceRoot,
    [Parameter(Mandatory)][string]$GameRoot,
    [Parameter(Mandatory)][string]$OutputDll
)

$ErrorActionPreference = 'Stop'
Add-Type -Path (Join-Path $PSHOME 'Microsoft.CodeAnalysis.dll')
Add-Type -Path (Join-Path $PSHOME 'Microsoft.CodeAnalysis.CSharp.dll')
$bazaarManaged = Join-Path $GameRoot 'TheBazaar_Data\Managed'
$bazaarBepInEx = Join-Path $GameRoot 'BepInEx\core'
$bazaarReferenceNames = @(
    'mscorlib.dll', 'netstandard.dll', 'System.dll', 'System.Core.dll',
    'System.Runtime.Serialization.dll', 'System.Xml.dll',
    'UnityEngine.dll', 'UnityEngine.CoreModule.dll', 'UnityEngine.AudioModule.dll',
    'UnityEngine.ImageConversionModule.dll', 'UnityEngine.UIModule.dll', 'UnityEngine.UI.dll',
    'FMODUnity.dll', 'spine-unity.dll', 'spine-csharp.dll'
)
$bazaarReferencePaths = @($bazaarReferenceNames | ForEach-Object { Join-Path $bazaarManaged $_ })
$bazaarReferencePaths += @('BepInEx.dll', '0Harmony.dll') | ForEach-Object { Join-Path $bazaarBepInEx $_ }
$bazaarRefs = [System.Collections.Generic.List[Microsoft.CodeAnalysis.MetadataReference]]::new()
foreach ($bazaarReference in $bazaarReferencePaths) {
    $bazaarRefs.Add([Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile($bazaarReference))
}

$bazaarParse = [Microsoft.CodeAnalysis.CSharp.CSharpParseOptions]::Default.WithLanguageVersion(
    [Microsoft.CodeAnalysis.CSharp.LanguageVersion]::CSharp7_3
)
$bazaarTrees = [System.Collections.Generic.List[Microsoft.CodeAnalysis.SyntaxTree]]::new()
$bazaarFiles = Get-ChildItem -LiteralPath (Join-Path $SourceRoot 'src\BazaarSkinManager.Runtime') -Filter '*.cs' -File | Sort-Object Name
foreach ($bazaarFile in $bazaarFiles) {
    $bazaarTrees.Add([Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText(
        [IO.File]::ReadAllText($bazaarFile.FullName),
        $bazaarParse,
        $bazaarFile.Name,
        [Text.Encoding]::UTF8,
        [Threading.CancellationToken]::None
    ))
}
$bazaarOptions = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new(
    [Microsoft.CodeAnalysis.OutputKind]::DynamicallyLinkedLibrary
).WithOptimizationLevel([Microsoft.CodeAnalysis.OptimizationLevel]::Release).WithDeterministic($true)
$bazaarCompilation = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create(
    'BazaarSkinManager.Runtime', $bazaarTrees, $bazaarRefs, $bazaarOptions
)
$bazaarStream = [IO.MemoryStream]::new()
try {
    $bazaarEmit = $bazaarCompilation.Emit($bazaarStream)
    if (-not $bazaarEmit.Success) {
        $bazaarEmit.Diagnostics | Where-Object Severity -EQ 'Error' | ForEach-Object ToString
        throw 'Runtime compilation failed.'
    }
    [IO.File]::WriteAllBytes($OutputDll, $bazaarStream.ToArray())
} finally {
    $bazaarStream.Dispose()
}
Get-Item -LiteralPath $OutputDll | Select-Object Name,Length
