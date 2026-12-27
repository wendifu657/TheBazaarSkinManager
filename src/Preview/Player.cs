using System;
using System.IO;
using System.Collections.Generic;
using Spine;
using BazaarSkinManager.TheBazaar;
using System.Globalization;

public sealed class PreviewAtlasLoader : TextureLoader {
    public void Load(AtlasPage page, string path) { }
    public void Unload(object texture) { }
}

public static class LeaderMotionPreview {
    private const int Size = 1024;
    private static int Channels = 3;
    private const int Fps = 20;
    private static readonly int[] Quad = {0, 1, 2, 2, 3, 0};

    private sealed class Piece {
        public float[] XY, Uv;
        public int[] Triangles;
        public int Count;
        public float R, G, B, A;
        public BlendMode Blend;
        public bool Effect;
    }

    private sealed class Bounds {
        public float Left = float.PositiveInfinity, Right = float.NegativeInfinity;
        public float Bottom = float.PositiveInfinity, Top = float.NegativeInfinity;
        public void Include(float[] xy) {
            for (int i = 0; i < xy.Length; i += 2) {
                Left = Math.Min(Left, xy[i]);
                Right = Math.Max(Right, xy[i]);
                Bottom = Math.Min(Bottom, xy[i + 1]);
                Top = Math.Max(Top, xy[i + 1]);
            }
        }
    }

    // Backend receives an existing package and a downsampled RGBA atlas on stdin.
    // No game process, file output or persistent frame cache is involved.
    public static int Main(string[] args) {
        try {
            System.Reflection.Assembly.LoadFrom(args[0]);
            Play(args[1], args[2], args[3], int.Parse(args[4]), int.Parse(args[5]), args);
            return 0;
        } catch (Exception e) {
            Console.Error.WriteLine(e.Message);
            return 1;
        }
    }

    private static readonly System.Text.RegularExpressions.Regex Effects =
        new System.Text.RegularExpressions.Regex(@"^(?:ef(?:_|\d)|effect|eff_|ex_bg_|bg_|fx_|s_ef|hanabira)",
            System.Text.RegularExpressions.RegexOptions.IgnoreCase);

