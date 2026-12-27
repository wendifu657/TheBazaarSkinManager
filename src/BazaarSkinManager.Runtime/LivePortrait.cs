using System;
using System.IO;
using System.Reflection;
using System.Collections.Generic;
using HarmonyLib;
using Spine;
using UnityEngine;
using Object = UnityEngine.Object;

namespace BazaarSkinManager.TheBazaar
{
    [HarmonyPatch]
    internal static class PortraitRendererPatch
    {
        private static MethodBase TargetMethod()
        {
            Type type = AccessTools.TypeByName("TheBazaar.Utilities.PortraitApplyHelper");
            return type == null ? null : AccessTools.Method(type, "ApplyToSpriteRenderer");
        }
        private static bool Prepare() { return TargetMethod() != null; }
        private static void Postfix(SpriteRenderer __0)
        {
            if (__0 == null || __0.sprite == null) return;
            foreach (var pack in Plugin.ActivePacks)
            {
                bool opponent = pack.OpponentPortrait != null && pack.OpponentPortrait == __0.sprite;
                if (opponent || (pack.LocalPortrait != null && pack.LocalPortrait == __0.sprite))
                {
                    LivePortrait.Bind(pack, __0, opponent);
                    break;
                }
            }
        }
    }

    // Separate animation state even when both players wear the same skin.
    internal sealed class LivePortrait : TextureLoader
    {
        private static readonly LivePortrait[] Active = new LivePortrait[2];
        private readonly int side;
        private readonly Sprite marker;
        private readonly RuntimePack pack;
        private readonly LivePortraitSpec config;
        private readonly SpriteRenderer host;
        private readonly List<Vector3> vertices = new List<Vector3>(4096);
        private readonly List<Vector2> uv = new List<Vector2>(4096);
        private readonly List<Color32> colors = new List<Color32>(4096);
        private readonly List<int> triangles = new List<int>(8192);
        private readonly PortraitGeometry.Emit emit;
        private PortraitGeometry geometry;
        private Skeleton skeleton;
        private Spine.AnimationState state;
        private PortraitPlayback playback;
        private Mesh mesh;
        private Material material;
        private Texture2D texture;
        private GameObject child;
        private MeshRenderer renderer;
        private float width, height;
        private Color tint;
        private int pages;
        private bool hidden;
        private double next, last;

        private LivePortrait(RuntimePack owner, SpriteRenderer target, int index)
        {
            side = index;
            marker = target.sprite;
            pack = owner;
            host = target;
            config = pack.Manifest.Animation.LivePortrait;
            emit = Add;
        }

        internal static void Bind(RuntimePack pack, SpriteRenderer target, bool opponent)
        {
            int index = opponent ? 1 : 0;
            var current = Active[index];
            if (current != null && current.host == target && current.pack == pack) return;
            if (Active[1-index]?.host == target) Release(1-index);
            Release(index);
            Active[index] = new LivePortrait(pack, target, index);
            Plugin.Log.LogInfo("Bound " + (opponent ? "opponent" : "local") +
                " Spine portrait: " + pack.Manifest.Id);
        }

        internal static bool React(int index, PortraitCue cue)
        {
            var player = Active[index];
            if (player == null || player.playback == null || !player.hidden ||
                player.host == null || player.host.sprite != player.marker ||
                !player.host.enabled || !player.host.gameObject.activeInHierarchy ||
                player.host.color.a <= .001f || player.renderer == null || !player.renderer.isVisible) return false;
            try
            {
                if (player.playback.Play(cue, Time.unscaledTimeAsDouble))
                    Plugin.Log.LogInfo("Portrait interaction " + (index == 0 ? "local " : "opponent ") +
                        cue + " / " + player.pack.Manifest.Id);
            }
            catch (Exception e) { Plugin.Log.LogWarning("Portrait interaction skipped: " + e.Message); }
            return true;
        }

        internal static void Update()
        {
            for (int i = 0; i < Active.Length; i++)
            {
                if (Active[i] == null) continue;
                try { Active[i].Tick(); }
                catch (Exception e)
                {
                    Plugin.Log.LogWarning("Live portrait stopped, using static portrait: " + e.Message);
                    Release(i);
                }
            }
        }

        internal static void Remove()
        {
            Release(0);
            Release(1);
        }

        private static void Release(int index)
        {
            var player = Active[index];
            Active[index] = null;
            if (player == null) return;
            player.Restore();
            if (player.child != null) Object.Destroy(player.child);
            if (player.mesh != null) Object.Destroy(player.mesh);
            if (player.material != null) Object.Destroy(player.material);
            if (player.texture != null) Object.Destroy(player.texture);
        }

        private string Asset(string relative, string extension)
        {
            string root = Path.GetFullPath(Path.Combine(pack.PackDirectory, "animation"))
                .TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string path = Path.GetFullPath(Path.Combine(pack.PackDirectory, relative));
            if (!path.StartsWith(root, StringComparison.OrdinalIgnoreCase) ||
                !String.Equals(Path.GetExtension(path), extension, StringComparison.OrdinalIgnoreCase) ||
                new FileInfo(path).Length > 128L * 1024 * 1024)
                throw new InvalidDataException("Invalid portrait resource");
            return path;
        }

