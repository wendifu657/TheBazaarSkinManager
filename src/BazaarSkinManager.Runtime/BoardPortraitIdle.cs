using System;
using System.IO;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.Rendering;

namespace BazaarSkinManager.TheBazaar
{
    internal sealed class BoardPortraitIdle
    {
        private const int MaximumFrameCount = 120;
        private const long MaximumSheetPixels = 16 * 1024 * 1024;
        private readonly BoardPortraitClip _clip;
        private readonly Texture2D _sheet;
        private readonly Texture2D _portrait;
        private readonly ManualLogSource _log;
        private readonly int _rows;
        private readonly int _destinationY;
        private double? _startedAt;
        private int _frame = -1;
        private bool _failed;

        private BoardPortraitIdle(
            BoardPortraitClip clip, Texture2D sheet, Texture2D portrait,
            Sprite sprite, ManualLogSource log)
        {
            _clip = clip;
            _sheet = sheet;
            _portrait = portrait;
            _rows = (clip.Frames + clip.Columns - 1) / clip.Columns;
            _destinationY = portrait.height - clip.Top - clip.Height;
            _log = log;
            Sprite = sprite;
        }

        private Sprite Sprite { get; }

        public static BoardPortraitIdle Load(
            string directory, BoardPortraitClip clip, Sprite original, ManualLogSource log)
        {
            if (original == null || clip == null)
            {
                return null;
            }
            if ((SystemInfo.copyTextureSupport & CopyTextureSupport.Basic) == 0)
            {
                throw new NotSupportedException("This graphics device cannot copy portrait frames.");
            }
            Texture2D originalTexture = original.texture;
            if (clip.Frames < 2 || clip.Frames > MaximumFrameCount ||
                clip.FramesPerSecond < 2 || clip.FramesPerSecond > 30 ||
                clip.Columns < 1 || clip.Columns > clip.Frames ||
                clip.Width < 1 || clip.Height < 1 || clip.X < 0 || clip.Top < 0 ||
                clip.X > originalTexture.width - clip.Width ||
                clip.Top > originalTexture.height - clip.Height)
            {
                throw new InvalidDataException("Board portrait animation has invalid frame bounds or timing.");
            }

            long width = (long)clip.Columns * clip.Width;
            long height = (long)((clip.Frames + clip.Columns - 1) / clip.Columns) * clip.Height;
            if (width > SystemInfo.maxTextureSize || height > SystemInfo.maxTextureSize ||
                width * height > MaximumSheetPixels)
            {
                throw new InvalidDataException("Board portrait animation sheet is too large.");
            }
            string path = Path.GetFullPath(Path.Combine(directory, clip.Sheet));
            string prefix = Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
                !string.Equals(Path.GetExtension(path), ".png", StringComparison.OrdinalIgnoreCase))
            {
                throw new InvalidDataException("Board portrait animation sheet must be a PNG in the pack.");
            }
            byte[] bytes = ReadPng(path, (int)width, (int)height);
            Texture2D sheet = null;
            Texture2D portrait = null;
            Sprite sprite = null;
            try
            {
                sheet = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                if (!sheet.LoadImage(bytes, true) || sheet.width != width ||
                    sheet.height != height || sheet.graphicsFormat != originalTexture.graphicsFormat)
                {
                    throw new InvalidDataException("Board portrait animation has an incompatible texture format.");
                }
                portrait = UnityEngine.Object.Instantiate(originalTexture);
                portrait.name = "BazaarSkinManager/portrait_gameplay_idle";
                Rect rect = original.rect;
                sprite = Sprite.Create(
                    portrait, rect, new Vector2(original.pivot.x / rect.width, original.pivot.y / rect.height),
                    original.pixelsPerUnit, 0, SpriteMeshType.FullRect);
                sprite.name = original.name;
                var player = new BoardPortraitIdle(clip, sheet, portrait, sprite, log);
                // Verify the region copy before returning a sprite to the game.
                player.CopyFrame(1);
                player.CopyFrame(0);
                UnityEngine.Object.DontDestroyOnLoad(sheet);
                UnityEngine.Object.DontDestroyOnLoad(portrait);
                UnityEngine.Object.DontDestroyOnLoad(sprite);
                log.LogInfo("Prepared board portrait animation: " +
                    clip.Frames + " frames at " + clip.FramesPerSecond + " fps.");
                return player;
            }
            catch
            {
                UnityEngine.Object.Destroy(sprite);
                UnityEngine.Object.Destroy(portrait);
                UnityEngine.Object.Destroy(sheet);
                throw;
            }
        }

        public Sprite Activate(Sprite fallback)
        {
            if (_failed)
            {
                return fallback;
            }
            if (!_startedAt.HasValue)
            {
                _startedAt = Time.unscaledTimeAsDouble;
                _log.LogInfo("Started board portrait animation.");
            }
            return Sprite;
        }

        public void Update()
        {
            if (!_startedAt.HasValue || _failed)
            {
                return;
            }
            double elapsed = Time.unscaledTimeAsDouble - _startedAt.Value;
            int frame = (int)(elapsed * _clip.FramesPerSecond % _clip.Frames);
            if (frame == _frame)
            {
                return;
            }
            try
            {
                CopyFrame(frame);
            }
            catch (Exception exception)
            {
                _failed = true;
                _log.LogWarning("Stopped board portrait animation: " + exception.Message);
            }
        }

        public void Dispose()
        {
            UnityEngine.Object.Destroy(Sprite);
            UnityEngine.Object.Destroy(_portrait);
            UnityEngine.Object.Destroy(_sheet);
        }

        private void CopyFrame(int frame)
        {
            int sourceX = (frame % _clip.Columns) * _clip.Width;
            // Atlas metadata and rows are top-down. Unity texture copies
            // address the rectangles from the bottom edge.
            int sourceY = (_rows - 1 - frame / _clip.Columns) * _clip.Height;
            Graphics.CopyTexture(_sheet, 0, 0, sourceX, sourceY, _clip.Width, _clip.Height,
                _portrait, 0, 0, _clip.X, _destinationY);
            _frame = frame;
        }

        private static byte[] ReadPng(string path, int width, int height)
        {
            using (FileStream stream = File.OpenRead(path))
            using (var reader = new BinaryReader(stream))
            {
                if (stream.Length < 24 || stream.Length > MaximumSheetPixels * 5 ||
                    reader.ReadUInt64() != 0x0A1A0A0D474E5089UL ||
                    reader.ReadUInt32() != 0x0D000000U ||
                    reader.ReadUInt32() != 0x52444849U ||
                    ReadBigEndian(reader) != width || ReadBigEndian(reader) != height)
                {
                    throw new InvalidDataException("Board portrait animation PNG header does not match its frame declaration.");
                }
                stream.Position = 0;
                return reader.ReadBytes((int)stream.Length);
            }
        }

        private static int ReadBigEndian(BinaryReader reader)
        {
            return (reader.ReadByte() << 24) | (reader.ReadByte() << 16) |
                (reader.ReadByte() << 8) | reader.ReadByte();
        }
    }
}

