using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using System.Text;

namespace CloudTv.Desktop.Services;

public sealed record SubtitleAlignmentResult(bool Success, double ShiftSeconds, double Confidence, string Message);

/// <summary>
/// Lightweight, dependency-free subtitle sync: asks the bundled mpv to dump
/// the first 10 minutes of audio at 8 kHz mono, estimates speech activity from
/// short-window RMS energy, then finds the global subtitle time shift with the
/// highest correlation to that activity. It is a best-effort global waveform
/// alignment (no per-line warping, no language model).
/// </summary>
public static class SubtitleAlignmentService
{
    public static readonly string[] FileTypes = [".srt", ".ass", ".ssa", ".vtt"];

    public static bool HasReadableCues(string path)
    {
        if (!FileTypes.Contains(Path.GetExtension(path), StringComparer.OrdinalIgnoreCase))
        {
            return false;
        }

        try
        {
            var file = new FileInfo(path);
            return file.Exists && file.Length > 0 && ReadCues(path).Any();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException)
        {
            return false;
        }
    }

    private const int AnalysisSampleRate = 8000;
    private const double AnalysisSecondsLimit = 600;
    private const double FrameSeconds = 0.05;
    private const double MaxSearchSeconds = 300;
    private const int CoarseEvery = 5;

