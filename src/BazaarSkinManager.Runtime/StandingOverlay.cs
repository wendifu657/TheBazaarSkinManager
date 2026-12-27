using System;
using System.Linq;
using Spine.Unity;
using UnityEngine;
using UnityEngine.UI;

namespace BazaarSkinManager.TheBazaar
{
    internal sealed class UiStandingOverlayMarker : MonoBehaviour
    {
        public Graphic OriginalGraphic;
        public bool OriginalEnabled;
        public Color OriginalColor;

        private void OnDestroy()
        {
            if (OriginalGraphic != null)
            {
                OriginalGraphic.enabled = OriginalEnabled;
                OriginalGraphic.color = OriginalColor;
            }
        }
    }

    internal sealed class WorldStandingOverlayMarker : MonoBehaviour
    {
        public Renderer[] PreservedRenderers;
        public bool[] OriginalEnabled;
        public Renderer SkinEditBody;
        public SkeletonRenderer SkinEditSkeleton;
        public SpriteRenderer SkinEditSprite;
        public bool OriginalForceRenderingOff;

        internal void SyncSkinEditFade()
        {
            if (SkinEditBody == null || SkinEditSkeleton == null ||
                SkinEditSprite == null)
            {
                return;
            }

            var skeleton = SkinEditSkeleton.Skeleton;
            SkinEditSprite.enabled = SkinEditBody.enabled &&
                SkinEditSkeleton.enabled && skeleton != null;
            if (skeleton != null)
            {
                Color color = SkinEditSprite.color;
                color.a = Mathf.Clamp01(skeleton.A);
                SkinEditSprite.color = color;
            }
        }

        private void LateUpdate()
        {
            SyncSkinEditFade();
        }

        private void OnDestroy()
        {
            Restore();
        }

        public void Restore()
        {
            if (SkinEditBody != null)
            {
                SkinEditBody.forceRenderingOff = OriginalForceRenderingOff;
            }
            if (PreservedRenderers == null)
            {
                return;
            }

            for (int index = 0; index < PreservedRenderers.Length; index++)
            {
                Renderer renderer = PreservedRenderers[index];
                if (renderer != null)
                {
                    renderer.enabled = OriginalEnabled != null &&
                        index < OriginalEnabled.Length
                        ? OriginalEnabled[index]
                        : true;
                }
            }
        }
    }

    internal sealed class SkinEditVisibleOverlayAttacher : MonoBehaviour
    {
        private string _placementName;
        private Sprite _sprite;
        private RuntimePack _pack;
        private int _remainingFrames;
        private string _lastFitFailure;

        public void Configure(
            string placementName,
            Sprite sprite,
            RuntimePack pack = null)
        {
            _placementName = placementName;
            _sprite = sprite;
            _pack = pack;
            _remainingFrames = 120;
            _lastFitFailure = null;
            enabled = true;
        }

        private void LateUpdate()
        {
            if (string.IsNullOrEmpty(_placementName) || _sprite == null)
            {
                enabled = false;
                return;
            }
            Transform placement = transform.Find(_placementName);
            if (StandingOverlay.IsDragonsSkinEdit(_pack))
            {
                if (StandingOverlay.TryAttachDragonsSkinEdit(
                        placement, _sprite, _placementName, _pack, out _lastFitFailure))
                {
                    enabled = false;
                    return;
                }
                CountDown();
                return;
            }
            if (StandingOverlay.HasWorldOverlay(gameObject))
            {
                enabled = false;
                return;
            }
            Renderer renderer = placement == null
                ? null
                : placement
                    .GetComponentsInChildren<Renderer>(true)
                    .Where(candidate => candidate != null &&
                        candidate.enabled &&
                        candidate.gameObject.activeInHierarchy)
                    .OrderBy(candidate =>
                        Math.Max(
                            candidate.bounds.size.y,
                            candidate.bounds.size.z))
                    .LastOrDefault();
            if (renderer != null &&
                Math.Max(renderer.bounds.size.y, renderer.bounds.size.z) >
                    0.001f)
            {
                StandingOverlay.AttachToWorld(
                    renderer.gameObject,
                    _sprite,
                    "standing_overlay",
                    "SkinEdit visible-frame exact " + _placementName,
                    _pack);
                Plugin.Log.LogInfo(
                    "Attached visible-frame SkinEdit placement " +
                    _placementName + ": rendererBounds=" +
                    renderer.bounds.size + " layer=" +
                    renderer.gameObject.layer + ".");
                enabled = false;
                return;
            }

            CountDown();
        }