    [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
    private static void Play(string json, string atlas, string name, int width, int height, string[] args) {
        bool measure = args.Length == 7 && args[6] == "--bounds";
        bool board = args.Length == 10 && args[6] == "--board";
        if (board || (args.Length == 7 && args[6] == "--rgba")) Channels = 4;
        if (width < 1 || height < 1 || width > 4096 || height > 4096)
            throw new InvalidDataException("Texture dimensions");
        byte[] texture = measure ? null : new BinaryReader(Console.OpenStandardInput()).ReadBytes(width * height * 4);
        if (!measure && texture.Length != width * height * 4) throw new InvalidDataException("Incomplete texture");
        SkeletonData data;
        using (var reader = File.OpenText(atlas))
            data = new SkeletonJson(new Atlas(reader, Path.GetDirectoryName(atlas), new PreviewAtlasLoader())).ReadSkeletonData(json);
        var clip = data.FindAnimation(name);
        if (clip == null) throw new InvalidDataException("Missing action " + name);
        if (board) {
            Poster(data, clip, texture, width, height, args);
            return;
        }
        var bounds = new Bounds();
        var fallback = new Bounds();
        var skeleton = new Skeleton(data);
        var state = new AnimationState(new AnimationStateData(data));
        state.SetAnimation(0, clip, false);
        float duration = Math.Max(1f / Fps, clip.Duration);
        if (!float.IsFinite(duration) || duration > 120) throw new InvalidDataException("Invalid animation duration");
        // A constant camera throughout the motion, excluding wide particle effects.
        for (int i = 0; i <= 12; i++) {
            if (i > 0) { state.Update(duration / 12); skeleton.Update(duration / 12); }
            state.Apply(skeleton);
            skeleton.UpdateWorldTransform(Skeleton.Physics.Update);
            foreach (var part in Collect(skeleton)) {
                if (part.A <= 0.10f) continue;
                fallback.Include(part.XY);
                if (!part.Effect && part.Blend == BlendMode.Normal) bounds.Include(part.XY);
            }
        }
        if (float.IsInfinity(bounds.Left)) bounds = fallback;
        float scale = (Size * (388f / 420f)) / Math.Max(bounds.Right - bounds.Left, bounds.Top - bounds.Bottom);
        if (!float.IsFinite(scale) || scale <= 0) throw new InvalidDataException("No visible attachments");
        if (measure) {
            using (var output = new BinaryWriter(Console.OpenStandardOutput())) {
                output.Write(bounds.Left);
                output.Write(bounds.Bottom);
                output.Write(bounds.Right);
                output.Write(bounds.Top);
            }
            return;
        }
        float cx = (bounds.Right + bounds.Left) / 2;
        float cy = (bounds.Top + bounds.Bottom) / 2;
        int count = Math.Min(160, (int)Math.Ceiling(duration * Fps));
        float step = duration / count;
        skeleton = new Skeleton(data);
        state = new AnimationState(new AnimationStateData(data));
        state.SetAnimation(0, clip, false);
        var background = new byte[Size * Size * Channels];
        if (Channels == 3) Background(background);
        var pixels = new byte[background.Length];
        using (var output = new BinaryWriter(Console.OpenStandardOutput())) {
            output.Write(Size);
            output.Write(count);
            output.Write(step);
            output.Write(scale);
            output.Write(cx);
            output.Write(cy);
            for (int i = 0; i < count; i++) {
                if (i > 0) { state.Update(step); skeleton.Update(step); }
                state.Apply(skeleton);
                skeleton.UpdateWorldTransform(Skeleton.Physics.Update);
                Array.Copy(background, pixels, background.Length);
                foreach (var part in Collect(skeleton))
                    Draw(pixels, texture, width, height, part, cx, cy, scale);
                if (Channels == 4) Unpremultiply(pixels);
                output.Write(pixels);
            }
        }
    }

    private static List<Piece> Collect(Skeleton skeleton) {
        var stack = new List<Piece>();
        var clipping = new SkeletonClipping();
        foreach (Slot slot in skeleton.DrawOrder) {
            if (slot.Attachment is ClippingAttachment mask && slot.Bone.Active) {
                clipping.ClipStart(slot, mask);
                continue;
            }
            if (slot.Bone.Active && slot.A > 0.003f) {
                Piece part = null;
                if (slot.Attachment is RegionAttachment region && region.A > 0.003f) {
                    var xy = new float[8];
                    region.ComputeWorldVertices(slot, xy, 0, 2);
                    part = new Piece { XY=xy, Uv=region.UVs, Triangles=Quad, Count=Quad.Length,
                        R=region.R, G=region.G, B=region.B, A=region.A };
                } else if (slot.Attachment is MeshAttachment mesh && mesh.A > 0.003f) {
                    var xy = new float[mesh.WorldVerticesLength];
                    mesh.ComputeWorldVertices(slot, xy);
                    part = new Piece { XY=xy, Uv=mesh.UVs, Triangles=mesh.Triangles, Count=mesh.Triangles.Length,
                        R=mesh.R, G=mesh.G, B=mesh.B, A=mesh.A };
                }
                if (part != null && part.Uv != null) {
                    if (clipping.IsClipping) {
                        clipping.ClipTriangles(part.XY, part.Triangles, part.Count, part.Uv);
                        part.XY = clipping.ClippedVertices.ToArray();
                        part.Uv = clipping.ClippedUVs.ToArray();
                        part.Triangles = clipping.ClippedTriangles.ToArray();
                        part.Count = part.Triangles.Length;
                    }
                    // Sequence attachments may replace their UV array on a later frame.
                    part.Uv = (float[])part.Uv.Clone();
                    part.R *= skeleton.R * slot.R;
                    part.G *= skeleton.G * slot.G;
                    part.B *= skeleton.B * slot.B;
                    part.A *= skeleton.A * slot.A;
                    part.Blend = slot.Data.BlendMode;
                    part.Effect = Effects.IsMatch(slot.Data.Name);
                    if (part.Count != 0) stack.Add(part);
                }
            }
            clipping.ClipEnd(slot);
        }
        clipping.ClipEnd();
        return stack;
    }

    private static void Unpremultiply(byte[] pixels) {
        for (int i=0; i<pixels.Length; i+=4) {
            int a = pixels[i+3];
            if (a == 0 || a == 255) continue;
            for (int j=0; j<3; j++)
                pixels[i+j] = (byte)Math.Min(255, (pixels[i+j]*255 + a/2)/a);
        }
    }

    // Render a single fallback through the same arch clipper used in the plugin.
    private static void Poster(SkeletonData data, Spine.Animation clip, byte[] texture,
        int width, int height, string[] args) {
        float cx = float.Parse(args[7], CultureInfo.InvariantCulture);
        float cy = float.Parse(args[8], CultureInfo.InvariantCulture);
        float span = float.Parse(args[9], CultureInfo.InvariantCulture);
        var geometry = new PortraitGeometry(cx, cy, span);
        var rig = new Skeleton(data);
        var state = new AnimationState(new AnimationStateData(data));
        state.SetAnimation(0, clip, true);
        var pixels = new byte[Size * Size * 4];
        for (int i=0; i<8; i++) {
            float dt = i == 0 ? 0 : clip.Duration / 8;
            state.Update(dt);
            rig.Update(dt);
            state.Apply(rig);
            rig.UpdateWorldTransform(Skeleton.Physics.Update);
            int total = 0;
            geometry.Draw(rig, (xy, uv, n, triangles, length, r, g, b, a) => {
                total += n;
                if (total > 65534) throw new InvalidDataException("Portrait mesh too large");
                Draw(pixels, texture, width, height, new Piece { XY=xy, Uv=uv,
                    Triangles=triangles, Count=length, R=r,G=g,B=b,A=a },
                    cx,cy,Size/span);
            });
            for (int k=3; k<pixels.Length; k+=4) {
                if (pixels[k] < 8) continue;
                Unpremultiply(pixels);
                using (var stream = Console.OpenStandardOutput())
                    stream.Write(pixels,0,pixels.Length);
                return;
            }
        }
        throw new InvalidDataException("No visible portrait");
    }

    private static void Background(byte[] pixels) {
        for (int i = 0; i < pixels.Length; i += 3) {
            pixels[i] = 16;
            pixels[i + 1] = 25;
            pixels[i + 2] = 36;
        }
    }

    private static void Draw(byte[] pixels, byte[] tex, int width, int height, Piece part, float cx, float cy, float scale) {
        var pos = new float[part.XY.Length];
        for (int i = 0; i < pos.Length; i += 2) {
            pos[i] = (part.XY[i] - cx) * scale + Size * 0.5f;
            pos[i + 1] = (cy - part.XY[i + 1]) * scale + Size * 0.5f;
        }
        for (int off = 0; off < part.Count; off += 3) {
            int ia = part.Triangles[off] * 2, ib = part.Triangles[off + 1] * 2, ic = part.Triangles[off + 2] * 2;
            float ax = pos[ia], ay = pos[ia + 1], bx = pos[ib], by = pos[ib + 1], x0 = pos[ic], y0 = pos[ic + 1];
            float area = (by - y0) * (ax - x0) + (x0 - bx) * (ay - y0);
            if (Math.Abs(area) < 0.0001f) continue;
            float inv = 1 / area;
            int l = Math.Max(0, (int)Math.Floor(Math.Min(ax, Math.Min(bx, x0))));
            int r = Math.Min(Size - 1, (int)Math.Ceiling(Math.Max(ax, Math.Max(bx, x0))));
            int t = Math.Max(0, (int)Math.Floor(Math.Min(ay, Math.Min(by, y0))));
            int b = Math.Min(Size - 1, (int)Math.Ceiling(Math.Max(ay, Math.Max(by, y0))));
            float u0 = part.Uv[ic], v0 = part.Uv[ic + 1];
            float up = part.Uv[ia] - u0, uq = part.Uv[ib] - u0;
            float vp = part.Uv[ia + 1] - v0, vq = part.Uv[ib + 1] - v0;
            for (int y = t; y <= b; y++) {
                float dy = y + 0.5f - y0;
                for (int x = l; x <= r; x++) {
                    float dx = x + 0.5f - x0;
                    float a = ((by - y0) * dx + (x0 - bx) * dy) * inv;
                    float q = ((y0 - ay) * dx + (ax - x0) * dy) * inv;
                    if (a < -0.00001f || q < -0.00001f || a + q > 1.00001f) continue;
                    // Bilinear samples weighted by alpha keep transparent atlas edges clean.
                    float u = Math.Clamp((u0 + up * a + uq * q) * width - .5f, 0, width - 1);
                    float v = Math.Clamp((v0 + vp * a + vq * q) * height - .5f, 0, height - 1);
                    int i = (int)u, j = (int)v;
                    int tl = (j * width + i) * 4, tr = i + 1 < width ? tl + 4 : tl;
                    int row = j + 1 < height ? width * 4 : 0;
                    int bl = tl + row, br = tr + row, to = (y * Size + x) * Channels;
                    float fx = u - i, fy = v - j;
                    float p0 = (1 - fx) * (1 - fy) * tex[tl + 3], p1 = fx * (1 - fy) * tex[tr + 3];
                    float p2 = (1 - fx) * fy * tex[bl + 3], p3 = fx * fy * tex[br + 3];
                    float weight = p0 + p1 + p2 + p3;
                    float alpha = part.A * weight / 255;
                    if (alpha < 0.002f) continue;
                    float Channel(int k) => (tex[tl+k]*p0 + tex[tr+k]*p1 + tex[bl+k]*p2 + tex[br+k]*p3) / weight;
                    if (Channels == 4)
                        pixels[to+3] = Composite(pixels[to+3], 255, alpha, BlendMode.Normal);
                    pixels[to] = Composite(pixels[to], Channel(0) * part.R, alpha, part.Blend);
                    pixels[to + 1] = Composite(pixels[to + 1], Channel(1) * part.G, alpha, part.Blend);
                    pixels[to + 2] = Composite(pixels[to + 2], Channel(2) * part.B, alpha, part.Blend);
                }
            }
        }
    }

    private static byte Composite(byte old, float fresh, float alpha, BlendMode blend) {
        float composite;
        switch (blend) {
            case BlendMode.Additive: composite = old + fresh * alpha; break;
            case BlendMode.Multiply: composite = old * (1 - alpha + fresh * alpha / 255); break;
            case BlendMode.Screen: composite = old + (255 - old) * fresh * alpha / 255; break;
            default: composite = old + (fresh - old) * alpha; break;
        }
        return (byte)Math.Min(255, Math.Max(0, composite + 0.5f));
    }
}