    public static async Task<SubtitleAlignmentResult> AlignAsync(
        string mediaUrl,
        string subtitlePath,
        double mediaDurationSeconds,
        string storageRoot,
        double subtitleSpeed = 1,
        CancellationToken token = default)
    {
        var cues = await Task.Run(() => ReadCues(subtitlePath).OrderBy(cue => cue.Start).ToList(), token);
        if (cues.Count == 0)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "没有从字幕里读到时间轴（支持 SRT / VTT / ASS）。");
        }

        var limit = Math.Min(AnalysisSecondsLimit,
            mediaDurationSeconds > 0 ? mediaDurationSeconds : AnalysisSecondsLimit);
        if (limit < 20)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "视频太短，无法进行音频对齐。");
        }

        var mpv = MpvRuntime.Executable();
        var directory = Path.Combine(storageRoot, "alignment");
        Directory.CreateDirectory(directory);
        var wav = Path.Combine(directory, $"align-{Guid.NewGuid():N}.wav");
        try
        {
            await DumpAudioAsync(mpv, mediaUrl, wav, limit, token);
            var samples = ReadMono16Wav(wav, out var sampleRate);
            if (sampleRate != AnalysisSampleRate)
            {
                return new SubtitleAlignmentResult(false, 0, 0, $"音频采样率不符（{sampleRate} Hz）。");
            }

            return AlignSamples(samples, cues, limit, subtitleSpeed);
        }
        finally
        {
            try { File.Delete(wav); } catch { }
        }
    }

    private static async Task DumpAudioAsync(
        string mpvExe, string mediaUrl, string wavPath, double seconds, CancellationToken token)
    {
        var info = new ProcessStartInfo(mpvExe)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        foreach (var argument in new[]
                 {
                     "--no-config", "--no-video", "--vo=null", "--ao=pcm",
                     "--ao-pcm-file=" + wavPath,
                     "--ao-pcm-waveheader=yes",
                     "--audio-format=s16",
                     "--audio-samplerate=" + AnalysisSampleRate.ToString(CultureInfo.InvariantCulture),
                     "--end=" + seconds.ToString("0.###", CultureInfo.InvariantCulture),
                     "--really-quiet",
                     "--",
                     mediaUrl,
                 })
        {
            info.ArgumentList.Add(argument);
        }

        using var process = Process.Start(info)
                            ?? throw new InvalidOperationException("无法启动 mpv 提取音频。");
        ChildProcessJob.Attach(process);
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromMinutes(4));
        try
        {
            await process.WaitForExitAsync(timeout.Token);
        }
        catch (OperationCanceledException)
        {
            try
            {
                process.Kill(entireProcessTree: true);
                await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(3));
            }
            catch { }
            throw;
        }

        if (!File.Exists(wavPath) || new FileInfo(wavPath).Length < 1000)
        {
            throw new InvalidOperationException("mpv 没有输出可用于对齐的音频。");
        }
    }

    private static short[] ReadMono16Wav(string path, out int sampleRate)
    {
        using var stream = File.OpenRead(path);
        using var reader = new BinaryReader(stream);
        var header = reader.ReadBytes(12);
        if (header.Length < 12 || Encoding.ASCII.GetString(header, 0, 4) != "RIFF" ||
            Encoding.ASCII.GetString(header, 8, 4) != "WAVE")
        {
            throw new InvalidOperationException("对齐用 WAV 文件头无效。");
        }

        sampleRate = 0;
        var channels = 0;
        var bits = 0;
        while (stream.Position + 8 <= stream.Length)
        {
            var id = Encoding.ASCII.GetString(reader.ReadBytes(4));
            var size = reader.ReadInt32();
            var payload = stream.Position;
            if (id == "fmt ")
            {
                reader.ReadUInt16();
                channels = reader.ReadUInt16();
                sampleRate = reader.ReadInt32();
                reader.ReadInt32();
                reader.ReadInt16();
                bits = reader.ReadInt16();
            }
            else if (id == "data")
            {
                if (channels != 1 || bits != 16)
                {
                    throw new InvalidOperationException($"对齐音频格式不符（channels={channels}, bits={bits}）。");
                }

                var length = (int)Math.Min(size, stream.Length - payload);
                var data = reader.ReadBytes(length);
                var samples = new short[data.Length / 2];
                for (var i = 0; i < samples.Length; i++)
                {
                    samples[i] = BinaryPrimitives.ReadInt16LittleEndian(data.AsSpan(i * 2, 2));
                }

                return samples;
            }

            stream.Position = payload + size + (size & 1);
        }

        throw new InvalidOperationException("对齐用 WAV 缺少 data 块。");
    }

    private sealed record Cue(double Start, double End);

    private static SubtitleAlignmentResult AlignSamples(
        short[] samples, IReadOnlyList<Cue> cues, double limitSeconds, double subtitleSpeed)
    {
        var frameSamples = (int)(AnalysisSampleRate * FrameSeconds);
        var frameCount = samples.Length / frameSamples;
        if (frameCount < 400)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "音频太短，无法对齐。");
        }

        var energies = new double[frameCount];
        for (var i = 0; i < frameCount; i++)
        {
            double sum = 0;
            var offset = i * frameSamples;
            for (var j = 0; j < frameSamples; j++)
            {
                var value = samples[offset + j] / 32768.0;
                sum += value * value;
            }

            energies[i] = Math.Sqrt(sum / frameSamples);
        }

        var sorted = energies.OrderBy(value => value).ToArray();
        var p20 = sorted[(int)(sorted.Length * 0.20)];
        var p90 = sorted[(int)(sorted.Length * 0.90)];
        if (p90 < 0.003)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "音频能量太低，无法识别对白。");
        }

        var threshold = Math.Max(0.0015, p20 + (p90 - p20) * 0.18);
        var active = new float[frameCount];
        var activeCount = 0;
        for (var i = 0; i < frameCount; i++)
        {
            active[i] = energies[i] > threshold ? 1 : 0;
            activeCount += (int)active[i];
        }

        if (activeCount < frameCount * 0.02)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "没有识别到足够的语音活动，无法自动对齐。");
        }

        var subtitle = new float[frameCount];
        var subtitleActive = 0;
        foreach (var cue in cues)
        {
            var start = cue.Start * subtitleSpeed;
            var end = cue.End * subtitleSpeed;
            if (end <= 0 || start >= frameCount * FrameSeconds)
            {
                continue;
            }

            var from = Math.Clamp((int)Math.Floor(start / FrameSeconds), 0, frameCount - 1);
            var to = Math.Clamp((int)Math.Ceiling(end / FrameSeconds), from + 1, frameCount);
            for (var i = from; i < to; i++)
            {
                if (subtitle[i] == 0)
                {
                    subtitleActive++;
                }

                subtitle[i] = 1;
            }
        }

        if (subtitleActive < 20)
        {
            return new SubtitleAlignmentResult(false, 0, 0, "字幕时间轴不在前 10 分钟分析范围内。");
        }

        var coarseCount = frameCount / CoarseEvery;
        var activeCoarse = new float[coarseCount];
        var subtitleCoarse = new float[coarseCount];
        for (var i = 0; i < coarseCount; i++)
        {
            var start = i * CoarseEvery;
            activeCoarse[i] = active.AsSpan(start, CoarseEvery).ToArray().Average();
            subtitleCoarse[i] = subtitle.AsSpan(start, CoarseEvery).ToArray().Average();
        }

        var coarseLags = Math.Min(
            (int)(MaxSearchSeconds / (FrameSeconds * CoarseEvery)), coarseCount / 2);
        double bestCoarse = double.NegativeInfinity;
        var bestCoarseLag = 0;
        for (var lag = -coarseLags; lag <= coarseLags; lag++)
        {
            var score = Correlation(activeCoarse, subtitleCoarse, lag);
            if (score > bestCoarse)
            {
                bestCoarse = score;
                bestCoarseLag = lag;
            }
        }

        double bestFine = double.NegativeInfinity;
        var bestFineLag = bestCoarseLag * CoarseEvery;
        var center = bestCoarseLag * CoarseEvery;
        for (var lag = center - CoarseEvery; lag <= center + CoarseEvery; lag++)
        {
            if (lag < -frameCount / 2 || lag > frameCount / 2)
            {
                continue;
            }

            var score = Correlation(active, subtitle, lag);
            if (score > bestFine)
            {
                bestFine = score;
                bestFineLag = lag;
            }
        }

        var shift = Math.Round(bestFineLag * FrameSeconds, 2);
        if (bestFine < 0.02)
        {
            return new SubtitleAlignmentResult(
                false, shift, bestFine, $"匹配度太低（{bestFine:P0}），可能音频对白很少或字幕语言不匹配。");
        }

        var direction = shift >= 0 ? "延后" : "提前";
        var message = $"检测到字幕应{direction} {Math.Abs(shift):0.00} 秒（匹配度 {bestFine:P0}）";
        return new SubtitleAlignmentResult(true, shift, bestFine, message);
    }

    private static double Correlation(float[] active, float[] subtitle, int lag)
    {
        var start = Math.Max(0, lag);
        var end = Math.Min(active.Length, subtitle.Length + lag);
        var count = end - start;
        if (count < 50)
        {
            return double.NegativeInfinity;
        }

        double sumA = 0, sumB = 0, sumAA = 0, sumBB = 0, sumAB = 0;
        for (var i = start; i < end; i++)
        {
            var a = active[i];
            var b = subtitle[i - lag];
            sumA += a;
            sumB += b;
            sumAA += a * a;
            sumBB += b * b;
            sumAB += a * b;
        }

        var varA = sumAA / count - sumA * sumA / (count * count);
        var varB = sumBB / count - sumB * sumB / (count * count);
        if (varA < 1e-9 || varB < 1e-9)
        {
            return 0;
        }

        return (sumAB / count - sumA * sumB / (count * count)) / Math.Sqrt(varA * varB);
    }

    private static IEnumerable<Cue> ReadCues(string path)
    {
        // The picker only needs to find one valid cue. Stream lines so a
        // bilingual ASS file with embedded fonts does not need to fit in RAM.
        foreach (var raw in File.ReadLines(path))
        {
            var line = raw.Trim();
            double? start;
            double? end;
            if (line.StartsWith("Dialogue:", StringComparison.OrdinalIgnoreCase))
            {
                var fields = line.Split(',', 4);
                if (fields.Length < 4) continue;
                start = ParseTime(fields[1]);
                end = ParseTime(fields[2]);
            }
            else if (line.Contains("-->", StringComparison.Ordinal))
            {
                var halves = line.Split("-->", 2, StringSplitOptions.TrimEntries);
                start = ParseTime(halves[0].Split(' ')[0]);
                end = ParseTime(halves[1].Split(' ')[0]);
            }
            else
            {
                continue;
            }

            if (start is { } s && end is { } e && s >= 0 && e > s && double.IsFinite(e))
            {
                yield return new Cue(s, e);
            }
        }
    }

    private static double? ParseTime(string raw)
    {
        var value = raw.Trim().TrimStart('\uFEFF').Replace(',', '.');
        var parts = value.Split(':');
        try
        {
            if (parts.Length == 3)
            {
                var seconds = double.Parse(parts[2], CultureInfo.InvariantCulture);
                return int.Parse(parts[0], CultureInfo.InvariantCulture) * 3600 +
                       int.Parse(parts[1], CultureInfo.InvariantCulture) * 60 + seconds;
            }

            if (parts.Length == 2)
            {
                var seconds = double.Parse(parts[1], CultureInfo.InvariantCulture);
                return int.Parse(parts[0], CultureInfo.InvariantCulture) * 60 + seconds;
            }
        }
        catch (Exception ex) when (ex is FormatException or OverflowException)
        {
        }

        return null;
    }
}