        private void CountDown()
        {
            _remainingFrames--;
            if (_remainingFrames > 0)
            {
                return;
            }
            Plugin.Log.LogWarning(
                "Timed out waiting for visible local SkinEdit placement " +
                _placementName + " on " + gameObject.name +
                (string.IsNullOrEmpty(_lastFitFailure) ? "." : ": " + _lastFitFailure + "."));
            enabled = false;
        }
    }

    internal static class StandingOverlay
    {
        private const string UiObjectName = "BazaarSkinManagerStandingOverlayUI";
        private const string WorldObjectName = "BazaarSkinManagerStandingOverlayWorld";
        private const string DragonsSkeletonName = "Skin_DRA_01a Skeleton";

        internal static bool IsDragonsSkinEdit(RuntimePack pack)
        {
            return pack != null && pack.IsTargetHero("Hero8");
        }

        internal static SkeletonRenderer FindDragonsSkinEditSkeleton(Transform placement)
        {
            if (placement == null)
            {
                return null;
            }

            // The verified SkinEdit placements have one body with this name.
            // Descendant particle renderers (including Glow_1) are not body geometry.
            SkeletonRenderer[] bodies = placement
                .GetComponentsInChildren<SkeletonRenderer>(true)
                .Where(skeleton => skeleton != null &&
                    string.Equals(skeleton.name, DragonsSkeletonName, StringComparison.Ordinal) &&
                    skeleton.GetComponent<MeshRenderer>() != null)
                .Take(2)
                .ToArray();
            return bodies.Length == 1 ? bodies[0] : null;
        }

        internal static bool TryAttachDragonsSkinEdit(
            Transform placement, Sprite sprite, string placementName, RuntimePack pack)
        {
            string failure;
            return TryAttachDragonsSkinEdit(placement, sprite, placementName, pack, out failure);
        }