        public void Load(AtlasPage page, string path)
        {
            if (++pages != 1) throw new InvalidDataException("Expected one normalized atlas");
            if (page.width <= 0) page.width = texture.width;
            if (page.height <= 0) page.height = texture.height;
            if (page.width != texture.width || page.height != texture.height)
                throw new InvalidDataException("Atlas dimensions differ from texture");
        }
        public void Unload(object page) { }

        private void Prepare()
        {
            geometry = new PortraitGeometry(config.CenterX, config.CenterY, config.Span);
            string json = Asset(config.Json, ".json");
            string atlas = Asset(config.Atlas, ".atlas");
            string image = Asset(config.Texture, ".png");
            var shader = Shader.Find("Sprites/Default");
            if (shader == null || !shader.isSupported)
                throw new InvalidOperationException("Sprite shader unavailable");
            texture = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            if (!texture.LoadImage(File.ReadAllBytes(image), true))
                throw new InvalidDataException("Failed to read portrait atlas");
            texture.wrapMode = TextureWrapMode.Clamp;
            texture.filterMode = FilterMode.Bilinear;
            SkeletonData data;
            using (var reader = File.OpenText(atlas))
                data = new SkeletonJson(new Atlas(reader, Path.GetDirectoryName(atlas), this))
                    .ReadSkeletonData(json);
            if (pages != 1 || data.FindAnimation(config.Action) == null)
                throw new InvalidDataException("Missing portrait animation");
            skeleton = new Skeleton(data);
            state = new Spine.AnimationState(new AnimationStateData(data));
            playback = new PortraitPlayback(state, config);
            var sprite = host.sprite;
            width = sprite.rect.width / sprite.pixelsPerUnit;
            height = sprite.rect.height / sprite.pixelsPerUnit;
            mesh = new Mesh { name = "BazaarSkinManager/Board" };
            mesh.MarkDynamic();
            material = new Material(shader) { mainTexture = texture };
            child = new GameObject("BazaarSkinManager/Board");
            child.transform.SetParent(host.transform, false);
            child.AddComponent<MeshFilter>().sharedMesh = mesh;
            renderer = child.AddComponent<MeshRenderer>();
            renderer.sharedMaterial = material;
            renderer.enabled = false;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            Plugin.Log.LogInfo("Live portrait ready: " + pack.Manifest.Id + " / " + config.Action);
        }

        private void Restore()
        {
            if (renderer != null) renderer.enabled = false;
            if (hidden && host != null) host.forceRenderingOff = false;
            hidden = false;
        }

        private void Tick()
        {
            if (host == null || host.sprite != marker) { Release(side); return; }
            if (!host.enabled || !host.gameObject.activeInHierarchy || host.color.a <= .001f)
            {
                if (hidden) playback?.Reset();
                Restore();
                last = 0;
                return;
            }
            if (!hidden && (host.forceRenderingOff || !host.isVisible)) { last = 0; return; }
            if (mesh == null) Prepare();
            if (child.layer != host.gameObject.layer) child.layer = host.gameObject.layer;
            if (renderer.sortingLayerID != host.sortingLayerID) renderer.sortingLayerID = host.sortingLayerID;
            if (renderer.sortingOrder != host.sortingOrder) renderer.sortingOrder = host.sortingOrder;
            if (hidden && !renderer.isVisible) { last = 0; return; }
            double now = Time.unscaledTimeAsDouble;
            if (last != 0 && now < next) return;
            float dt = last == 0 ? 0 : (float)Math.Min(.125, now - last);
            last = now;
            double interval = 1.0 / (config.Fps == 60 ? 60 : config.Fps == 15 ? 15 : 30);
            next = next + interval <= now ? now + interval : next + interval;
            if (side == 0 && hidden) PortraitEvents.ResumeLastLife(now);
            state.Update(dt);
            skeleton.Update(dt);
            state.Apply(skeleton);
            skeleton.UpdateWorldTransform(Skeleton.Physics.Update);
            vertices.Clear(); uv.Clear(); colors.Clear(); triangles.Clear();
            tint = host.color;
            geometry.Draw(skeleton, emit);
            if (vertices.Count == 0) { Restore(); return; }
            mesh.Clear();
            mesh.SetVertices(vertices);
            mesh.SetUVs(0, uv);
            mesh.SetColors(colors);
            mesh.SetTriangles(triangles, 0, false);
            mesh.bounds = new Bounds(Vector3.zero, new Vector3(width, height, .1f));
            child.transform.localScale = new Vector3(host.flipX ? -1 : 1, host.flipY ? -1 : 1, 1);
            renderer.enabled = true;
            host.forceRenderingOff = true;
            hidden = true;
        }

        private void Add(float[] xy, float[] tex, int count, int[] indices,
            int length, float r, float g, float b, float a)
        {
            int start = vertices.Count;
            if (start + count > 65534) throw new InvalidDataException("Portrait too complex");
            Color32 color = new Color(r * tint.r, g * tint.g, b * tint.b, a * tint.a);
            for (int i = 0; i < count * 2; i += 2)
            {
                vertices.Add(new Vector3((xy[i] - config.CenterX) * width / config.Span,
                    (xy[i+1] - config.CenterY) * height / config.Span, 0));
                uv.Add(new Vector2(tex[i], 1f - tex[i+1]));
                colors.Add(color);
            }
            for (int i = 0; i < length; i++) triangles.Add(start + indices[i]);
        }
    }
}
