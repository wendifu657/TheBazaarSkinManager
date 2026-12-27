using System;
using System.Collections.Generic;
using Spine;
using Spine.Unity;
using UnityEngine;

namespace BazaarSkinManager.TheBazaar
{
    internal sealed class SceneSpinePlayback : MonoBehaviour
    {
        private static readonly HashSet<string> Observations = new HashSet<string>();

        // Called on scene changes only. Keep one observation per distinct result.
        private static void Observe(RuntimePack pack, string scene, string action, string status)
        {
            var key = "Scene check " + pack.Manifest.Id + " " + scene + " " + status + " " + (action ?? "idle");
            if (Observations.Add(key)) Plugin.Log.LogInfo(key);
        }

        private AnimationState _introState;
        private Vector3? _menuBaseScale;
        private Vector3 _menuAppliedScale;

        private static RuntimePack pendingPack;
        private static string pendingTier;
        private static float pendingAt;
        private static SceneSpinePlayback showing;
        private RuntimePack resultPack;
        private AnimationState resultState;
        private string resultName;

        internal static bool WantsResult(RuntimePack pack)
        {
            var a = pack?.Manifest?.Animation?.SceneActions;
            return a != null && (!string.IsNullOrWhiteSpace(a.Victory) || !string.IsNullOrWhiteSpace(a.Defeat));
        }

        // The result tier and the display can arrive in either order. Never infer a
        // run result from a single PvP fight, an opponent line, or a missing selector.
        internal static void OnResult(RuntimePack pack, List<AudioSelector> selectors)
        {
            if (!WantsResult(pack) || selectors == null) return;
            foreach (var pair in selectors)
            {
                if (pair.Parameter != "VO_Hero_EndOfRunTier") continue;
                if (pair.Label != "Low" && pair.Label != "Medium" &&
                    pair.Label != "High" && pair.Label != "Perfect") return;
                pendingPack = pack;
                pendingTier = pair.Label;
                pendingAt = Time.realtimeSinceStartup;
                if (showing != null && showing.isActiveAndEnabled && showing.resultPack == pack)
                    showing.StartResult();
                return;
            }
        }

        private void StartResult()
        {
            var a = resultPack.Manifest.Animation.SceneActions;
            string clip = a.EndGame;
            if (pendingPack == resultPack && Time.realtimeSinceStartup - pendingAt <= 30f)
            {
                string selected = pendingTier == "Low" ? a.Defeat : a.Victory;
                if (!string.IsNullOrEmpty(selected)) clip = selected;
            }
            if (string.IsNullOrEmpty(clip) || resultName == clip || resultState == null) return;
            if (StartOnce(resultState, clip, a)) resultName = clip;
            Observe(resultPack, "EndOfGameScreen", clip, resultName == clip ? "ok" : "missing");
        }

        private static Spine.Animation Action(SkeletonData data, string name)
        {
            if (string.IsNullOrEmpty(name)) return null;
            if (name == "idle") return data.FindAnimation("__bsm_idle_source") ?? data.FindAnimation(name);
            return data.FindAnimation(name);
        }

        private static bool StartOnce(AnimationState state, string name, SceneSpineActions a)
        {
            var data = state.Data.SkeletonData;
            var action = Action(data, name);
            if (action == null) return false;
            var idle = string.IsNullOrEmpty(a.Idle) ? data.FindAnimation("idle") : Action(data,a.Idle);
            state.SetAnimation(0, action, idle == action);
            if (idle != null && idle != action) state.AddAnimation(0, idle, true, 0f);
            return true;
        }

        private void OnDisable()
        {
            if (showing == this) { showing = null; pendingPack = null; pendingTier = null; }
            resultPack = null;
            resultState = null;
            resultName = null;
            _introState = null;
            RestoreMenuScale();
        }

        private void ApplyMenuScale(float multiplier)
        {
            Vector3 current = transform.localScale;
            if (!_menuBaseScale.HasValue || current != _menuAppliedScale)
            {
                _menuBaseScale = current;
            }
            _menuAppliedScale = _menuBaseScale.Value * multiplier;
            transform.localScale = _menuAppliedScale;
        }

        private void RestoreMenuScale()
        {
            if (_menuBaseScale.HasValue && transform.localScale == _menuAppliedScale)
            {
                transform.localScale = _menuBaseScale.Value;
            }
            _menuBaseScale = null;
        }