        internal static bool TryAttachDragonsSkinEdit(Transform placement, Sprite sprite,
            string placementName, RuntimePack pack, out string failure)
        {
            failure = null;
            if (placement == null || sprite == null || !placement.gameObject.activeInHierarchy)
            {
                failure = "the exact placement is not active";
                return false;
            }
            WorldStandingOverlayMarker existing =
                placement.GetComponentInChildren<WorldStandingOverlayMarker>(true);
            if (existing != null && existing.SkinEditBody != null)
            {
                return true;
            }

            SkeletonRenderer skeleton = FindDragonsSkinEditSkeleton(placement);
            if (skeleton == null || !skeleton.isActiveAndEnabled || skeleton.Skeleton == null)
            {
                failure = "the Dragons body skeleton is not initialized";
                return false;
            }
            MeshRenderer body = skeleton.GetComponent<MeshRenderer>();
            if (!body.enabled || body.forceRenderingOff)
            {
                failure = "the Dragons mesh renderer is hidden";
                return false;
            }

            bool useScreenProjection = string.Equals(
                placementName, "MainMenu", StringComparison.Ordinal);
            Rect nativeRect = default(Rect);
            Camera camera = null;
            Vector3 localPosition = Vector3.zero;
            float localScale = 1f;
            if (useScreenProjection)
            {
                camera = FindSkinEditCamera(body, out nativeRect);
                if (camera == null)
                {
                    failure = "no render camera can frame the menu body";
                    return false;
                }
            }
            else
            {
                // Combat and day changes move the body through a render camera.
                // Keep the replacement in the body's own XY plane so it follows
                // that camera and its scale, including during the transition.
                MeshFilter filter = body.GetComponent<MeshFilter>();
                Mesh mesh = filter == null ? null : filter.sharedMesh;
                if (mesh == null || mesh.vertexCount == 0 ||
                    !TryFitSkinEditMesh(mesh.bounds, sprite.bounds,
                        out localPosition, out localScale))
                {
                    failure = "the live Spine mesh has no usable character bounds";
                    return false;
                }
            }

            var overlay = new GameObject(
                WorldObjectName, typeof(SpriteRenderer), typeof(WorldStandingOverlayMarker));
            overlay.layer = body.gameObject.layer;
            Transform target = overlay.transform;
            target.SetParent(body.transform, false);

            SpriteRenderer replacement = overlay.GetComponent<SpriteRenderer>();
            replacement.sprite = sprite;
            replacement.sortingLayerID = body.sortingLayerID;
            replacement.sortingOrder = body.sortingOrder + 1;
            Rect fitted = default(Rect);
            if (useScreenProjection)
            {
                target.position = body.bounds.center;
                target.rotation = camera.transform.rotation;
                if (!FitSkinEditSprite(replacement, camera, nativeRect, placementName,
                        pack.ScaleMultiplier("standing_overlay"), out fitted))
                {
                    failure = "the projected menu sprite cannot fit inside the viewport";
                    overlay.SetActive(false);
                    UnityEngine.Object.Destroy(overlay);
                    return false;
                }
            }
            else
            {
                target.localPosition = localPosition;
                target.localScale = new Vector3(localScale, localScale, localScale);
            }

            var marker = overlay.GetComponent<WorldStandingOverlayMarker>();
            marker.SkinEditBody = body;
            marker.SkinEditSkeleton = skeleton;
            marker.SkinEditSprite = replacement;
            marker.OriginalForceRenderingOff = body.forceRenderingOff;
            marker.SyncSkinEditFade();
            body.forceRenderingOff = true;

            RuntimeDiagnostics.ReportReplacement(
                "standing_overlay", "SkinEdit body " + placementName + " -> " +
                HierarchyName(body.transform));
            string fit = useScreenProjection
                ? " camera=" + camera.name + " native=" + nativeRect.size +
                    " overlay=" + fitted.size + " viewport=" + camera.pixelRect.size
                : " fitted to the native mesh plane; localScale=" + localScale.ToString("F3") +
                    " alpha=" + skeleton.Skeleton.A.ToString("F3");
            Plugin.Log.LogInfo(
                "Fitted Dragons standing overlay " + placementName +
                ": body=" + body.name + fit + ".");
            return true;
        }

        internal static bool TryFitSkinEditMesh(Bounds native, Bounds sprite,
            out Vector3 position, out float scale)
        {
            position = Vector3.zero;
            scale = 0f;
            if (!(native.size.x > 0.001f) || !(native.size.y > 0.001f) ||
                !(sprite.size.x > 0.001f) || !(sprite.size.y > 0.001f) ||
                float.IsInfinity(native.size.x) || float.IsInfinity(native.size.y))
            {
                return false;
            }

            // A square or unusually tall pose still shrinks inside both sides
            // of the native character's bounds; keep the bottom on its anchor.
            scale = Mathf.Min(native.size.x / sprite.size.x, native.size.y / sprite.size.y);
            position = new Vector3(
                native.center.x - sprite.center.x * scale,
                native.min.y - sprite.min.y * scale,
                native.center.z);
            return true;
        }

        private static Camera FindSkinEditCamera(Renderer body, out Rect projected)
        {
            Camera best = null;
            projected = default(Rect);
            foreach (Camera camera in Camera.allCameras)
            {
                if (camera == null || !camera.isActiveAndEnabled ||
                    (camera.cullingMask & (1 << body.gameObject.layer)) == 0 ||
                    (best != null && camera.depth <= best.depth))
                {
                    continue;
                }

                Rect bodyRect;
                if (TryProjectRectangle(camera, body.bounds, out bodyRect) &&
                    bodyRect.width > 2f && bodyRect.height > 2f &&
                    camera.pixelRect.Overlaps(bodyRect) &&
                    camera.pixelRect.Contains(bodyRect.center))
                {
                    best = camera;
                    projected = bodyRect;
                }
            }
            return best;
        }

