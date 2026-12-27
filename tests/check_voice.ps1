param([Parameter(Mandatory)][string]$GameRoot)
$ErrorActionPreference = 'Stop'
$game = $GameRoot
$managed = Join-Path $game 'TheBazaar_Data/Managed'
foreach ($file in @('UnityEngine.CoreModule.dll', 'UnityEngine.AudioModule.dll')) {
    [Reflection.Assembly]::LoadFrom((Join-Path $managed $file)) | Out-Null
}
foreach ($file in @('BepInEx.dll', '0Harmony.dll', 'Mono.Cecil.dll')) {
    [Reflection.Assembly]::LoadFrom((Join-Path $game "BepInEx/core/$file")) | Out-Null
}
$runtime = [Reflection.Assembly]::LoadFrom((Join-Path $PSScriptRoot '../dist/runtime/BazaarSkinManager.Runtime.dll'))
if ($runtime.GetName().Version.ToString() -ne '2.0.0.0') {
    throw 'Unexpected runtime version.'
}
$types = 'BazaarSkinManager.TheBazaar'
$packType = $runtime.GetType("$types.RuntimePack", $true)
$manifestType = $runtime.GetType("$types.ModPackManifest", $true)
$targetType = $runtime.GetType("$types.PackTarget", $true)
$audioType = $runtime.GetType("$types.RuntimeAudioPack", $true)
$replacement = $runtime.GetType("$types.RuntimeAudioReplacement", $true)
$privateStatic = [Reflection.BindingFlags]'Static,NonPublic'
$findPack = $replacement.GetMethod('FindVoicePack', $privateStatic)

function New-TargetedPack($hero, $skin, $name, $hasAudio = $true) {
    $target = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($targetType)
    $target.Hero = $hero
    $target.Skin = $skin
    $target.SkinNameContains = $name
    $manifest = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($manifestType)
    $manifest.Target = $target
    $pack = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($packType)
    $packType.GetProperty('Manifest').SetValue($pack, $manifest)
    if ($hasAudio) {
        $audio = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($audioType)
        $packType.GetProperty('Audio').SetValue($pack, $audio)
    }
    return $pack
}

$pirate = New-TargetedPack 'Vanessa' 'Skin_VAN_01/A' 'VAN_01a'
$gold = New-TargetedPack 'Vanessa' 'Skin_VAN_15/A' 'VAN_15a'
$silent = New-TargetedPack 'Vanessa' 'Skin_VAN_15/B' 'VAN_15b' $false
$dragon = New-TargetedPack 'Hero8' 'Skin_DRA_01/A' 'DRA_01a'
$cases = @(
    @{hero='Vanessa'; name='Skin_VAN_01a_SkinData'; expected=$pirate},
    @{hero='Vanessa'; name='Skin_VAN_15a_SkinData'; expected=$gold},
    @{hero='Vanessa'; name='Skin_VAN_15/A'; expected=$gold},
    @{hero='Vanessa'; name='Skin_VAN_15b_SkinData'; expected=$null},
    @{hero='Vanessa'; name='Skin_VAN_16a_SkinData'; expected=$null},
    @{hero='Vanessa'; name='Skin_VAN_15ab_SkinData'; expected=$null},
    @{hero='Vanessa'; name=$null; expected=$null},
    @{hero='Karnok'; name='Skin_VAN_15a_SkinData'; expected=$null},
    @{hero='Hero8'; name='Skin_DRA_01a_SkinData'; expected=$dragon}
)
$orders = @(
    ,@($pirate, $gold, $silent, $dragon)
    ,@($dragon, $gold, $silent, $pirate)
)
foreach ($order in $orders) {
    $packs = [Array]::CreateInstance($packType, $order.Length)
    for ($i = 0; $i -lt $order.Length; $i++) {
        $packs.SetValue($order[$i], $i)
    }
    foreach ($case in $cases) {
        $resolved = $findPack.Invoke($null, @($packs, $case.hero, $case.name))
        if (![object]::ReferenceEquals($resolved, $case.expected)) {
            throw "Unexpected voice pack for $($case.hero) $($case.name)."
        }
    }
}

