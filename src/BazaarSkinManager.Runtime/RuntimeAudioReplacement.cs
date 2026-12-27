using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using System.Threading.Tasks;
using HarmonyLib;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace BazaarSkinManager.TheBazaar
{
    internal static class RuntimeAudioReplacement
    {
        private static readonly bool ForceLocalPvpResultVoiceForValidation =
            false;

        private static AudioSource _source;
        private static AudioListener _voiceListener;
        private static float[] _outputProbe;
        private static bool _outputConfirmed;
        private static object _voiceOwner;
        private static bool _voicePlayback;
        private static float _currentPackGain;
        private static MethodInfo _getSoundManager;
        private static PropertyInfo _currentAppState;
        private static MethodInfo _isReplayActive;
        private static PropertyInfo _currentRunState;
        private static MethodInfo _getPreferencesData;
        private static PropertyInfo _volumeMaster;
        private static PropertyInfo _volumeVoiceover;
        private static bool _volumeReadFailureReported;
        private static bool _installed;
        private static FieldInfo _lateCardAudioLoad;
        private static PvpResultVoiceSide _pvpResultVoiceSide;
        private static readonly System.Random PvpVoiceRandom =
            new System.Random();
        private static readonly object PvpVoiceRandomLock = new object();
        private static readonly HashSet<string> ReportedRoutes =
            new HashSet<string>(StringComparer.Ordinal);
        private static readonly Lazy<Type> CollectionType =
            new Lazy<Type>(() => RequireType("TheBazaar.CollectionManager"));
        private static readonly Lazy<MethodInfo> EquippedItem =
            new Lazy<MethodInfo>(() => CollectionType.Value.GetMethod(
                "EquippedLoadoutItem", BindingFlags.Static | BindingFlags.NonPublic |
                BindingFlags.Public));
        private static readonly Lazy<object> HeroSkins = new Lazy<object>(() =>
            Enum.Parse(EquippedItem.Value.GetParameters()[1].ParameterType, "HeroSkins"));
        private static readonly Lazy<MethodInfo> GetEquippedHeroSkinSaleItem =
            new Lazy<MethodInfo>(() => AccessTools.Method(
                CollectionType.Value, "GetEquippedHeroSkinSaleItem"));
        private static readonly Lazy<MethodInfo> GetCollectionManager =
            new Lazy<MethodInfo>(() => AccessTools.Method(
                AccessTools.TypeByName("TheBazaar.AppFramework.Services"),
                "Get",
                Type.EmptyTypes,
                new[] { CollectionType.Value }));
        private static readonly Lazy<MethodInfo> GetHeroLoadout =
            new Lazy<MethodInfo>(() => AccessTools.Method(
                GetEquippedHeroSkinSaleItem.Value.DeclaringType, "GetHeroLoadout",
                new[] { GetEquippedHeroSkinSaleItem.Value.GetParameters()[0].ParameterType }));
        private static readonly Lazy<MethodInfo> GetDefaultHeroSkin =
            new Lazy<MethodInfo>(() => AccessTools.Method(
                CollectionType.Value, "GetDefaultHeroSkin"));
        private static readonly Lazy<PropertyInfo> SelectedHero = new Lazy<PropertyInfo>(
            () => RequireType("TheBazaar.Data").GetProperty("SelectedHero",
                BindingFlags.Public | BindingFlags.Static));
        private static object _cachedSkinList;
        private static Guid _cachedSkinId;
        private static UnityEngine.Object _cachedSkinAsset;
        private static bool _equippedSkinReadFailureReported;
        private static PropertyInfo _currentOpponent;
        private static object _opponent;
        private static object _opponentView;
        private static Task _opponentSetup;
        private static RuntimePack _opponentPack;

        // SetupPlayer's SimPvpOpponent overload finishes before PvpTransitionBegan.
        // Keep the resolved display, never ask the local loadout for the enemy's skin.
        internal static void InstallOpponent(Harmony harmony)
        {
            if (!HasAnyAudioPack()) return;
            _currentOpponent = AccessTools.Property(RequireType("TheBazaar.Data"), "SimPvpOpponent");
            if (_currentOpponent == null) throw new MissingMemberException("Data.SimPvpOpponent");
            var transition = RequireType("SearchOpponentTransition");
            foreach (var method in AccessTools.GetDeclaredMethods(transition))
            {
                if (method.Name != "SetupPlayer" || method.ReturnType != typeof(Task)) continue;
                var args = method.GetParameters();
                if (args.Length < 2 || args[0].ParameterType.Name != "HeroViewTransition" ||
                    args[1].ParameterType.Name != "SimPvpOpponent") continue;
                harmony.Patch(method, postfix: new HarmonyMethod(typeof(RuntimeAudioReplacement),
                    nameof(ObserveOpponentSetup)));
                Plugin.Log.LogInfo("Voice opponent transition hook ready.");
                return;
            }
            throw new MissingMethodException("SearchOpponentTransition.SetupPlayer(SimPvpOpponent)");
        }

        private static void ObserveOpponentSetup(object __0, object __1, Task __result)
        {
            _opponent = __1;
            _opponentView = __0;
            _opponentSetup = __result;
            _opponentPack = null;
            _pvpResultVoiceSide = PvpResultVoiceSide.None;
        }

        internal static void OpponentBoardSkin(RuntimePack pack)
        {
            if (_currentOpponent == null) return;
            try
            {
                var current = _currentOpponent.GetValue(null, null);
                if (!ReferenceEquals(_opponent, current))
                    ObserveOpponentSetup(null, current, null);
                _opponentPack = pack;
                _opponentSetup = null;
                _opponentView = null;
                Plugin.Log.LogInfo("Voice opponent board " + (pack?.Manifest.Id ?? "unbound"));
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Opponent voice lookup skipped: " + e.Message);
            }
        }

        private static RuntimePack OpponentForAudio(string audioName)
        {
            object current = _currentOpponent?.GetValue(null, null);
            if (current == null || !ReferenceEquals(current, _opponent)) return null;
            if (_opponentSetup != null && _opponentSetup.Status == TaskStatus.RanToCompletion)
            {
                var display = ReadMember(_opponentView, "_selectedHero");
                var asset = ReadMember(display, "_loadedAsset");
                _opponentPack = SkinPatchTargets.PackFor(asset);
                _opponentView = null;
                _opponentSetup = null;
                Plugin.Log.LogInfo("Voice opponent intro " + (_opponentPack?.Manifest.Id ?? "unbound"));
            }
            var hero = ReadMember(current, "Hero")?.ToString();
            return MatchOpponent(_opponentPack, hero, audioName);
        }

        internal static RuntimePack MatchOpponent(RuntimePack pack, string hero, string audioName)
        {
            const string suffix = "AudioSO";
            if (pack == null || !pack.IsTargetHero(hero) || string.IsNullOrEmpty(audioName) ||
                !audioName.EndsWith(suffix, StringComparison.OrdinalIgnoreCase)) return null;
            string speaker = audioName.Substring(0, audioName.Length - suffix.Length);
            return pack.IsTargetHero(NormalizeAudioHeroName(speaker)) ? pack : null;
        }

        private static RuntimePack _boardPack;
        private static bool _boardObserved;
        private static readonly HashSet<(int, string, string)> VoiceDecisions =
            new HashSet<(int, string, string)>();

        // Only the local board loader can establish this identity. A native
        // skin must also replace the previous match, even if it has no pack.
        internal static void LocalBoardSkin(RuntimePack pack)
        {
            if (!_boardObserved || _boardPack != pack)
                Plugin.Log.LogInfo("Voice board " + (pack == null ? "unbound" : pack.Manifest.Id));
            _boardPack = pack;
            _boardObserved = true;
        }

        private static void ForgetBoardSkin()
        {
            _boardPack = null;
            _boardObserved = false;
            ObserveOpponentSetup(null, null, null);
        }

        private static void VoiceDecision(object hook, int hookType, string reason, RuntimePack pack)
        {
            string id = pack?.Manifest?.Id ?? "unbound";
            if (VoiceDecisions.Count >= 256 || !VoiceDecisions.Add((hookType, reason, id))) return;
            Plugin.Log.LogInfo("Voice decision " + reason + " " + hook + " " + id);
        }


        private enum PvpResultVoiceSide
        {
            None,
            Opponent,
            Player
        }

        private sealed class PvpResultVoiceState
        {
            internal object CardAudio;
            internal FieldInfo NonVerbalField;
            internal bool OriginalNonVerbal;
            internal bool Changed;
            internal bool ResetChoice;
        }

        [ThreadStatic]
        private static int _characterSelectContext;

        [ThreadStatic]
        private static RuntimePack _characterSelectPack;

        [ThreadStatic]
        private static int _equipMusicContext;

        [ThreadStatic]
        private static RuntimePack _equipMusicPack;

        internal static void Initialize(GameObject host)
        {
            if (host == null || _source != null)
            {
                return;
            }
            _source = host.AddComponent<AudioSource>();
            _source.playOnAwake = false;
            _source.loop = false;
            _source.spatialBlend = 0f;
            _source.dopplerLevel = 0f;
            _source.priority = 32;
            _source.ignoreListenerPause = false;
            SceneManager.sceneLoaded += RefreshVoiceListenerOnSceneLoad;
        }

        internal static void Install(Harmony harmony)
        {
            if (_installed ||
                harmony == null ||
                !HasAnyAudioPack())
            {
                return;
            }

            try
            {
                Type voPlayer = RequireType("VOPlayer");
                _lateCardAudioLoad = voPlayer.GetField("LateCardAudioLoad",
                    BindingFlags.Instance | BindingFlags.Static |
                    BindingFlags.Public | BindingFlags.NonPublic);
                MethodInfo playVo = FindPlayVo(voPlayer);
                MethodInfo state = AccessTools.Method(
                    voPlayer,
                    "GetVOPlaybackState");
                Type menu = RequireType("TheBazaar.SoundMenuHandler");
                MethodInfo setHero = AccessTools.Method(menu, "SetHero");
                MethodInfo equip = AccessTools.Method(
                    menu,
                    "PlayEquipCollectionsVO");
                Type sfxPlayer = RequireType("SFXPlayer");
                MethodInfo playSfx = FindPlayOneShot(sfxPlayer);
                Type soundEventListener =
                    RequireType("TheBazaar.SoundEventListener");
                MethodInfo finishCombat = AccessTools.Method(
                    soundEventListener,
                    "OnFinishCombat");
                Type soundManager = RequireType("SoundManager");
                MethodInfo setVolume = FindSetVolume(soundManager);
                BindGameVoiceVolume();
                if (playVo == null ||
                    state == null ||
                    setHero == null ||
                    equip == null ||
                    playSfx == null ||
                    finishCombat == null ||
                    setVolume == null)
                {
                    throw new MissingMethodException(
                        "One or more exact audio interception methods are absent.");
                }
                BindCombatVoice(soundManager);

                harmony.Patch(
                    playVo,
                    prefix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(ReplacePlayVo)));
                harmony.Patch(
                    state,
                    postfix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(ReportExternalVoState)));
                harmony.Patch(
                    setHero,
                    prefix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(BeginCharacterSelect)),
                    postfix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(EndCharacterSelect)),
                    finalizer: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(FinalizeCharacterSelect)));
                harmony.Patch(
                    equip,
                    prefix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(BeginEquipMusic)),
                    postfix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(EndEquipMusic)),
                    finalizer: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(FinalizeEquipMusic)));
                harmony.Patch(
                    playSfx,
                    prefix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(ReplaceMenuSfx)));
                harmony.Patch(
                    finishCombat,
                    prefix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(BeginExperimentalPvpResultVoice)),
                    postfix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(EndExperimentalPvpResultVoice)),
                    finalizer: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(FinalizeExperimentalPvpResultVoice)));
                harmony.Patch(
                    setVolume,
                    postfix: new HarmonyMethod(
                        typeof(RuntimeAudioReplacement),
                        nameof(RefreshExternalVoiceVolume)));
                _installed = true;
                Plugin.Log.LogInfo("Voice entry " + playVo.Name);
                Plugin.Log.LogInfo(
                    "External voice replacement enabled for exact per-hero, " +
                    "merchant, and menu routes; playback follows the game's " +
                    "Master and Voiceover volume controls.");
            }
            catch (Exception exception)
            {
                Plugin.Log.LogWarning(
                    "Audio replacement hooks were not installed; original " +
                    "FMOD playback remains active: " + exception);
            }
        }

        internal static void Remove()
        {
            SceneManager.sceneLoaded -= RefreshVoiceListenerOnSceneLoad;
            if (_voiceListener != null)
            {
                _voiceListener.enabled = false;
                UnityEngine.Object.Destroy(_voiceListener);
            }
            if (_source != null)
            {
                _source.Stop();
                UnityEngine.Object.Destroy(_source);
            }
            _source = null;
            _voiceListener = null;
            _outputProbe = null;
            _outputConfirmed = false;
            _voiceOwner = null;
            _voicePlayback = false;
            _currentPackGain = 0f;
            _getSoundManager = null;
            _currentAppState = null;
            _isReplayActive = null;
            _currentRunState = null;
            _currentOpponent = null;
            _getPreferencesData = null;
            _volumeMaster = null;
            _volumeVoiceover = null;
            _volumeReadFailureReported = false;
            _equippedSkinReadFailureReported = false;
            _installed = false;
            _pvpResultVoiceSide = PvpResultVoiceSide.None;
            ReportedRoutes.Clear();
            VoiceDecisions.Clear();
            ForgetBoardSkin();
            _characterSelectContext = 0;
            _characterSelectPack = null;
            _equipMusicContext = 0;
            _equipMusicPack = null;
        }

        private static bool ReplacePlayVo(
            object __instance,
            object[] __args)
        {
            try
            {
                if (__instance == null ||
                    __args == null ||
                    (__args.Length != 3 && __args.Length != 4) ||
                    __args[1] == null)
                {
                    return true;
                }

                bool isHero = Convert.ToBoolean(
                    __args[0],
                    CultureInfo.InvariantCulture);
                int hookType = Convert.ToInt32(
                    __args[1],
                    CultureInfo.InvariantCulture);
                if (hookType == 4 && (__args.Length == 3 || !true.Equals(__args[3])))
                    PortraitEvents.VoiceClick(isHero);
                if (isHero && __args.Length == 4 && __args[3] is bool retry && retry)
                    VoiceDecision(__args[1], hookType, "deferred", null);
                bool opponent = !isHero && (hookType == 9 ||
                    ((hookType == 10 || hookType == 17 || hookType == 18 ||
                      hookType == 3 || hookType == 4) && IsCurrentRunState("PVPCombat")));
                bool heroRoute = isHero || opponent;
                if (opponent && hookType == 10 && IsTargetHeroSelected())
                {
                    PvpResultVoiceSide side =
                        ChooseExperimentalPvpResultVoice();
                    if (side == PvpResultVoiceSide.Player)
                    {
                        // The native call at combatant death is the
                        // opponent's result line. Suppress it only when this
                        // combat chose the local player; OnFinishCombat will
                        // request the local result through the game's normal
                        // hero route.
                        return false;
                    }
                    // The chosen opponent uses its own skin, never the local merchant routes.
                }
                // Ordinary replay voice was already left to the game. Check
                // before resolving the audio pack or inspecting any routes.
                if (IsReplayActive())
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "replay", null);
                    return true;
                }
                object cardAudio = ResolveSelectedCardAudio(
                    isHero,
                    hookType);
                UnityEngine.Object unityCardAudio =
                    cardAudio as UnityEngine.Object;
                if (unityCardAudio == null)
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "no-audio-object", null);
                    return true;
                }
                RuntimePack pack = isHero
                    ? PackForAudioObject(unityCardAudio.name)
                    : opponent ? OpponentForAudio(unityCardAudio.name) : SelectedHeroPack();
                List<AudioSelector> selectors = null;
                if (isHero && SceneSpinePlayback.WantsResult(pack))
                {
                    selectors = ReadSelectors(__args[2]);
                    SceneSpinePlayback.OnResult(pack, selectors);
                }
                if (pack == null || pack.Audio == null)
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, opponent ? "opponent-no-pack" : "no-pack", pack);
                    return true;
                }

                object hook = FindHook(cardAudio, hookType);
                if (hook == null)
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "no-hook", pack);
                    return true;
                }
                object eventReference = ReadMember(hook, "EventRef");
                object guid = eventReference == null
                    ? null
                    : ReadMember(eventReference, "Guid");
                if (guid == null)
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "no-guid", pack);
                    return true;
                }

                if (selectors == null) selectors = ReadSelectors(__args[2]);
                LoadedAudioRoute route;
                if (!pack.Audio.TryRoute(CanonicalGuid(guid), selectors, out route))
                {
                    if (!heroRoute || !pack.Audio.TryHeroHook(hookType, selectors, out route))
                    {
                        if (heroRoute) VoiceDecision(__args[1], hookType, opponent ? "opponent-unmapped" : "unmapped", pack);
                        return true;
                    }
                    VoiceDecision(__args[1], hookType, "hook-fallback", pack);
                }
                if ((heroRoute && route.Category != "hero_voice") ||
                    (!heroRoute && route.Category != "merchant_voice"))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "category", pack);
                    return true;
                }

                if (NeedsNativeCardAudio(__instance, isHero, hookType))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "native", pack);
                    return true;
                }
                if (InvokeBoolean(__instance, "IsTutorialVOPlaying"))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "tutorial", pack);
                    return true;
                }
                if (!ReadBoolean(__instance, "NonTutorialVOEnabled"))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "disabled", pack);
                    return true;
                }
                if (!InvokeBoolean(
                    __instance,
                    "CanPlayByPercentage",
                    hook))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "chance", pack);
                    // The original method would return without playback after
                    // the same percentage roll.
                    return false;
                }

                if (hookType != 0 && hookType != 16)
                {
                    bool interruptible = InvokeBoolean(
                        __instance,
                        "InterruptVO");
                    if (!interruptible)
                    {
                        if (hookType == 8 ||
                            hookType == 9 ||
                            hookType == 10)
                        {
                            ForceStopCurrentVo(__instance);
                        }
                        else
                        {
                            if (heroRoute) VoiceDecision(__args[1], hookType, "busy", pack);
                            return false;
                        }
                    }
                }

                if (!Play(pack, route, __instance, true))
                {
                    if (heroRoute) VoiceDecision(__args[1], hookType, "play-failed", pack);
                    return true;
                }
                if (opponent) VoiceDecision(__args[1], hookType, "opponent-played", pack);
                ReportFirstPlayback(pack, route);
                return false;
            }
            catch (Exception exception)
            {
                Plugin.Log.LogWarning(
                    "Exact voice replacement failed before suppression; " +
                    "the original FMOD event will play: " +
                    exception.Message);
                return true;
            }
        }

        private static PvpResultVoiceSide ChooseExperimentalPvpResultVoice()
        {
            if (_pvpResultVoiceSide != PvpResultVoiceSide.None)
            {
                return _pvpResultVoiceSide;
            }

            object opponentAudio = ResolveSelectedCardAudio(false, 10);
            object nonVerbal = ReadMember(opponentAudio, "NonVerbal");
            if (opponentAudio == null || nonVerbal == null)
            {
                // Unknown runtime state must preserve the native call. The
                // experiment is never allowed to turn a bind failure into a
                // guaranteed silent result.
                _pvpResultVoiceSide = PvpResultVoiceSide.Opponent;
            }
            else if (Convert.ToBoolean(
                nonVerbal,
                CultureInfo.InvariantCulture))
            {
                _pvpResultVoiceSide = PvpResultVoiceSide.Player;
            }
            else
            {
                // The validation switch can force the local-player branch
                // without perturbing the game's RNG. Public builds keep the
                // independent 50/50 System.Random choice below.
                if (ForceLocalPvpResultVoiceForValidation)
                {
                    _pvpResultVoiceSide = PvpResultVoiceSide.Player;
                }
                else
                {
                    lock (PvpVoiceRandomLock)
                    {
                        // Do not advance UnityEngine.Random: voice selection
                        // must not perturb game/presentation RNG sequences.
                        _pvpResultVoiceSide =
                            PvpVoiceRandom.Next(0, 2) == 0
                                ? PvpResultVoiceSide.Opponent
                                : PvpResultVoiceSide.Player;
                    }
                }
            }
            Plugin.Log.LogInfo(
                "Experimental PvP result voice selected: " +
                _pvpResultVoiceSide.ToString().ToLowerInvariant() + ".");
            return _pvpResultVoiceSide;
        }

        private static void BeginExperimentalPvpResultVoice(
            object __instance,
            ref PvpResultVoiceState __state)
        {
            __state = null;
            try
            {
                string playerResult = Convert.ToString(
                    ReadMember(
                        __instance,
                        "ParameterPlayerVictoryDefeat"),
                    CultureInfo.InvariantCulture);
                if (string.IsNullOrEmpty(playerResult) ||
                    !IsCurrentRunState("PVPCombat") ||
                    !IsTargetHeroSelected())
                {
                    return;
                }

                __state = new PvpResultVoiceState
                {
                    ResetChoice = true
                };
                if (ChooseExperimentalPvpResultVoice() !=
                    PvpResultVoiceSide.Player)
                {
                    return;
                }

                object soundManager = ReadMember(
                    __instance,
                    "_soundManager");
                object cardAudioHandler = ReadMember(
                    soundManager,
                    "CardAudioHandler");
                object activeCardAudio = ReadMember(
                    cardAudioHandler,
                    "ActiveCardAudio");
                if (activeCardAudio == null)
                {
                    Plugin.Log.LogWarning(
                        "Experimental player PvP result voice could not " +
                        "bind the opponent CardAudio; native behavior was " +
                        "left unchanged.");
                    return;
                }

                FieldInfo nonVerbalField = AccessTools.Field(
                    activeCardAudio.GetType(),
                    "NonVerbal");
                if (nonVerbalField == null)
                {
                    Plugin.Log.LogWarning(
                        "Experimental player PvP result voice could not " +
                        "bind CardAudio.NonVerbal.");
                    return;
                }

                bool originalNonVerbal = Convert.ToBoolean(
                    nonVerbalField.GetValue(activeCardAudio),
                    CultureInfo.InvariantCulture);
                __state.CardAudio = activeCardAudio;
                __state.NonVerbalField = nonVerbalField;
                __state.OriginalNonVerbal = originalNonVerbal;
                __state.Changed = !originalNonVerbal;
                if (__state.Changed)
                {
                    nonVerbalField.SetValue(activeCardAudio, true);
                }
                Plugin.Log.LogInfo(
                    "Experimental local hero PvP result requested: " +
                    playerResult + ".");
            }
            catch (Exception exception)
            {
                RestoreExperimentalPvpResultVoice(__state);
                _pvpResultVoiceSide = PvpResultVoiceSide.None;
                __state = null;
                Plugin.Log.LogWarning(
                    "Experimental PvP result selection failed open: " +
                    exception.Message);
            }
        }

        private static void EndExperimentalPvpResultVoice(
            PvpResultVoiceState __state)
        {
            RestoreExperimentalPvpResultVoice(__state);
        }

        private static Exception FinalizeExperimentalPvpResultVoice(
            Exception __exception,
            PvpResultVoiceState __state)
        {
            RestoreExperimentalPvpResultVoice(__state);
            return __exception;
        }

        private static void RestoreExperimentalPvpResultVoice(
            PvpResultVoiceState state)
        {
            if (state != null &&
                state.Changed &&
                state.CardAudio != null &&
                state.NonVerbalField != null)
            {
                state.NonVerbalField.SetValue(
                    state.CardAudio,
                    state.OriginalNonVerbal);
                state.Changed = false;
            }
            if (state != null && state.ResetChoice)
            {
                _pvpResultVoiceSide = PvpResultVoiceSide.None;
                state.ResetChoice = false;
            }
        }

        private static void ReportExternalVoState(
            object __instance,
            ref FMOD.Studio.PLAYBACK_STATE __result)
        {
            if (_voicePlayback &&
                ReferenceEquals(_voiceOwner, __instance) &&
                _source != null &&
                _source.isPlaying)
            {
                __result = FMOD.Studio.PLAYBACK_STATE.PLAYING;
            }
        }

        private static void BeginCharacterSelect(
            object[] __args,
            ref bool __state)
        {
            ForgetBoardSkin();
            string hero = __args != null && __args.Length == 1
                ? Convert.ToString(
                    __args[0],
                    CultureInfo.InvariantCulture)
                : string.Empty;
            RuntimePack pack = PackForEquippedSkin(hero);
            __state = pack != null && pack.Audio != null;
            if (__state)
            {
                _characterSelectPack = pack;
                _characterSelectContext++;
            }
        }

        private static void EndCharacterSelect(bool __state)
        {
            if (__state && _characterSelectContext > 0)
            {
                _characterSelectContext--;
                if (_characterSelectContext == 0)
                {
                    _characterSelectPack = null;
                }
            }
        }

        private static Exception FinalizeCharacterSelect(
            Exception __exception,
            bool __state)
        {
            if (__exception != null)
            {
                EndCharacterSelect(__state);
            }
            return __exception;
        }

        private static void BeginEquipMusic(
            object __instance,
            ref bool __state)
        {
            object collectionManager = ReadMember(
                __instance,
                "_collectionManager");
            object hero = ReadMember(collectionManager, "_currentHero") ??
                SelectedHero.Value?.GetValue(null, null);
            RuntimePack pack = PackForEquippedSkin(
                Convert.ToString(hero, CultureInfo.InvariantCulture),
                collectionManager);
            __state = pack != null && pack.Audio != null;
            if (__state)
            {
                _equipMusicPack = pack;
                _equipMusicContext++;
            }
        }

        private static void EndEquipMusic(bool __state)
        {
            if (__state && _equipMusicContext > 0)
            {
                _equipMusicContext--;
                if (_equipMusicContext == 0)
                {
                    _equipMusicPack = null;
                }
            }
        }

        private static Exception FinalizeEquipMusic(
            Exception __exception,
            bool __state)
        {
            if (__exception != null)
            {
                EndEquipMusic(__state);
            }
            return __exception;
        }

        private static bool ReplaceMenuSfx(object[] __args)
        {
            try
            {
                if ((_characterSelectContext <= 0 &&
                    _equipMusicContext <= 0) ||
                    __args == null ||
                    __args.Length < 1 ||
                    __args[0] == null)
                {
                    return true;
                }
                object guid = ReadMember(__args[0], "Guid");
                if (guid == null)
                {
                    return true;
                }
                LoadedAudioRoute route;
                RuntimePack pack = _characterSelectContext > 0
                    ? _characterSelectPack
                    : _equipMusicPack;
                if (pack == null || pack.Audio == null ||
                    !pack.Audio.TryRoute(
                        CanonicalGuid(guid),
                        new List<AudioSelector>(),
                        out route) || route.Category != "menu_voice")
                {
                    return true;
                }
                bool contextMatches =
                    (_characterSelectContext > 0 &&
                        route.LogicalSlot == "Menu.CharacterSelect") ||
                    (_equipMusicContext > 0 &&
                        route.LogicalSlot == "Menu.EquipMusic");
                if (!contextMatches || !Play(pack, route, null, false))
                {
                    return true;
                }
                ReportFirstPlayback(pack, route);
                return false;
            }
            catch (Exception exception)
            {
                Plugin.Log.LogWarning(
                    "Menu voice replacement failed before suppression; " +
                    "the original FMOD event will play: " +
                    exception.Message);
                return true;
            }
        }

        private static bool Play(
            RuntimePack pack,
            LoadedAudioRoute route,
            object voiceOwner,
            bool voicePlayback)
        {
            if (_source == null ||
                route == null || pack == null || pack.Audio == null)
            {
                return false;
            }
            LoadedAudioVariant variant =
                pack.Audio.Choose(route);
            if (variant == null || variant.Clip == null)
            {
                return false;
            }

            _source.Stop();
            _source.clip = variant.Clip;
            float gain = pack.Audio.Gain * variant.Gain;
            if (!TryApplyGameVoiceVolume(gain))
            {
                _source.clip = null;
                return false;
            }
            _currentPackGain = gain;
            EnsureVoiceListener();
            _source.Play();
            if (!_source.isPlaying)
            {
                _source.clip = null;
                return false;
            }
            _voiceOwner = voiceOwner;
            _voicePlayback = voicePlayback;
            return true;
        }

        private static void EnsureVoiceListener()
        {
            foreach (AudioListener listener in UnityEngine.Object.FindObjectsByType<AudioListener>(
                FindObjectsInactive.Exclude, FindObjectsSortMode.None))
            {
                if (listener != _voiceListener && listener.isActiveAndEnabled)
                {
                    if (_voiceListener != null)
                    {
                        _voiceListener.enabled = false;
                    }
                    return;
                }
            }
            if (_voiceListener == null)
            {
                _voiceListener = _source.gameObject.AddComponent<AudioListener>();
                Plugin.Log.LogInfo(
                    "Added a Unity listener for external voice playback because no game listener is active.");
            }
            _voiceListener.enabled = true;
        }

        private static void RefreshVoiceListenerOnSceneLoad(Scene scene, LoadSceneMode mode)
        {
            if (_source != null && _source.isPlaying)
            {
                EnsureVoiceListener();
            }
        }

        internal static void UpdateVoiceListener()
        {
            if (_voiceListener == null || !_voiceListener.enabled)
            {
                return;
            }
            if (_source == null || !_source.isPlaying)
            {
                _voiceListener.enabled = false;
                return;
            }
            if (_outputConfirmed || _source.volume <= 0f || _source.timeSamples < 2048)
            {
                return;
            }
            if (_outputProbe == null)
            {
                _outputProbe = new float[512];
            }
            AudioListener.GetOutputData(_outputProbe, 0);
            foreach (float sample in _outputProbe)
            {
                if (Mathf.Abs(sample) <= 0.0003f)
                {
                    continue;
                }
                _outputConfirmed = true;
                _outputProbe = null;
                Plugin.Log.LogInfo(
                    "Verified external voice reached the Unity audio output at source gain " +
                    _source.volume.ToString("F3", CultureInfo.InvariantCulture) + ".");
                break;
            }
        }

        private static void BindGameVoiceVolume()
        {
            Type playerPreferences = RequireType("PlayerPreferences");
            PropertyInfo data = AccessTools.Property(
                playerPreferences,
                "Data");
            if (data == null ||
                data.GetGetMethod(true) == null ||
                !data.GetGetMethod(true).IsStatic)
            {
                throw new MissingMemberException(
                    "PlayerPreferences.Data is not an exact readable static property.");
            }

            PropertyInfo master = AccessTools.Property(
                data.PropertyType,
                "VolumeMaster");
            PropertyInfo voiceover = AccessTools.Property(
                data.PropertyType,
                "VolumeVoiceover");
            if (!IsReadableFloatProperty(master) ||
                !IsReadableFloatProperty(voiceover))
            {
                throw new MissingMemberException(
                    "The exact Master/Voiceover preference properties are absent.");
            }

            _getPreferencesData = data.GetGetMethod(true);
            _volumeMaster = master;
            _volumeVoiceover = voiceover;
        }

        private static bool IsReadableFloatProperty(PropertyInfo property)
        {
            return property != null &&
                property.PropertyType == typeof(float) &&
                property.GetGetMethod(true) != null;
        }

        private static MethodInfo FindSetVolume(Type soundManager)
        {
            foreach (MethodInfo candidate in soundManager.GetMethods(
                BindingFlags.Static |
                BindingFlags.Public |
                BindingFlags.NonPublic))
            {
                ParameterInfo[] parameters = candidate.GetParameters();
                if (candidate.Name == "SetVolume" &&
                    candidate.ReturnType == typeof(void) &&
                    parameters.Length == 2 &&
                    parameters[0].ParameterType.FullName ==
                        "SoundManager+VolumeType" &&
                    parameters[1].ParameterType == typeof(float))
                {
                    return candidate;
                }
            }
            return null;
        }

        private static void RefreshExternalVoiceVolume()
        {
            if (_source == null || !_source.isPlaying)
            {
                return;
            }
            TryApplyGameVoiceVolume(_currentPackGain);
        }

        private static bool TryApplyGameVoiceVolume(float packGain)
        {
            try
            {
                if (_source == null ||
                    _getPreferencesData == null ||
                    _volumeMaster == null ||
                    _volumeVoiceover == null)
                {
                    return false;
                }
                object preferences = _getPreferencesData.Invoke(null, null);
                if (preferences == null)
                {
                    return false;
                }
                float master = Convert.ToSingle(
                    _volumeMaster.GetValue(preferences, null),
                    CultureInfo.InvariantCulture);
                float voiceover = Convert.ToSingle(
                    _volumeVoiceover.GetValue(preferences, null),
                    CultureInfo.InvariantCulture);
                _source.volume = packGain *
                    Mathf.Clamp01(master) *
                    Mathf.Clamp01(voiceover);
                return true;
            }
            catch (Exception exception)
            {
                if (!_volumeReadFailureReported)
                {
                    _volumeReadFailureReported = true;
                    Plugin.Log.LogWarning(
                        "External voice volume could not follow the game's " +
                        "Master/Voiceover controls; new replacements will " +
                        "fail open to FMOD: " + exception.Message);
                }
                return false;
            }
        }

        private static void ReportFirstPlayback(
            RuntimePack pack, LoadedAudioRoute route)
        {
            string identity = route.Category + "/" + route.LogicalSlot;
            string packId = pack.Manifest.Id;
            lock (ReportedRoutes)
            {
                if (!ReportedRoutes.Add(packId + "|" + identity))
                {
                    return;
                }
            }
            Plugin.Log.LogInfo(
                "Confirmed first external voice playback for " +
                identity + " from " + packId +
                " (" + pack.Manifest.Target.Skin + ").");
        }

        private static MethodInfo FindPlayVo(Type voPlayer)
        {
            foreach (MethodInfo candidate in voPlayer.GetMethods(
                BindingFlags.Instance |
                BindingFlags.Public |
                BindingFlags.NonPublic))
            {
                ParameterInfo[] parameters = candidate.GetParameters();
                if (candidate.Name == "PlayVO" &&
                    parameters.Length == 3 &&
                    parameters[0].ParameterType == typeof(bool) &&
                    parameters[1].ParameterType.FullName ==
                        "CardAudio+AudioHookType" &&
                    parameters[2].ParameterType.IsArray &&
                    parameters[2].ParameterType.GetElementType()
                        .FullName.StartsWith(
                            "System.ValueTuple`2",
                            StringComparison.Ordinal))
                {
                    // The wrapper only delegates. Deferred bank loads call the
                    // internal method directly. Patch one boundary, never both.
                    MethodInfo inner = voPlayer.GetMethod(
                        "PlayVOInternal", BindingFlags.NonPublic | BindingFlags.Public |
                        BindingFlags.Instance, null, new[] { typeof(bool),
                        parameters[1].ParameterType, parameters[2].ParameterType, typeof(bool) }, null);
                    return inner != null && inner.ReturnType == typeof(void) ? inner : candidate;
                }
            }
            return null;
        }

        private static MethodInfo FindPlayOneShot(Type sfxPlayer)
        {
            foreach (MethodInfo candidate in sfxPlayer.GetMethods(
                BindingFlags.Instance |
                BindingFlags.Public |
                BindingFlags.NonPublic))
            {
                ParameterInfo[] parameters = candidate.GetParameters();
                if (candidate.Name == "PlayOneShotSfx" &&
                    parameters.Length == 2 &&
                    parameters[0].ParameterType.FullName ==
                        "FMODUnity.EventReference" &&
                    parameters[1].ParameterType == typeof(Vector3))
                {
                    return candidate;
                }
            }
            return null;
        }

        private static Type RequireType(string name)
        {
            Type type = AccessTools.TypeByName(name);
            if (type == null)
            {
                throw new TypeLoadException(name);
            }
            return type;
        }

        private static void BindCombatVoice(Type soundManagerType)
        {
            const BindingFlags flags = BindingFlags.Static |
                BindingFlags.Public | BindingFlags.NonPublic;
            Type servicesType = RequireType(
                "TheBazaar.AppFramework.Services");
            MethodInfo getSoundManager = null;
            foreach (MethodInfo method in servicesType.GetMethods(flags))
            {
                if (method.Name == "Get" &&
                    method.IsGenericMethodDefinition &&
                    method.GetGenericArguments().Length == 1 &&
                    method.GetParameters().Length == 0)
                {
                    getSoundManager = method.MakeGenericMethod(soundManagerType);
                    break;
                }
            }
            if (getSoundManager == null)
            {
                throw new MissingMethodException(servicesType.FullName, "Get<T>");
            }

            Type appState = RequireType("TheBazaar.AppState");
            PropertyInfo currentAppState = appState.GetProperty("CurrentState", flags);
            Type extensions = RequireType("TheBazaar.DataExtensions");
            MethodInfo isReplayActive = extensions.GetMethod(
                "IsReplayActive", flags, null, new[] { appState }, null);
            if (currentAppState == null || isReplayActive == null)
            {
                throw new MissingMethodException("Replay-state guard is unavailable.");
            }

            Type data = RequireType("TheBazaar.Data");
            PropertyInfo currentRunState = data.GetProperty("CurrentState", flags);
            if (currentRunState == null)
            {
                throw new MissingMemberException(data.FullName, "CurrentState");
            }

            // Keep the reflection handles. Service and state values can change
            // between events, so callers still read them when they need them.
            _getSoundManager = getSoundManager;
            _currentAppState = currentAppState;
            _isReplayActive = isReplayActive;
            _currentRunState = currentRunState;
        }

        private static object ResolveSelectedCardAudio(
            bool isHero,
            int hookType)
        {
            object soundManager = _getSoundManager.Invoke(null, null);
            if (soundManager == null)
            {
                throw new InvalidOperationException(
                    "SoundManager service is unavailable.");
            }
            object handler = ReadMember(soundManager, "CardAudioHandler");
            if (handler == null)
            {
                throw new InvalidOperationException(
                    "CardAudioHandler is unavailable.");
            }
            string field = isHero
                ? "HeroCardAudio"
                : hookType == 16
                    ? "RewardCardAudio"
                    : "ActiveCardAudio";
            return ReadMember(handler, field);
        }

        private static object FindHook(object cardAudio, int hookType)
        {
            IEnumerable hooks = ReadMember(cardAudio, "Hooks") as IEnumerable;
            if (hooks == null)
            {
                return null;
            }
            foreach (object hook in hooks)
            {
                object value = ReadMember(hook, "AudioHookType");
                if (value != null &&
                    Convert.ToInt32(
                        value,
                        CultureInfo.InvariantCulture) == hookType)
                {
                    return hook;
                }
            }
            return null;
        }

        private static List<AudioSelector> ReadSelectors(object value)
        {
            List<AudioSelector> selectors = new List<AudioSelector>();
            IEnumerable tuples = value as IEnumerable;
            if (tuples == null)
            {
                return selectors;
            }
            foreach (object tuple in tuples)
            {
                selectors.Add(
                    new AudioSelector
                    {
                        Parameter = Convert.ToString(
                            ReadMember(tuple, "Item1"),
                            CultureInfo.InvariantCulture) ?? string.Empty,
                        Label = Convert.ToString(
                            ReadMember(tuple, "Item2"),
                            CultureInfo.InvariantCulture) ?? string.Empty
                    });
            }
            return selectors;
        }

        private static bool ReadBoolean(object value, string name)
        {
            object member = ReadMember(value, name);
            if (member == null)
            {
                throw new MissingMemberException(
                    value.GetType().FullName,
                    name);
            }
            return Convert.ToBoolean(
                member,
                CultureInfo.InvariantCulture);
        }

        private static bool NeedsNativeCardAudio(object player, bool isHero, int hookType)
        {
            FieldInfo late = _lateCardAudioLoad;
            if (late == null || late.FieldType != typeof(bool))
            {
                return true;
            }
            // Build 27551845 moved this flag onto VOPlayer. Its deferred card
            // and silent-encounter checks only apply to ordinary merchant VO.
            if (!late.IsStatic && (isHero || hookType == 16))
            {
                return false;
            }
            return (!isHero && ReadBoolean(player, "IsSilentEncounter")) ||
                (bool)late.GetValue(late.IsStatic ? null : player);
        }

        private static bool InvokeBoolean(
            object instance,
            string methodName,
            params object[] arguments)
        {
            MethodInfo method = AccessTools.Method(
                instance.GetType(),
                methodName,
                Array.ConvertAll(
                    arguments ?? new object[0],
                    value => value.GetType()));
            if (method == null)
            {
                foreach (MethodInfo candidate in instance.GetType().GetMethods(
                    BindingFlags.Instance |
                    BindingFlags.Public |
                    BindingFlags.NonPublic))
                {
                    if (candidate.Name == methodName &&
                        candidate.GetParameters().Length ==
                            (arguments == null ? 0 : arguments.Length))
                    {
                        method = candidate;
                        break;
                    }
                }
            }
            if (method == null)
            {
                throw new MissingMethodException(
                    instance.GetType().FullName,
                    methodName);
            }
            return Convert.ToBoolean(
                method.Invoke(instance, arguments),
                CultureInfo.InvariantCulture);
        }

        private static void ForceStopCurrentVo(object instance)
        {
            object dialogue = ReadMember(instance, "DialogueVOEvent");
            MethodInfo stop = null;
            foreach (MethodInfo method in instance.GetType().GetMethods(
                BindingFlags.Instance |
                BindingFlags.Public |
                BindingFlags.NonPublic))
            {
                if (method.Name == "StopCurrentVO" &&
                    method.GetParameters().Length == 1)
                {
                    stop = method;
                    break;
                }
            }
            if (stop == null)
            {
                throw new MissingMethodException(
                    instance.GetType().FullName,
                    "StopCurrentVO");
            }
            stop.Invoke(instance, new[] { dialogue });
        }

        private static bool IsReplayActive()
        {
            return Convert.ToBoolean(
                _isReplayActive.Invoke(null, new[] { _currentAppState.GetValue(null, null) }),
                CultureInfo.InvariantCulture);
        }

        private static bool IsCurrentRunState(string expected)
        {
            object runState = _currentRunState.GetValue(null, null);
            object stateName = ReadMember(runState, "StateName");
            return stateName != null && string.Equals(
                Convert.ToString(
                    stateName,
                    CultureInfo.InvariantCulture),
                expected,
                StringComparison.Ordinal);
        }

        private static bool IsTargetHeroSelected()
        {
            return SelectedHeroPack()?.Audio != null;
        }

        private static bool HasAnyAudioPack()
        {
            foreach (RuntimePack pack in Plugin.ActivePacks)
            {
                if (pack.Audio != null || SceneSpinePlayback.WantsResult(pack))
                {
                    return true;
                }
            }
            return false;
        }

        private static RuntimePack SelectedHeroPack()
        {
            UnityEngine.Object heroAudio =
                ResolveSelectedCardAudio(true, 10) as UnityEngine.Object;
            return heroAudio == null
                ? null
                : PackForAudioObject(heroAudio.name);
        }

        private static RuntimePack PackForAudioObject(string audioName)
        {
            if (string.IsNullOrEmpty(audioName))
            {
                return null;
            }
            const string suffix = "AudioSO";
            string hero = audioName.EndsWith(
                suffix,
                StringComparison.OrdinalIgnoreCase)
                ? audioName.Substring(0, audioName.Length - suffix.Length)
                : audioName;
            if (hero.EndsWith("Merchant", StringComparison.OrdinalIgnoreCase))
            {
                hero = hero.Substring(0, hero.Length - "Merchant".Length);
            }
            if (_boardObserved)
            {
                return _boardPack != null && _boardPack.IsTargetHero(NormalizeAudioHeroName(hero))
                    ? _boardPack : null;
            }
            return PackForEquippedSkin(hero);
        }

        private static UnityEngine.Object EquippedSkinAsset(object manager, object hero)
        {
            object item = EquippedItem.Value.Invoke(null, new[] { hero, HeroSkins.Value });
            if (item == null)
            {
                return GetDefaultHeroSkin.Value.Invoke(manager, new[] { hero })
                    as UnityEngine.Object;
            }
            if (!(ReadMember(item, "SourceId") is Guid id) || id == Guid.Empty)
            {
                return null;
            }
            // PublishOwned replaces the list when the game's collection finishes loading.
            // Resolve only from loaded items so a combat voice never starts an asset load.
            var groups = ReadMember(manager, "_collectibles") as IDictionary;
            var skins = groups?[HeroSkins.Value] as IEnumerable;
            if (skins == null)
            {
                return null;
            }
            if (_cachedSkinId == id && ReferenceEquals(_cachedSkinList, skins) &&
                _cachedSkinAsset != null)
            {
                return _cachedSkinAsset;
            }
            foreach (object sale in skins)
            {
                if (Guid.TryParse(ReadMember(sale, "CollectionItemID") as string,
                        out Guid candidate) && candidate == id)
                {
                    _cachedSkinList = skins;
                    _cachedSkinId = id;
                    _cachedSkinAsset = ReadMember(sale, "AssetData") as UnityEngine.Object;
                    return _cachedSkinAsset;
                }
            }
            return null;
        }

        private static RuntimePack PackForEquippedSkin(
            string heroName, object collectionManager = null)
        {
            if (string.IsNullOrEmpty(heroName) || !HasAnyAudioPack())
            {
                return null;
            }

            try
            {
                MethodInfo getEquipped = EquippedItem.Value ?? GetEquippedHeroSkinSaleItem.Value;
                object hero;
                if (getEquipped == null || !Enum.TryParse(
                    getEquipped.GetParameters()[0].ParameterType,
                    NormalizeAudioHeroName(heroName), true, out hero))
                {
                    return null;
                }

                object manager = collectionManager ??
                    GetCollectionManager.Value?.Invoke(null, null);
                if (manager == null)
                {
                    return null;
                }

                object[] heroArgument = { hero };
                UnityEngine.Object asset;
                if (EquippedItem.Value != null)
                {
                    asset = EquippedSkinAsset(manager, hero);
                }
                else
                {
                    asset = LegacySkinAsset(manager, heroArgument, getEquipped);
                }
                if (asset == null)
                {
                    return null;
                }

                string currentHero = hero.ToString();
                return FindVoicePack(Plugin.ActivePacks, currentHero, asset.name) ??
                    FindVoicePack(Plugin.ActivePacks, currentHero,
                        ReadMember(asset, "InternalName") as string);
            }
            catch (Exception exception)
            {
                if (!_equippedSkinReadFailureReported)
                {
                    _equippedSkinReadFailureReported = true;
                    Plugin.Log.LogWarning(
                        "Could not read the equipped skin for voice playback: " +
                        exception.GetBaseException().Message);
                }
                return null;
            }
        }

        private static UnityEngine.Object LegacySkinAsset(
            object manager, object[] heroArgument, MethodInfo getEquipped)
        {
            object loadout = GetHeroLoadout.Value.Invoke(manager, heroArgument);
            string skinId = ReadMember(loadout, "heroSkinId") as string;
            if (string.IsNullOrEmpty(skinId))
            {
                return GetDefaultHeroSkin.Value.Invoke(manager, heroArgument) as UnityEngine.Object;
            }
            object equipped = getEquipped.Invoke(manager, heroArgument);
            string itemId = ReadMember(equipped, "CollectionItemID") as string;
            if (!string.Equals(skinId.Replace("-", string.Empty),
                    itemId?.Replace("-", string.Empty), StringComparison.OrdinalIgnoreCase))
            {
                return null;
            }
            return ReadMember(equipped, "AssetData") as UnityEngine.Object;
        }

        private static RuntimePack FindVoicePack(
            IEnumerable<RuntimePack> packs, string hero, string assetName)
        {
            string skin = NormalizeVoiceSkinName(assetName);
            if (string.IsNullOrEmpty(skin))
            {
                return null;
            }

            foreach (RuntimePack pack in packs)
            {
                if ((pack.Audio == null && !SceneSpinePlayback.WantsResult(pack)) || !pack.IsTargetHero(hero))
                {
                    continue;
                }

                PackTarget target = pack.Manifest.Target;
                if (string.Equals(skin, NormalizeVoiceSkinName(target.Skin),
                        StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(skin, NormalizeVoiceSkinName(target.SkinNameContains),
                        StringComparison.OrdinalIgnoreCase))
                {
                    return pack;
                }
            }
            return null;
        }

        private static string NormalizeVoiceSkinName(string name)
        {
            if (string.IsNullOrEmpty(name))
            {
                return null;
            }
            const string prefix = "Skin_";
            const string suffix = "_SkinData";
            if (name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                name = name.Substring(prefix.Length);
            }
            if (name.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
            {
                name = name.Substring(0, name.Length - suffix.Length);
            }
            return name.Replace("/", string.Empty);
        }

        private static string NormalizeAudioHeroName(string hero)
        {
            if (string.Equals(hero, "Pyg", StringComparison.OrdinalIgnoreCase))
            {
                return "Pygmalien";
            }
            if (string.Equals(
                hero,
                "TheDragons",
                StringComparison.OrdinalIgnoreCase))
            {
                return "Hero8";
            }
            return hero;
        }

        private static object ReadMember(object value, string name)
        {
            if (value == null)
            {
                return null;
            }
            Type type = value.GetType();
            FieldInfo field = type.GetField(
                name,
                BindingFlags.Instance |
                BindingFlags.Public |
                BindingFlags.NonPublic);
            if (field != null)
            {
                return field.GetValue(value);
            }
            PropertyInfo property = type.GetProperty(
                name,
                BindingFlags.Instance |
                BindingFlags.Public |
                BindingFlags.NonPublic);
            return property == null
                ? null
                : property.GetValue(value, null);
        }

        private static uint ReadWord(object value, string name)
        {
            object member = ReadMember(value, name);
            return member == null
                ? 0U
                : unchecked((uint)Convert.ToInt32(
                    member,
                    CultureInfo.InvariantCulture));
        }

        private static string CanonicalGuid(object guid)
        {
            byte[] bytes = new byte[16];
            uint[] words =
            {
                ReadWord(guid, "Data1"),
                ReadWord(guid, "Data2"),
                ReadWord(guid, "Data3"),
                ReadWord(guid, "Data4")
            };
            for (int word = 0; word < words.Length; word++)
            {
                Buffer.BlockCopy(
                    BitConverter.GetBytes(words[word]),
                    0,
                    bytes,
                    word * 4,
                    4);
            }
            return new Guid(bytes).ToString("D");
        }
    }
}