        private static bool FitSkinEditSprite(SpriteRenderer sprite, Camera camera,
            Rect native, string placementName, float multiplier, out Rect final)
        {
            final = default(Rect);
            Rect unitRect;
            if (!TryProjectRectangle(camera, sprite.bounds, out unitRect))
            {
                return false;
            }

            Rect viewport = camera.pixelRect;
            float maxWidth = viewport.width * 0.76f;
            float maxHeight = viewport.height * 0.80f;
            float scale = Mathf.Min(
                Mathf.Min(native.width * multiplier, maxWidth) / unitRect.width,
                Mathf.Min(native.height * multiplier, maxHeight) / unitRect.height);
            if (!(scale > 0f) || float.IsInfinity(scale))
            {
                return false;
            }

            Transform target = sprite.transform;
            bool mirrored = target.parent.localToWorldMatrix.determinant < 0f;
            target.localScale = new Vector3(mirrored ? -scale : scale, scale, scale);
            Rect fitted;
            if (!TryProjectRectangle(camera, sprite.bounds, out fitted))
            {
                return false;
            }

            float halfWidth = fitted.width * 0.5f;
            if (fitted.width > maxWidth + 1f || fitted.height > maxHeight + 1f)
            {
                return false;
            }
            float center = Mathf.Clamp(native.center.x,
                viewport.xMin + halfWidth, viewport.xMax - halfWidth);
            float bottom = Mathf.Clamp(native.yMin,
                viewport.yMin, viewport.yMax - fitted.height);
            Vector3 anchor = camera.WorldToScreenPoint(target.position);
            Vector3 shifted = anchor + new Vector3(
                center - fitted.center.x, bottom - fitted.yMin, 0f);
            target.position += camera.ScreenToWorldPoint(shifted) -
                camera.ScreenToWorldPoint(anchor);

            return TryProjectRectangle(camera, sprite.bounds, out final) &&
                final.width <= maxWidth + 2f && final.height <= maxHeight + 2f &&
                final.xMin >= viewport.xMin - 2f && final.xMax <= viewport.xMax + 2f &&
                final.yMin >= viewport.yMin - 2f && final.yMax <= viewport.yMax + 2f;
        }

        private static bool TryProjectRectangle(Camera camera, Bounds bounds, out Rect rectangle)
        {
            Vector3 min = bounds.min;
            Vector3 max = bounds.max;
            float left = float.PositiveInfinity;
            float bottom = float.PositiveInfinity;
            float right = float.NegativeInfinity;
            float top = float.NegativeInfinity;
            rectangle = default(Rect);
            for (int index = 0; index < 8; index++)
            {
                Vector3 point = camera.WorldToScreenPoint(new Vector3(
                    (index & 1) == 0 ? min.x : max.x,
                    (index & 2) == 0 ? min.y : max.y,
                    (index & 4) == 0 ? min.z : max.z));
                if (!(point.z > camera.nearClipPlane) || point.z >= camera.farClipPlane ||
                    float.IsNaN(point.x) || float.IsInfinity(point.x) ||
                    float.IsNaN(point.y) || float.IsInfinity(point.y))
                {
                    return false;
                }

                left = Mathf.Min(left, point.x);
                right = Mathf.Max(right, point.x);
                bottom = Mathf.Min(bottom, point.y);
                top = Mathf.Max(top, point.y);
            }
            rectangle = Rect.MinMaxRect(left, bottom, right, top);
            return rectangle.width > 0.01f && rectangle.height > 0.01f;
        }

        public static void AttachToGraphic(
            Graphic graphic,
            Sprite sprite,
            string source,
            RuntimePack pack = null)
        {
            if (graphic == null || sprite == null)
            {
                return;
            }

            Transform existing = graphic.transform.Find(UiObjectName);
            if (existing != null)
            {
                Image existingImage = existing.GetComponent<Image>();
                if (existingImage != null)
                {
                    existingImage.sprite = sprite;
                }
                existing.gameObject.SetActive(true);
                graphic.enabled = false;
                return;
            }

            var overlay = new GameObject(
                UiObjectName,
                typeof(RectTransform),
                typeof(CanvasRenderer),
                typeof(Image),
                typeof(UiStandingOverlayMarker));
            RectTransform rect = overlay.GetComponent<RectTransform>();
            rect.SetParent(graphic.rectTransform, false);
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
            rect.offsetMin = Vector2.zero;
            rect.offsetMax = Vector2.zero;
            rect.localScale = Vector3.one;
            rect.SetAsLastSibling();

            Image image = overlay.GetComponent<Image>();
            image.sprite = sprite;
            image.preserveAspect = true;
            image.raycastTarget = false;

            UiStandingOverlayMarker marker =
                overlay.GetComponent<UiStandingOverlayMarker>();
            marker.OriginalGraphic = graphic;
            marker.OriginalEnabled = graphic.enabled;
            marker.OriginalColor = graphic.color;
            graphic.enabled = false;

            RuntimeDiagnostics.ReportReplacement(
                "standing_overlay",
                source + " -> " + HierarchyName(graphic.transform));
        }

