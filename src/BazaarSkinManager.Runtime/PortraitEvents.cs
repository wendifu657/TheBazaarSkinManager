using System;
using HarmonyLib;
using Spine;
using UnityEngine;

namespace BazaarSkinManager.TheBazaar
{
    internal enum PortraitCue { Click, Victory, Defeat, LastLife }

    internal sealed class PortraitPlayback
    {
        private readonly Spine.AnimationState state;
        private readonly LivePortraitSpec config;
        private double nextClick;

        internal PortraitPlayback(Spine.AnimationState state, LivePortraitSpec config)
        {
            this.state = state;
            this.config = config;
            Reset();
        }

        internal void Reset()
        {
            state.SetAnimation(0, config.Action, true);
        }

        internal bool Play(PortraitCue cue, double now)
        {
            string name;
            switch (cue)
            {
                case PortraitCue.Click:
                    if (now < nextClick || state.GetCurrent(0)?.Loop == false) return false;
                    name = config.Click;
                    break;
                case PortraitCue.LastLife: name = config.LastLife; break;
                case PortraitCue.Victory: name = config.Victory; break;
                case PortraitCue.Defeat: name = config.Defeat; break;
                default: return false;
            }
            if (string.IsNullOrEmpty(name)) return false;
            var clip = state.Data.SkeletonData.FindAnimation(name);
            if (clip == null) return false;
            if (cue == PortraitCue.Click) nextClick = now + 2.0;
            state.SetAnimation(0, clip, false);
            state.AddAnimation(0, config.Action, true, 0);
            return true;
        }
    }

    internal static class PortraitEvents
    {
        private static bool finished;
        private static double due, expires;
        private static int waiting;
        private static PortraitCue localCue, opponentCue;
        private static bool fatesShown;
        private static double pendingUntil;

        internal static void Install(Harmony harmony)
        {
            bool click = false, result = false, fates = false;
            foreach (var pack in Plugin.ActivePacks)
            {
                var config = pack.Manifest.Animation?.LivePortrait;
                if (config == null) continue;
                click |= !string.IsNullOrEmpty(config.Click);
                result |= !string.IsNullOrEmpty(config.Victory) || !string.IsNullOrEmpty(config.Defeat);
                fates |= !string.IsNullOrEmpty(config.LastLife);
            }
            if (click)
            {
                Hook(harmony, "TheBazaar.SoundPortraitHandler", "PlayMultiClickVO", nameof(Clicked));
                // PlayVOInternal also supplies the resolved speaker via the existing voice hook.
            }
            if (result || fates)
                Hook(harmony, "TheBazaar.SoundEventListener", "OnCombatStart", nameof(BeginCombat));
            if (result)
            {
                bool bannerHook = Hook(harmony, "EndBattleDialog", "SetActiveBanner", nameof(Banner), true);
                if (!bannerHook)
                    Hook(harmony, "BoardVFXController", "OnCombatantDied", nameof(CombatantDied));
            }
            if (fates)
            {
                Hook(harmony, "TheBazaar.SoundEventListener", "RunStartFatesVisitedCheck", nameof(BeginRun));
                // Called by PrestigeFXController only when the first loss of all prestige
                // activates Fates. No combat health or voice playback monitoring.
                Hook(harmony, "TheBazaar.SoundPrestigeFXHandler", "PlayFatesPreAppear", nameof(LastLife));
            }
        }

        private static bool Hook(Harmony harmony, string type, string method, string handler, bool after = false)
        {
            try
            {
                var target = AccessTools.Method(AccessTools.TypeByName(type), method);
                if (target == null) throw new MissingMethodException(type, method);
                var callback = new HarmonyMethod(typeof(PortraitEvents), handler);
                if (after) harmony.Patch(target, postfix: callback);
                else harmony.Patch(target, prefix: callback);
                return true;
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Skipped portrait hook " + method + ": " + e.Message);
                return false;
            }
        }

        // ESections includes Storage. Mirror the game's actual isHero test.
        internal static int ClickSide(int section) { return section == 0 ? 1 : 0; }
        private static void Clicked(int __0)
        {
            LivePortrait.React(ClickSide(__0), PortraitCue.Click);
        }

        internal static void VoiceClick(bool isHero)
        {
            // Coalesced with Clicked by the same per-portrait cooldown.
            LivePortrait.React(isHero ? 0 : 1, PortraitCue.Click);
        }

        private static void BeginRun()
        {
            fatesShown = false;
            BeginCombat();
        }

        private static void BeginCombat()
        {
            finished = false;
            waiting = 0;
            pendingUntil = 0;
        }

        internal static bool Result(string loser, out PortraitCue local, out PortraitCue opponent)
        {
            bool won = loser == "Opponent";
            local = won ? PortraitCue.Victory : PortraitCue.Defeat;
            opponent = won ? PortraitCue.Defeat : PortraitCue.Victory;
            if (finished || (!won && loser != "Player")) return false;
            finished = true;
            return true;
        }

        private static void CombatantDied(object __0)
        {
            if (__0 == null || finished) return;
            try
            {
                string loser = AccessTools.Property(__0.GetType(), "CombatantId")?.GetValue(__0, null)?.ToString();
                Schedule(loser, Time.unscaledTimeAsDouble, false);
            }
            catch (Exception e) { Plugin.Log.LogWarning("Portrait result skipped: " + e.Message); }
        }

        // SetActiveBanner has activated the banner and called Animator.Play.
        private static void Banner(string __1)
        {
            if (__1 != "VICTORY" && __1 != "DEFEAT") return;
            Schedule(__1 == "VICTORY" ? "Opponent" : "Player", Time.unscaledTimeAsDouble, true);
        }

        internal static void Schedule(string loser, double now, bool banner)
        {
            if (finished || !Result(loser, out localCue, out opponentCue)) return;
            due = now + (banner ? 0 : 1);
            expires = due + 4;
            waiting = 3;
        }

        internal static bool Ready(double now)
        {
            if (now >= expires) waiting = 0;
            return waiting != 0 && now >= due;
        }

        internal static void Update()
        {
            if (waiting == 0 || !Ready(Time.unscaledTimeAsDouble)) return;
            // On the final defeat the game temporarily disables the local portrait.
            if ((waiting & 1) != 0 && LivePortrait.React(0, localCue)) waiting &= ~1;
            if ((waiting & 2) != 0 && LivePortrait.React(1, opponentCue)) waiting &= ~2;
        }

        private static void LastLife()
        {
            double now = Time.unscaledTimeAsDouble;
            if (QueueLastLife(now)) ResumeLastLife(now);
        }

        // The board can be hidden briefly during the prestige transition.
        internal static bool QueueLastLife(double now)
        {
            if (fatesShown) return false;
            fatesShown = true;
            waiting = 0;
            pendingUntil = now + 12;
            return true;
        }

        internal static void ResumeLastLife(double now)
        {
            if (pendingUntil == 0) return;
            if (now >= pendingUntil || LivePortrait.React(0, PortraitCue.LastLife))
                pendingUntil = 0;
        }
    }
}