        public static void Apply(Transform placement, string name, RuntimePack pack)
        {
            PackAnimation animation = pack.Manifest.Animation;
            SceneSpineActions actions = animation?.SceneActions;
            bool intro = name == "PvpScreen";
            bool day = name == "EndOfDayScreen";
            bool result = name == "EndOfGameScreen";
            if (name == "MainMenu" || intro) pendingPack = null;
            if (placement == null || actions == null || !animation.RuntimeReady ||
                (!intro && !day && !result && name != "MainMenu"))
            {
                return;
            }

            bool matched = false;
            foreach (MonoBehaviour component in placement.GetComponentsInChildren<MonoBehaviour>(false))
            {
                var player = component as IAnimationStateComponent;
                if (player == null || !component.isActiveAndEnabled || !UsesTargetSkeleton(component, pack))
                {
                    continue;
                }
                try
                {
                    AnimationState state = player.AnimationState;
                    if (state == null)
                    {
                        continue;
                    }
                    matched = true;
                    if (day || result)
                    {
                        if (day && string.IsNullOrEmpty(actions.EndDay)) return;
                        if (result && string.IsNullOrEmpty(actions.EndGame) && !WantsResult(pack)) return;
                        var marker = component.GetComponent<SceneSpinePlayback>() ??
                            component.gameObject.AddComponent<SceneSpinePlayback>();
                        marker.RestoreMenuScale();
                        if (marker.resultState != state || marker.resultPack != pack) marker.resultName = null;
                        marker.resultState = state;
                        marker.resultPack = pack;
                        if (day)
                        {
                            if (marker.resultName != actions.EndDay && StartOnce(state, actions.EndDay, actions))
                                marker.resultName = actions.EndDay;
                            Observe(pack, name, actions.EndDay, marker.resultName == actions.EndDay ? "ok" : "missing");
                        }
                        else
                        {
                            showing = marker;
                            marker.StartResult();
                        }
                        return;
                    }
                    if (intro)
                    {
                        var marker = component.GetComponent<SceneSpinePlayback>() ??
                            component.gameObject.AddComponent<SceneSpinePlayback>();
                        marker.RestoreMenuScale();
                        if (marker._introState == state)
                        {
                            return;
                        }
                        if (Play(state, actions, true))
                        {
                            marker._introState = state;
                            Observe(pack, name, actions.BattleIntro, "ok");
                            return;
                        }
                    }
                    else if (Play(state, actions, false))
                    {
                        var marker = component.GetComponent<SceneSpinePlayback>();
                        float scale = actions.MainMenuScale;
                        if (scale > 0f && scale != 1f && !float.IsInfinity(scale))
                        {
                            marker = marker ?? component.gameObject.AddComponent<SceneSpinePlayback>();
                            marker.ApplyMenuScale(scale);
                        }
                        else if (marker != null)
                        {
                            marker.RestoreMenuScale();
                        }
                        Observe(pack, name, actions.MainMenu, "ok");
                        return;
                    }
                }
                catch (Exception exception)
                {
                    Plugin.Log.LogWarning("Couldn't start the " + name + " Spine action: " + exception.Message);
                    return;
                }
            }

            Observe(pack, name, intro ? actions.BattleIntro : actions.MainMenu, matched ? "missing" : "waiting");
        }

        internal static bool Play(AnimationState state, SceneSpineActions actions, bool intro)
        {
            var data = state.Data.SkeletonData;
            string motion = intro && !string.IsNullOrEmpty(actions.Idle) ? actions.Idle : actions.MainMenu;
            var idle = string.IsNullOrEmpty(motion) ? data.FindAnimation("idle") : Action(data,motion);
            if (idle == null)
            {
                return false;
            }

            if (!intro)
            {
                var current = state.GetCurrent(0);
                if (current == null || current.Animation != idle || !current.Loop)
                {
                    state.SetAnimation(0, idle, true);
                }
                return true;
            }

            var greeting = Action(data,actions.BattleIntro);
            if (greeting == null)
            {
                return false;
            }
            state.SetAnimation(0, greeting, false);
            state.AddAnimation(0, idle, true, 0f);
            return true;
        }

        private static bool UsesTargetSkeleton(MonoBehaviour component, RuntimePack pack)
        {
            var renderer = component as SkeletonAnimation;
            var graphic = component as SkeletonGraphic;
            var asset = renderer != null
                ? renderer.SkeletonDataAsset
                : graphic != null ? graphic.SkeletonDataAsset : null;
            if (asset == null)
            {
                return false;
            }
            var aliases = pack.Manifest.Animation.SceneActions.TargetSkeletons;
            return pack.IsTargetSkin(asset) ||
                (aliases != null && aliases.Contains(asset.name));
        }
    }
}