        public static void RemoveFromGraphic(Graphic graphic)
        {
            if (graphic == null)
            {
                return;
            }

            Transform existing = graphic.transform.Find(UiObjectName);
            if (existing == null)
            {
                return;
            }

            UiStandingOverlayMarker marker =
                existing.GetComponent<UiStandingOverlayMarker>();
            if (marker != null && marker.OriginalGraphic != null)
            {
                marker.OriginalGraphic.enabled = marker.OriginalEnabled;
                marker.OriginalGraphic.color = marker.OriginalColor;
            }
            UnityEngine.Object.Destroy(existing.gameObject);
        }

        public static bool HasGraphicOverlay(Graphic graphic)
        {
            return graphic != null &&
                graphic.transform.Find(UiObjectName) != null;
        }

        public static bool TryGetGraphicOriginalState(
            Graphic graphic,
            out bool enabled,
            out Color color)
        {
            enabled = graphic != null && graphic.enabled;
            color = graphic == null ? Color.white : graphic.color;
            if (graphic == null)
            {
                return false;
            }

            Transform existing = graphic.transform.Find(UiObjectName);
            UiStandingOverlayMarker marker = existing == null
                ? null
                : existing.GetComponent<UiStandingOverlayMarker>();
            if (marker == null)
            {
                return false;
            }

            enabled = marker.OriginalEnabled;
            color = marker.OriginalColor;
            return true;
        }