$actual = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'TheBazaarRuntime.dll'))
$playerType = $actual.GetType('VOPlayer',$true)
$flags = [Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$late = $playerType.GetField('LateCardAudioLoad',$flags)
$silent = $playerType.GetField('IsSilentEncounter',$flags)
if ($late.IsStatic -or $late.FieldType -ne [bool]) { throw 'Unexpected VOPlayer layout.' }
$guard = $replacement.GetMethod('NeedsNativeCardAudio',$privateStatic)
$cache = $replacement.GetField('_lateCardAudioLoad',$privateStatic)
$cache.SetValue($null,$late)
$player = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($playerType)
$other = [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($playerType)
$count = 0
foreach ($loading in @($false,$true)) {
    $late.SetValue($player,$loading)
    foreach ($quiet in @($false,$true)) {
        $silent.SetValue($player,$quiet)
        foreach ($hero in @($false,$true)) {
            foreach ($hook in @(0,3,8,9,10,16)) {
                $expected = !$hero -and $hook -ne 16 -and ($loading -or $quiet)
                $guarded = $guard.Invoke($null,@($player,$hero,$hook))
                if ($guarded -ne $expected) {throw "Unexpected guard for $loading $quiet $hero $hook"}
                $count++
            }
        }
    }
}
if ($guard.Invoke($null,@($other,$false,3))) {throw 'VOPlayer state leaked across instances.'}
$cache.SetValue($null,$null)
if (!$guard.Invoke($null,@($other,$true,9))) {throw 'Failed to preserve native audio on unknown layout.'}
Write-Output "18 pack selection cases and $count VOPlayer checks passed. Instance isolation and unknown layout fallback passed."

$routeType=$runtime.GetType("$types.LoadedAudioRoute",$true)
$selectorType=$runtime.GetType("$types.AudioSelector",$true)
$selectorList=[System.Collections.Generic.List[object]].GetGenericTypeDefinition().MakeGenericType($selectorType)
$binding=[Reflection.BindingFlags]'Instance,Public,NonPublic'
$routeKey=$audioType.GetMethod('RouteKey',$privateStatic)
$lookup=$audioType.GetMethod('TryRoute',$binding)
$tableField=$audioType.GetField('_routes',$binding)
function New-Labels($labels) {
    $list=[Activator]::CreateInstance($selectorList)
    foreach($entry in $labels) {
        $sel=[Activator]::CreateInstance($selectorType)
        $sel.Parameter=$entry.parameter
        $sel.Label=$entry.label
        $list.Add($sel)
    }
    return ,$list
}
function Assert-VoiceRoute($guid,$labels,$expected) {
    $values=[object[]]@($guid,(New-Labels $labels),$null)
    $hit=$lookup.Invoke($audio,$values)
    if ($hit -ne [bool]$expected) {throw "Unexpected match for $guid $expected"}
    if ($hit -and $routeType.GetField('LogicalSlot',$binding).GetValue($values[2]) -ne $expected) {throw "Wrong slot $expected"}
    $script:checks++
}
$checks=0
$state=Get-Content -Raw (Join-Path $env:BAZAAR_V2_HOME 'data-v2/live/installation.json') | ConvertFrom-Json
if (!$state.release) { throw 'This test needs a deployed set of voice packs.' }
$mods=Join-Path $env:BAZAAR_V2_HOME "data-v2/live/releases/$($state.release)/mods"
$install=@{packs=@(Get-ChildItem -LiteralPath $mods -Directory | Where-Object {Test-Path (Join-Path $_.FullName 'audio-manifest.json')} | ForEach-Object { @{path=$_.FullName} })}
$boundary=$replacement.GetMethod('FindPlayVo',$privateStatic).Invoke($null,@($playerType))
if ($boundary.Name -ne 'PlayVOInternal' -or $boundary.GetParameters().Length -ne 4){ throw 'Missing delayed playback boundary.' }
$select=$replacement.GetMethod('PackForAudioObject',$privateStatic)
$board=$replacement.GetField('_boardPack',$privateStatic)
$replacement.GetField('_boardObserved',$privateStatic).SetValue($null,$true)
foreach ($selection in @($pirate,$gold,$dragon,$null)) {
    $board.SetValue($null,$selection)
    foreach ($name in @('VanessaAudioSO','TheDragonsAudioSO','KarnokAudioSO')) {
        $expected=$null
        if ($name -eq 'VanessaAudioSO' -and ($selection -eq $pirate -or $selection -eq $gold)) {$expected=$selection}
        if ($name -eq 'TheDragonsAudioSO' -and $selection -eq $dragon) {$expected=$selection}
        if (![object]::ReferenceEquals($expected,$select.Invoke($null,@($name)))) {throw "Wrong local pack for $name"}
    }
}
Write-Output '12 board checks and PlayVOInternal selection passed.'
$matchOpponent=$replacement.GetMethod('MatchOpponent',$privateStatic)
foreach ($case in @(
    @{p=$gold;h='Vanessa';a='VanessaAudioSO';want=$gold},
    @{p=$pirate;h='Vanessa';a='VanessaAudioSO';want=$pirate},
    @{p=$dragon;h='Hero8';a='TheDragonsAudioSO';want=$dragon},
    @{p=$gold;h='Vanessa';a='MakAudioSO';want=$null},
    @{p=$gold;h='Mak';a='VanessaAudioSO';want=$null},
    @{p=$gold;h='Vanessa';a='VanessaMerchantAudioSO';want=$null},
    @{p=$null;h='Vanessa';a='VanessaAudioSO';want=$null}
)) {
    if (![object]::ReferenceEquals($case.want,$matchOpponent.Invoke($null,@($case.p,$case.h,$case.a)))) {throw 'Wrong opponent speaker'}
}
$ownership=$runtime.GetType("$types.VisualOwnership",$true)
$factory=$ownership.GetMethod('IsOpponentFactory',$privateStatic)
$accept=$ownership.GetMethod('CanReplacePortrait',$flags)
$role=$accept.GetParameters()[0].ParameterType
foreach($name in 'Unknown','Local','Opponent','Preview','Diagnostic'){
    $want=$name -in 'Local','Opponent','Diagnostic'
    if($accept.Invoke($null,@([Enum]::Parse($role,$name))) -ne $want){throw "Wrong portrait owner $name"}
}
$module=[Mono.Cecil.ModuleDefinition]::ReadModule((Join-Path $managed 'TheBazaarRuntime.dll'))
try {
    $stateMachine=$module.GetType('EncounterController').NestedTypes | Where-Object Name -like '<CreateOpponentSkinData>*' | Select-Object -First 1
    if(!$stateMachine -or !$factory.Invoke($null,@($stateMachine.FullName.Replace('/','+')))){throw 'Opponent factory no longer detected'}
    if($factory.Invoke($null,@('BoardBuilder+<LoadHeroPortraitAsync>d__22'))){throw 'Local became opponent'}
    if(!$factory.Invoke($null,@('EncounterController+<<Setup>g__CreateOpponentSkinData|2>d'))){throw 'Legacy factory missing'}
    $setup=$module.GetType('SearchOpponentTransition').Methods | Where-Object { $_.Name -eq 'SetupPlayer' -and $_.Parameters[1].ParameterType.Name -eq 'SimPvpOpponent' }
    if(!$setup -or $setup.ReturnType.Name -ne 'Task' -or $setup.Parameters[0].ParameterType.Name -ne 'HeroViewTransition'){throw 'Missing player setup'}
    if(!($module.GetType('HeroViewTransition').Fields.Name -contains '_selectedHero') -or !($module.GetType('HeroSelectDisplay').Fields.Name -contains '_loadedAsset')){throw 'Missing resolved display skin'}
    $hooks=$module.GetType('CardAudio').NestedTypes | Where-Object Name -eq 'AudioHookType'
    $slots=@{'OnIdle'=3;'OnMultiClick'=4;'OnLastLife'=5;'OnNoBuyGold'=6;'OnNoBuySpace'=7;'OnPvEVictoryDefeat'=8;'OnPvPIntro'=9;'OnPvPVictoryDefeat'=10;'OnRunVictoryDefeat'=11;'OnLevelUp'=12;'OnUpgrade'=13;'OnCritDamage'=18}
    foreach($name in $slots.Keys){
        if(($hooks.Fields | Where-Object Name -eq $name).Constant -ne $slots[$name]){throw "Changed game hook $name"}
    }
}finally{$module.Dispose()}
Write-Output 'Verified actor isolation, both portrait factories, current game hook IDs and intro fields.'
$fallback=$audioType.GetMethod('TryHeroHook',$binding)
$hookNumbers=@{'Idle'=3;'MultiClick'=4;'Last_Life'=5;'No_Buy_Gold'=6;'No_Buy_Space'=7;'PvE_VictoryDefeat'=8;'PvP_Intro'=9;'PvP_VictoryDefeat'=10;'Run_VictoryDefeat'=11;'Level_Up'=12;'Upgrade'=13;'Hit_React'=18}
$hookChecks=0
foreach($pack in $install.packs) {
    $audio=[Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($audioType)
    $table=[Activator]::CreateInstance($tableField.FieldType)
    $tableField.SetValue($audio,$table)
    $routes=(Get-Content -Raw (Join-Path $pack.path 'audio-manifest.json') | ConvertFrom-Json).routes
    foreach($r in $routes) {
        $row=[Activator]::CreateInstance($routeType)
        $routeType.GetField('LogicalSlot',$binding).SetValue($row,$r.logical_slot)
        $routeType.GetField('Category',$binding).SetValue($row,$r.category)
        $key=$routeKey.Invoke($null,@($r.event_guid,(New-Labels $r.selectors)))
        $table.Add($key,$row)
        Assert-VoiceRoute $r.event_guid $r.selectors $r.logical_slot
    }
    foreach($entry in ($routes | Where-Object category -eq 'hero_voice')){
        $slotName=$entry.logical_slot
        $hookNumber=$hookNumbers[$slotName.Split('.')[0]]
        if($null -eq $hookNumber){continue}
        $values=[object[]]@($hookNumber,(New-Labels $entry.selectors),$null)
        if(!$fallback.Invoke($audio,$values) -or $routeType.GetField('LogicalSlot',$binding).GetValue($values[2]) -ne $slotName){throw "Missed hook $slotName"}
        $hookChecks++
    }
    foreach($id in @(2,14,15,17,99)){
        $values=[object[]]@($id,(New-Labels @()),$null)
        if($fallback.Invoke($audio,$values)){throw "Unrelated hook $id"}
    }
    # Creator projects may intentionally replace a subset of voice events.
    # All omitted slots must fall through to the original game voice.
    $intro=($routes | Where-Object logical_slot -Like 'PvP_Intro.*' | Select-Object -First 1).event_guid
    $ending=($routes | Where-Object logical_slot -Like 'Run_VictoryDefeat.*' | Select-Object -First 1).event_guid
    if (!$intro) { $intro = [guid]::NewGuid().ToString() }
    if (!$ending) { $ending = [guid]::NewGuid().ToString() }
    foreach ($side in @('Left','Right')) {
        $pan=@{parameter='VO_Hero_PvPIntro_Pan';label=$side}
        foreach($hero in @('Dooley','Mak','Vanessa','Karnok','Stelle','Hero8','Pygmalien','Jules')) {
            $opponent=@{parameter='VO_Hero_PvPIntro_Opponent';label=$hero}
            $slot = "PvP_Intro.$side"
            if ($routes.logical_slot -notcontains $slot) { $slot = $null }
            Assert-VoiceRoute $intro @($pan,$opponent) $slot
            Assert-VoiceRoute $intro @($opponent,$pan) $slot
        }
    }
    $tiers=@{Low='Defeat';Medium='Victory';High='Victory';Perfect='Perfect'}
    foreach($tier in $tiers.Keys) {
        $slot = "Run_VictoryDefeat.$($tiers[$tier])"
        if ($routes.logical_slot -notcontains $slot) { $slot = $null }
        Assert-VoiceRoute $ending @(@{parameter='VO_Hero_EndOfRunTier';label=$tier}) $slot
    }
    Assert-VoiceRoute $ending @(@{parameter='VO_Hero_EndOfRunTier';label='Unrecognized'}) $null
    Assert-VoiceRoute $ending @($pan,$opponent) $null
    Assert-VoiceRoute $intro @($pan,@{parameter='wrong';label='Mak'}) $null
    $special=[Activator]::CreateInstance($routeType)
    $routeType.GetField('LogicalSlot',$binding).SetValue($special,'Exact')
    $key=$routeKey.Invoke($null,@($intro,(New-Labels @($pan,$opponent))))
    $table.Add($key,$special)
    Assert-VoiceRoute $intro @($pan,$opponent) 'Exact'
}
Write-Output "$checks audio routes checked against $($install.packs.Count) installed packs."


Write-Output "$hookChecks logical hero fallback routes tested."
