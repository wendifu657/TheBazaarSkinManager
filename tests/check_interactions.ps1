param([Parameter(Mandatory)][string]$GameRoot)
$ErrorActionPreference = 'Stop'
$game = $GameRoot
$managed = Join-Path $game 'TheBazaar_Data/Managed'
Add-Type -Path (Join-Path $game 'BepInEx/core/Mono.Cecil.dll')
$module = [Mono.Cecil.ModuleDefinition]::ReadModule((Join-Path $managed 'TheBazaarRuntime.dll'))
foreach ($entry in @(
    @('EndBattleDialog', 'SetActiveBanner', 'Animator,String'),
    @('VOPlayer', 'PlayVOInternal', 'Boolean,AudioHookType,ValueTuple`2[],Boolean'),
    @('BoardVFXController', 'OnCombatantDied', 'CombatSimEventCombatantDied'),
    @('TheBazaar.SoundEventListener', 'OnCombatStart', ''),
    @('TheBazaar.SoundEventListener', 'RunStartFatesVisitedCheck', ''),
    @('TheBazaar.SoundPrestigeFXHandler', 'PlayFatesPreAppear', 'GameObject'),
    @('TheBazaar.SoundPortraitHandler', 'PlayMultiClickVO', 'ESections')
)) {
    $type = $module.GetType($entry[0])
    $found = @($type.Methods.Where({$_.Name -eq $entry[1]}))
    if ($found.Count -ne 1 -or ($found[0].Parameters.ParameterType.Name -join ',') -ne $entry[2]) {
        throw "Unexpected game event $entry"
    }
}
$shared = [Mono.Cecil.ModuleDefinition]::ReadModule((Join-Path $managed 'BazaarGameShared.dll'))
$death = $shared.GetType('BazaarGameShared.Infra.Messages.CombatSimEvents.CombatSimEventCombatantDied')
if ('CombatantId' -notin $death.Properties.Name) { throw 'Missing combatant id' }
foreach ($file in @('UnityEngine.CoreModule.dll','UnityEngine.dll','spine-csharp.dll')) {
    [Reflection.Assembly]::LoadFrom((Join-Path $managed $file)) | Out-Null
}
[Reflection.Assembly]::LoadFrom((Join-Path $game 'BepInEx/core/BepInEx.dll')) | Out-Null
$runtime = [Reflection.Assembly]::LoadFrom((Join-Path $PSScriptRoot '../dist/runtime/BazaarSkinManager.Runtime.dll'))
$ns = 'BazaarSkinManager.TheBazaar'
$cue = $runtime.GetType("$ns.PortraitCue", $true)
$player = $runtime.GetType("$ns.PortraitPlayback", $true)
$events = $runtime.GetType("$ns.PortraitEvents", $true)
$spec = $runtime.GetType("$ns.LivePortraitSpec", $true)
$flags = [Reflection.BindingFlags]'NonPublic,Instance'
$static = [Reflection.BindingFlags]'NonPublic,Static'
$battle = $events.GetMethod('BeginCombat', $static)
$result = $events.GetMethod('Result', $static)
foreach ($side in @('Player','Opponent')) {
    $battle.Invoke($null, @())
    if ($result.Invoke($null, @('Unknown', $null, $null))) { throw 'Unknown result' }
    $pair = @($side, $null, $null)
    if (!$result.Invoke($null, $pair)) { throw 'Missing result' }
    $want = if ($side -eq 'Player') { 'Defeat Victory' } else { 'Victory Defeat' }
    if (($pair[1..2] -join ' ') -ne $want) { throw 'Wrong side' }
    if ($result.Invoke($null, $pair)) { throw 'Repeated result' }
}
$clickSide = $events.GetMethod('ClickSide', $static)
foreach ($section in 0,1,2) {
    if ($clickSide.Invoke($null, @($section)) -ne [int]($section -eq 0)) { throw 'Wrong portrait side' }
}
$queueResult = $events.GetMethod('Schedule', $static)
$ready = $events.GetMethod('Ready', $static)
$battle.Invoke($null, @())
$queueResult.Invoke($null, @('Opponent', 1.0, $false))
if ($ready.Invoke($null, @(1.99)) -or !$ready.Invoke($null, @(2.0))) { throw 'Result fallback delay' }
$battle.Invoke($null, @())
if ($ready.Invoke($null, @(2.1))) { throw 'Stale pending result' }
$queueResult.Invoke($null, @('Player', 3.0, $true))
$queueResult.Invoke($null, @('Opponent', 3.0, $true))
if (!$ready.Invoke($null, @(3.0)) -or $events.GetField('localCue', $static).GetValue($null).ToString() -ne 'Defeat') { throw 'Banner trigger' }
if ($ready.Invoke($null, @(7.1))) { throw 'Hidden portrait result expired too late' }
$run = $events.GetMethod('BeginRun', $static)
$queue = $events.GetMethod('QueueLastLife', $static)
$resume = $events.GetMethod('ResumeLastLife', $static)
$pending = $events.GetField('pendingUntil', $static)
foreach ($attempt in 1..2) {
    $run.Invoke($null, @())
    if (!$queue.Invoke($null, @(10.0))) { throw 'Missing last life' }
    $resume.Invoke($null, @(11.0))
    if ($pending.GetValue($null) -ne 22) { throw 'Lost last life while hidden' }
    if ($attempt -eq 1) { $resume.Invoke($null, @(22.0)) } else { $battle.Invoke($null, @()) }
    if ($pending.GetValue($null) -ne 0) { throw 'Stale last life' }
    $battle.Invoke($null, @())
    if ($queue.Invoke($null, @(30.0))) { throw 'Last life repeated in same run' }
}
$data = [Spine.SkeletonData]::new()
$config = [Activator]::CreateInstance($spec, $true)
foreach ($key in @('Action','Click','LastLife','Victory','Defeat')) {
    $config.$key = $key
    $data.Animations.Add([Spine.Animation]::new($key, [Spine.ExposedList[Spine.Timeline]]::new(), 0.5))
}
$state = [Spine.AnimationState]::new([Spine.AnimationStateData]::new($data))
$rig = [Spine.Skeleton]::new($data)
$playback = $player.GetConstructors($flags)[0].Invoke(@($state,$config))
function Test-PortraitAction([string]$name, [double]$now, [bool]$want) {
    $ok = $player.GetMethod('Play',$flags).Invoke($playback, @([Enum]::Parse($cue,$name),$now))
    if ($ok -ne $want) { throw "Playback rejected or repeated $name $now" }
    if ($ok -and ($state.GetCurrent(0).Animation.Name -ne $name -or $state.GetCurrent(0).Loop)) {
        throw 'Expected one shot'
    }
}
function Assert-ReturnedToIdle {
    for ($i=0; $i -lt 30; $i++) {
        $state.Update(0.033)
        $state.Apply($rig) | Out-Null
    }
    if (!$state.GetCurrent(0).Loop -or $state.GetCurrent(0).Animation.Name -ne 'Action') {
        throw 'Idle failed to resume'
    }
}
Test-PortraitAction Click 0 $true
Assert-ReturnedToIdle
Test-PortraitAction Click 1.99 $false
Test-PortraitAction Click 2 $true
Test-PortraitAction Victory 2.1 $true
Test-PortraitAction Click 5 $false
Assert-ReturnedToIdle
Test-PortraitAction Defeat 6 $true
Test-PortraitAction LastLife 6.1 $true
Assert-ReturnedToIdle
$config.Click = ''
$config.Victory = 'missing'
Test-PortraitAction Click 9 $false
Test-PortraitAction Victory 10 $false
Assert-ReturnedToIdle
'Portrait hook signatures, PvE/PvP result routing, last life deduplication, cooldown, priority, missing clips and Spine idle recovery passed.'