        public static void AttachToWorld(
            GameObject root,
            Sprite sprite,
            string slot,
            string source,
            RuntimePack pack = null)
        {
            if (root == null || sprite == null ||
                root.transform.Find(WorldObjectName) != null)
            {
                return;
            }

            Renderer[] renderers = root.GetComponentsInChildren<Renderer>(true);
            Renderer[] visibleRenderers = renderers
                .Where(renderer => renderer != null)
                .ToArray();

            Bounds bounds = new Bounds(root.transform.position, Vector3.zero);
            bool hasBounds = false;
            foreach (Renderer renderer in visibleRenderers)
            {
                if (!hasBounds)
                {
                    bounds = renderer.bounds;
                    hasBounds = true;
                }
                else
                {
                    bounds.Encapsulate(renderer.bounds);
                }
            }

            var overlay = new GameObject(
                WorldObjectName,
                typeof(SpriteRenderer),
                typeof(WorldStandingOverlayMarker));
            overlay.layer = root.layer;
            Transform transform = overlay.transform;
            transform.SetParent(root.transform, false);

            SpriteRenderer spriteRenderer = overlay.GetComponent<SpriteRenderer>();
            spriteRenderer.sprite = sprite;
            RuntimePack resolvedPack = pack ?? Plugin.ActivePack;
            float scaleMultiplier = resolvedPack == null
                ? 1f
                : resolvedPack.ScaleMultiplier(slot);
            if (visibleRenderers.Length > 0)
            {
                Renderer top = visibleRenderers
                    .OrderBy(renderer => renderer.sortingOrder)
                    .Last();
                spriteRenderer.sortingLayerID = top.sortingLayerID;
                spriteRenderer.sortingOrder = top.sortingOrder + 1;
            }

            if (hasBounds && bounds.size.y > 0.001f)
            {
                transform.position = bounds.center;
                float inheritedScale = Math.Abs(root.transform.lossyScale.y);
                if (inheritedScale < 0.001f)
                {
                    inheritedScale = 1f;
                }
                float scale = bounds.size.y /
                    Math.Max(0.001f, sprite.bounds.size.y * inheritedScale);
                scale *= scaleMultiplier;
                transform.localScale = Vector3.one * scale;

                // Native Spine bounds differ substantially between heroes.
                // The optional pack multiplier keeps the existing bounds-fit
                // algorithm and changes only the authored composition scale.
                // Anchor the enlarged replacement to the native lower edge so
                // it grows upward instead of sinking into the menu controls.
                float replacementHeight =
                    sprite.bounds.size.y * inheritedScale * scale;
                transform.position += Vector3.up *
                    ((replacementHeight - bounds.size.y) * 0.5f);
            }
            else if (hasBounds && bounds.size.z > 0.001f)
            {
                // PvpScreen's Spine mesh has zero world-space Y extent, but
                // its final upright appearance is produced by the transition
                // camera projection rather than by a reusable XY transform.
                // Face the flat replacement directly at the camera that
                // renders this layer and preserve the native mesh's projected
                // screen height.
                float screenHeight;
                Camera renderCamera =
                    FindBestRenderCamera(bounds, root.layer, out screenHeight);
                if (renderCamera != null && screenHeight > 0.5f)
                {
                    // Keep this object parented to the exact Spine placement.
                    // The verified 0.4.5-0.4.7 implementation relies on that
                    // hierarchy for transition/vortex occlusion and cleanup.
                    // Detaching it makes the sprite render above the vortex
                    // and survive into the board as a screen-sized overlay.
                    transform.position = bounds.center;
                    transform.rotation = renderCamera.transform.rotation;
                    transform.localScale = Vector3.one;

                    // Measure the replacement after its real parent transform
                    // and billboard rotation have been applied. Dividing by a
                    // single root lossy-scale component made flat Spine roots
                    // several times too small because their scale is strongly
                    // anisotropic.
                    float replacementScreenHeight;
                    ProjectedHeight(
                        renderCamera,
                        spriteRenderer.bounds,
                        out replacementScreenHeight);
                    float targetScreenHeight = Math.Min(
                        screenHeight * scaleMultiplier,
                        renderCamera.pixelHeight * 0.82f);
                    float scale = targetScreenHeight /
                        Math.Max(0.5f, replacementScreenHeight);
                    bool mirroredParent =
                        root.transform.localToWorldMatrix.determinant < 0f;
                    transform.localScale = new Vector3(
                        mirroredParent ? -scale : scale,
                        scale,
                        scale);

                    // Match the projected lower edge instead of applying the
                    // old fixed 17%-of-screen lift.  SkinEdit placements use
                    // hero-specific pivots, so a constant center offset can
                    // leave a replacement visibly higher than the native art
                    // even when both projected heights match.
                    float nativeBottom;
                    float nativeTop;
                    float replacementBottom;
                    float replacementTop;
                    ProjectedVerticalBounds(
                        renderCamera,
                        bounds,
                        out nativeBottom,
                        out nativeTop);
                    ProjectedVerticalBounds(
                        renderCamera,
                        spriteRenderer.bounds,
                        out replacementBottom,
                        out replacementTop);
                    Vector3 projectedCenter =
                        renderCamera.WorldToScreenPoint(transform.position);
                    Vector3 shiftedCenter = projectedCenter;
                    float bottomOffset = nativeBottom - replacementBottom;
                    shiftedCenter.y += bottomOffset;
                    Vector3 worldOffset =
                        renderCamera.ScreenToWorldPoint(shiftedCenter) -
                        renderCamera.ScreenToWorldPoint(projectedCenter);
                    transform.position += worldOffset;
                    Plugin.Log.LogInfo(
                        "Billboarded XZ SkinEdit overlay through camera " +
                        renderCamera.name + ": nativeScreenHeight=" +
                        screenHeight.ToString("F2") + " targetScreenHeight=" +
                        targetScreenHeight.ToString("F2") +
                        " replacementUnitHeight=" +
                        replacementScreenHeight.ToString("F2") + " scale=" +
                        scale.ToString("F3") + " nativeBottom=" +
                        nativeBottom.ToString("F2") +
                        " replacementBottom=" +
                        replacementBottom.ToString("F2") +
                        " bottomScreenOffset=" +
                        bottomOffset.ToString("F2") +
                        " mirrorCompensated=" + mirroredParent + ".");
                }
                else
                {
                    transform.position = bounds.center;
                    transform.localScale = Vector3.one;
                    Plugin.Log.LogWarning(
                        "No active camera could project the XZ SkinEdit " +
                        "overlay on layer " + root.layer + ".");
                }
            }
            else
            {
                transform.localPosition = Vector3.zero;
                transform.localScale = Vector3.one;
            }

            WorldStandingOverlayMarker marker =
                overlay.GetComponent<WorldStandingOverlayMarker>();
            marker.PreservedRenderers = visibleRenderers;
            marker.OriginalEnabled = visibleRenderers
                .Select(renderer => renderer.enabled)
                .ToArray();
            foreach (Renderer renderer in visibleRenderers)
            {
                renderer.enabled = false;
            }

            RuntimeDiagnostics.ReportReplacement(
                slot,
                source + " -> " + HierarchyName(root.transform));
        }

        public static bool HasWorldOverlay(GameObject root)
        {
            return root != null &&
                root.GetComponentInChildren<WorldStandingOverlayMarker>(true) != null;
        }

        public static void RemoveFromWorld(GameObject root)
        {
            if (root == null)
            {
                return;
            }

            WorldStandingOverlayMarker marker =
                root.GetComponentInChildren<WorldStandingOverlayMarker>(true);
            if (marker == null)
            {
                return;
            }

            marker.Restore();
            UnityEngine.Object.Destroy(marker.gameObject);
        }

        public static void RemoveAll()
        {
            foreach (UiStandingOverlayMarker marker in
                Resources.FindObjectsOfTypeAll<UiStandingOverlayMarker>())
            {
                if (marker != null)
                {
                    RemoveFromGraphic(marker.OriginalGraphic);
                }
            }

            foreach (WorldStandingOverlayMarker marker in
                Resources.FindObjectsOfTypeAll<WorldStandingOverlayMarker>())
            {
                if (marker != null)
                {
                    marker.Restore();
                    UnityEngine.Object.Destroy(marker.gameObject);
                }
            }
        }

        private static string HierarchyName(Transform transform)
        {
            if (transform == null)
            {
                return "<null>";
            }

            string value = transform.name;
            Transform current = transform.parent;
            int remaining = 3;
            while (current != null && remaining-- > 0)
            {
                value = current.name + "/" + value;
                current = current.parent;
            }
            return value;
        }

        private static Camera FindBestRenderCamera(
            Bounds bounds,
            int layer,
            out float bestHeight)
        {
            Camera best = null;
            bestHeight = 0f;
            foreach (Camera camera in Camera.allCameras)
            {
                if (camera == null || !camera.enabled ||
                    (camera.cullingMask & (1 << layer)) == 0)
                {
                    continue;
                }

                float height;
                if (ProjectedHeight(camera, bounds, out height) &&
                    height > bestHeight)
                {
                    best = camera;
                    bestHeight = height;
                }
            }
            return best;
        }

        private static bool ProjectedHeight(
            Camera camera,
            Bounds bounds,
            out float height)
        {
            float minY;
            float maxY;
            bool projected = ProjectedVerticalBounds(
                camera,
                bounds,
                out minY,
                out maxY);
            height = projected ? maxY - minY : 0f;
            return projected && height > 0f;
        }

        private static bool ProjectedVerticalBounds(
            Camera camera,
            Bounds bounds,
            out float minY,
            out float maxY)
        {
            Vector3 min = bounds.min;
            Vector3 max = bounds.max;
            Vector3[] corners =
            {
                new Vector3(min.x, min.y, min.z),
                new Vector3(min.x, min.y, max.z),
                new Vector3(min.x, max.y, min.z),
                new Vector3(min.x, max.y, max.z),
                new Vector3(max.x, min.y, min.z),
                new Vector3(max.x, min.y, max.z),
                new Vector3(max.x, max.y, min.z),
                new Vector3(max.x, max.y, max.z)
            };
            minY = float.PositiveInfinity;
            maxY = float.NegativeInfinity;
            int visibleCorners = 0;
            foreach (Vector3 corner in corners)
            {
                Vector3 screen = camera.WorldToScreenPoint(corner);
                if (screen.z <= 0f)
                {
                    continue;
                }
                visibleCorners++;
                minY = Math.Min(minY, screen.y);
                maxY = Math.Max(maxY, screen.y);
            }
            if (visibleCorners == 0)
            {
                minY = 0f;
                maxY = 0f;
                return false;
            }
            return maxY > minY;
        }
    }
}
