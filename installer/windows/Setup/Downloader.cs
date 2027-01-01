using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;

namespace SpinalAtlas.Setup
{
    /// <summary>Не удалось получить файл ни из одного источника.</summary>
    internal sealed class DownloadFailedException : Exception
    {
        public DownloadFailedException(string message) : base(message) { }
    }

    /// <summary>Скачивание с докачкой .part, ограниченным ожиданием и проверкой SHA-256.</summary>
    internal static class Downloader
    {
        const int MaxAttempts = 2;
        const int NetworkTimeoutMs = 15000;

        public static string Sha256(string path, CancellationToken cancel = default(CancellationToken))
        {
            cancel.ThrowIfCancellationRequested();
            using (var sha = SHA256.Create())
            using (var input = File.OpenRead(path))
            {
                var buffer = new byte[1 << 16];
                int n;
                while ((n = input.Read(buffer, 0, buffer.Length)) > 0)
                {
                    cancel.ThrowIfCancellationRequested();
                    sha.TransformBlock(buffer, 0, n, null, 0);
                }
                sha.TransformFinalBlock(buffer, 0, 0);
                return BitConverter.ToString(sha.Hash).Replace("-", "").ToLowerInvariant();
            }
        }

        public static void Copy(Stream input, Stream output, CancellationToken cancel)
        {
            var buffer = new byte[1 << 16];
            while (true)
            {
                cancel.ThrowIfCancellationRequested();
                int n = input.Read(buffer, 0, buffer.Length);
                if (n == 0) break;
                output.Write(buffer, 0, n);
            }
        }

        public static void Fetch(IList<string> urls, string sha256, long size, string dest,
                                 Action<string> log, Action<long, long> progress, CancellationToken cancel,
                                 Action<string> status = null, int timeoutMs = NetworkTimeoutMs)
        {
            string file = Path.GetFileName(dest);
            string part = dest + ".part";
            var reasons = new List<string>();
            foreach (string url in urls)
            {
                Uri uri;
                var host = Uri.TryCreate(url, UriKind.Absolute, out uri) ? uri.Host : "некорректный адрес";
                for (int attempt = 1; attempt <= MaxAttempts; attempt++)
                {
                    cancel.ThrowIfCancellationRequested();
                    string label = file + " (" + host + ")";
                    string message = "Скачиваю " + label + ", попытка " + attempt + " из " + MaxAttempts;
                    log?.Invoke(message);
                    status?.Invoke(message);
                    try
                    {
                        DownloadTo(url, part, size, progress, cancel, timeoutMs);
                        if (!string.Equals(Sha256(part, cancel), sha256, StringComparison.OrdinalIgnoreCase))
                        {
                            File.Delete(part);
                            reasons.Add(host + ": контрольная сумма не совпала (файл повреждён или подменён)");
                            break;
                        }
                        cancel.ThrowIfCancellationRequested();
                        if (File.Exists(dest)) File.Delete(dest);
                        File.Move(part, dest);
                        return;
                    }
                    catch (OperationCanceledException) { throw; }
                    catch (Exception e)
                    {
                        var webError = e as WebException;
                        string why = webError == null ? e.Message : Describe(webError);
                        webError?.Response?.Close();
                        cancel.ThrowIfCancellationRequested();
                        bool retry = attempt < MaxAttempts;
                        message = label + ": " + why + (retry ? ". Повторяю загрузку…" : "");
                        log?.Invoke(message);
                        status?.Invoke(message);
                        if (!retry) reasons.Add(host + ": " + why);
                        else if (cancel.WaitHandle.WaitOne(1500)) cancel.ThrowIfCancellationRequested();
                    }
                }
            }
            throw new DownloadFailedException(file + " — " + string.Join("\r\n", reasons));
        }

        static string Describe(WebException e)
        {
            var r = e.Response as HttpWebResponse;
            if (r != null) return "сервер ответил " + (int)r.StatusCode + " " + r.StatusDescription;
            switch (e.Status)
            {
                case WebExceptionStatus.NameResolutionFailure: return "адрес не найден (нет интернета или DNS)";
                case WebExceptionStatus.ProxyNameResolutionFailure: return "прокси не найден";
                case WebExceptionStatus.Timeout: return "сервер не ответил вовремя";
                case WebExceptionStatus.ConnectFailure: return "нет соединения с сервером";
                case WebExceptionStatus.TrustFailure:
                case WebExceptionStatus.SecureChannelFailure: return "не удалось установить защищённое соединение";
                default: return e.Message;
            }
        }

        // GetResponse may stall in DNS or proxy discovery, even before an asynchronous request
        // is returned. Only the network operation runs separately. It never writes to the cache.
        static T WaitForNetwork<T>(Task<T> operation, HttpWebRequest request, int timeoutMs,
                                   CancellationToken cancel, string timeout)
        {
            try
            {
                if (!operation.Wait(timeoutMs, cancel))
                    throw new TimeoutException(timeout + " (" + TimeSpan.FromMilliseconds(timeoutMs).TotalSeconds + " с)");
            }
            catch (AggregateException) { return operation.GetAwaiter().GetResult(); }
            catch
            {
                operation.ContinueWith(t =>
                {
                    if (t.IsFaulted) { _ = t.Exception; }
                    else if (!t.IsCanceled && t.Result is WebResponse late) late.Close();
                }, TaskScheduler.Default);
                // Abort itself can wait on a lock held by proxy discovery. It never needs
                // access to the partial file and must not hold up the rollback.
                ThreadPool.QueueUserWorkItem(_ => { try { request.Abort(); } catch (ObjectDisposedException) { } });
                throw;
            }
            return operation.GetAwaiter().GetResult();
        }

        static void DownloadTo(string url, string part, long size, Action<long, long> progress,
                               CancellationToken cancel, int timeoutMs)
        {
            long have = File.Exists(part) ? new FileInfo(part).Length : 0;
            if (have >= size) { File.Delete(part); have = 0; }
            if (ServicePointManager.SecurityProtocol != SecurityProtocolType.SystemDefault)
                ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Timeout = req.ReadWriteTimeout = timeoutMs;
            req.UserAgent = "SpinalAtlasSetup";
            req.AllowAutoRedirect = true;
            if (have > 0) req.AddRange(have);
            var pending = Task.Run(() =>
            {
                if (req.Proxy != null) req.Proxy.Credentials = CredentialCache.DefaultCredentials;
                return req.GetResponse();
            }, cancel);
            using (var resp = (HttpWebResponse)WaitForNetwork(pending, req, timeoutMs,
                cancel, "сервер не ответил за отведённое время"))
            {
                bool resumed = have > 0 && resp.StatusCode == HttpStatusCode.PartialContent;
                if (!resumed) have = 0;
                using (var src = resp.GetResponseStream())
                using (var dst = new FileStream(part, resumed ? FileMode.Append : FileMode.Create))
                {
                    var buf = new byte[1 << 16];
                    while (true)
                    {
                        cancel.ThrowIfCancellationRequested();
                        int n = WaitForNetwork(src.ReadAsync(buf, 0, buf.Length), req, timeoutMs,
                            cancel, "сервер перестал передавать данные");
                        if (n == 0) break;
                        have += n;
                        if (have > size) throw new InvalidDataException("ответ больше файла из манифеста");
                        dst.Write(buf, 0, n);
                        progress?.Invoke(have, size);
                    }
                    if (have != size) throw new EndOfStreamException("загрузка прервана, получено " + have + " из " + size + " байт");
                }
            }
        }
    }

    /// <summary>
    /// Откуда установка берёт тяжёлые файлы: встроенный комплект → кэш → зеркало (/mirror) → интернет.
    /// Остальной код не знает, откуда пришёл файл.
    /// </summary>
    internal sealed class ArtifactSource
    {
        [DllImport("Kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateHardLink(string lpFileName, string lpExistingFileName, IntPtr lpSecurityAttributes);

        readonly Payload payload;
        readonly string mirror;
        readonly string sourceDirectory;
        readonly string existingRuntimeDir;
        readonly Action<string> log;
        public readonly string CacheDir;
        public Action<string> Status { get; set; }

        public ArtifactSource(Payload payload, string mirror, string sourceDirectory, Action<string> log, string cacheDir, string existingRuntimeDir = null)
        {
            this.payload = payload;
            this.mirror = mirror;
            this.sourceDirectory = string.IsNullOrWhiteSpace(sourceDirectory) ? payload.SetupDirectory : Path.GetFullPath(sourceDirectory);
            this.existingRuntimeDir = string.IsNullOrWhiteSpace(existingRuntimeDir) ? null : Path.GetFullPath(existingRuntimeDir);
            this.log = log ?? (_ => { });
            CacheDir = Path.GetFullPath(cacheDir);
        }

        /// <summary>Fetch every selected file into the checked SHA-addressed cache before installation mutates program files.</summary>
        public void Preflight(IEnumerable<Artifact> artifacts, Action<long, long> progress, CancellationToken cancel)
        {
            var selected = artifacts.ToList();
            long total = selected.Sum(a => a.Size);
            long offset = 0;
            long reported = 0;
            foreach (var artifact in selected)
            {
                cancel.ThrowIfCancellationRequested();
                Status?.Invoke("Получение и проверка " + artifact.File);
                EnsureCached(artifact, (done, _) =>
                {
                    // A retry or assembly after download must not move progress backwards.
                    reported = Math.Max(reported, offset + Math.Min(done, artifact.Size));
                    progress?.Invoke(reported, total);
                }, cancel);
                offset += artifact.Size;
                progress?.Invoke(offset, total);
            }
        }

        /// <summary>Copy a verified cached artifact into a staging directory.</summary>
        public string Get(Artifact a, string destDir, Action<long, long> progress, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            Directory.CreateDirectory(destDir);
            string dest = Path.Combine(destDir, a.File);
            string cached = EnsureCached(a, progress, cancel);
            if (File.Exists(dest) && Downloader.Sha256(dest, cancel) == a.Sha256)
            {
                return dest;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(dest));
            if (File.Exists(dest)) File.Delete(dest);
            if (a.Kind == "model" && CreateHardLink(dest, cached, IntPtr.Zero))
            {
                log("Модель подключена без копирования (NTFS hardlink): " + a.File);
                return dest;
            }
            using (var input = File.OpenRead(cached))
            using (var output = File.Create(dest)) Downloader.Copy(input, output, cancel);
            return dest;
        }

        string EnsureCached(Artifact artifact, Action<long, long> progress, CancellationToken cancel)
        {
            if (artifact.Kind == "model" && !string.IsNullOrWhiteSpace(existingRuntimeDir))
            {
                string existingModel = Path.Combine(existingRuntimeDir, "assets", "models", artifact.File);
                if (IsVerified(existingModel, artifact.Size, artifact.Sha256, cancel))
                {
                    log("Переиспользую проверенную модель из текущей установки: " + artifact.File);
                    return existingModel;
                }
            }

            string cacheRoot = Path.Combine(CacheDir, artifact.Sha256.Substring(0, 2), artifact.Sha256);
            Directory.CreateDirectory(cacheRoot);
            string cached = Path.Combine(cacheRoot, artifact.File);
            if (IsVerified(cached, artifact.Size, artifact.Sha256, cancel))
            {
                log("Использую проверенный кэш: " + artifact.File);
                return cached;
            }
            if (File.Exists(cached)) File.Delete(cached);

            if (!string.IsNullOrWhiteSpace(artifact.EmbeddedBundle))
            {
                log("Извлекаю встроенный файл установщика: " + artifact.File);
                payload.ExtractEmbeddedArtifact(artifact, cached, cancel);
                return cached;
            }

            string raw = SafeChild(sourceDirectory, artifact.File);
            if (File.Exists(raw))
            {
                log("Проверяю локальный файл: " + artifact.File);
                CopyVerified(raw, cached, artifact, cancel);
                return cached;
            }

            if (payload.IsFull || payload.IsUpdate)
            {
                AssembleLocalParts(artifact, cached, progress, cancel);
                return cached;
            }

            // A Lite setup can be pointed at a local Full bundle or reuse a verified
            // part cache. Prefer a complete local set before attempting any network
            // source so the selected offline source has deterministic priority.
            if (HasCompleteLocalMirrorParts(artifact, cancel))
            {
                log("Собираю " + artifact.File + " из проверяемых локальных частей");
                Assemble(artifact, artifact.MirrorParts, cached, true, progress, cancel);
                return cached;
            }

            string sourceError = null;
            try
            {
                if (artifact.Sources.Count > 0)
                {
                    log("Получаю " + artifact.File + " из официального источника");
                    Downloader.Fetch(artifact.Sources, artifact.Sha256, artifact.Size, cached, log, progress, cancel, Status);
                    return cached;
                }
            }
            catch (DownloadFailedException e)
            {
                sourceError = "Прямые источники недоступны: " + e.Message;
                log(sourceError);
                Status?.Invoke(sourceError);
                File.Delete(cached + ".part");
            }

            try { AssembleMirrorParts(artifact, cached, progress, cancel); }
            catch (DownloadFailedException e) when (sourceError != null)
            {
                throw new DownloadFailedException(sourceError + "\r\nЗеркало: " + e.Message);
            }
            return cached;
        }

        void AssembleLocalParts(Artifact artifact, string destination, Action<long, long> progress, CancellationToken cancel)
        {
            if (artifact.FullParts.Count == 0)
                throw new DownloadFailedException("В манифесте Full нет частей для " + artifact.File);
            Assemble(artifact, artifact.FullParts, destination, true, progress, cancel);
        }

        void AssembleMirrorParts(Artifact artifact, string destination, Action<long, long> progress, CancellationToken cancel)
        {
            if (artifact.MirrorParts.Count == 0)
                throw new DownloadFailedException("Для " + artifact.File + " нет частей в локальном комплекте или релизном зеркале.");
            Assemble(artifact, artifact.MirrorParts, destination, false, progress, cancel);
        }

        bool HasCompleteLocalMirrorParts(Artifact artifact, CancellationToken cancel)
        {
            if (artifact.MirrorParts.Count == 0) return false;
            foreach (var part in artifact.MirrorParts)
            {
                cancel.ThrowIfCancellationRequested();
                string cachedPart = Path.Combine(CacheDir, "parts", part.Sha256.Substring(0, 2), part.Sha256, part.File);
                if (IsVerified(cachedPart, part.Size, part.Sha256, cancel)) continue;
                if (FindLocalPart(part.File) == null) return false;
            }
            return true;
        }

        void Assemble(Artifact artifact, IList<ArtifactPart> parts, string destination, bool localOnly,
                      Action<long, long> progress, CancellationToken cancel)
        {
            string temporary = destination + ".assembling";
            try
            {
                long totalBytes = parts.Sum(item => item.Size);
                long doneBytes = 0;
                using (var output = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    foreach (var part in parts)
                    {
                        cancel.ThrowIfCancellationRequested();
                        string cachedPart = Path.Combine(CacheDir, "parts", part.Sha256.Substring(0, 2), part.Sha256, part.File);
                        string path = cachedPart;
                        if (!IsVerified(cachedPart, part.Size, part.Sha256, cancel))
                        {
                            string local = FindLocalPart(part.File);
                            if (local != null)
                            {
                                if (!IsVerified(local, part.Size, part.Sha256, cancel))
                                    throw new DownloadFailedException(part.File + ": локальная часть не совпадает с манифестом.");
                                path = local; // read local parts in place, never delete the user's source
                            }
                            else if (localOnly) throw new DownloadFailedException("В Full-комплекте отсутствует часть " + part.File + " (проверена папка: " + sourceDirectory + "). Если установщик открыт из ZIP-архива, сначала распакуйте все файлы в одну папку.");
                            else
                            {
                                var urls = new List<string>();
                                if (!string.IsNullOrEmpty(mirror) && mirror.StartsWith("http", StringComparison.OrdinalIgnoreCase))
                                    urls.Add(mirror.TrimEnd('/') + "/" + Uri.EscapeDataString(part.File));
                                if (!string.IsNullOrWhiteSpace(part.Url) && !urls.Contains(part.Url)) urls.Add(part.Url);
                                if (urls.Count == 0) throw new DownloadFailedException("Нет адреса части " + part.File);
                                Directory.CreateDirectory(Path.GetDirectoryName(cachedPart));
                                Downloader.Fetch(urls, part.Sha256, part.Size, cachedPart, log,
                                    (done, total) => progress?.Invoke(doneBytes + done, totalBytes), cancel, Status);
                            }
                        }
                        using (var input = File.OpenRead(path))
                        {
                            var buffer = new byte[1 << 20];
                            int read;
                            while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                            {
                                cancel.ThrowIfCancellationRequested();
                                output.Write(buffer, 0, read);
                                doneBytes += read;
                                if (progress != null) progress(doneBytes, totalBytes);
                            }
                        }
                        if (path == cachedPart) File.Delete(cachedPart);
                    }
                    output.Flush(true);
                }
                if (!IsVerified(temporary, artifact.Size, artifact.Sha256, cancel))
                    throw new DownloadFailedException(artifact.File + ": собранные части не совпадают с SHA-256 манифеста.");
                if (File.Exists(destination)) File.Delete(destination);
                File.Move(temporary, destination);
            }
            catch
            {
                try { if (File.Exists(temporary)) File.Delete(temporary); } catch (IOException) { }
                throw;
            }
        }

        string FindLocalPart(string file)
        {
            string candidate = SafeChild(sourceDirectory, file);
            if (File.Exists(candidate)) return candidate;
            candidate = SafeChild(sourceDirectory, Path.Combine("parts", file));
            if (File.Exists(candidate)) return candidate;
            if (!string.IsNullOrWhiteSpace(mirror) && !mirror.StartsWith("http", StringComparison.OrdinalIgnoreCase))
            {
                candidate = SafeChild(Path.GetFullPath(mirror), file);
                if (File.Exists(candidate)) return candidate;
                candidate = SafeChild(Path.GetFullPath(mirror), Path.Combine("parts", file));
                if (File.Exists(candidate)) return candidate;
            }
            return null;
        }

        static string SafeChild(string root, string relative)
        {
            ArtifactPart.ValidateRelative(relative);
            string fullRoot = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string fullPath = Path.GetFullPath(Path.Combine(root, relative));
            if (!fullPath.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Путь артефакта выходит из выбранного каталога: " + relative);
            return fullPath;
        }

        static bool IsVerified(string path, long size, string digest, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            return File.Exists(path) && new FileInfo(path).Length == size &&
                string.Equals(Downloader.Sha256(path, cancel), digest, StringComparison.OrdinalIgnoreCase);
        }

        static void CopyVerified(string source, string destination, Artifact artifact, CancellationToken cancel)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(destination));
            string temporary = destination + ".copying";
            try
            {
                using (var input = File.OpenRead(source))
                {
                    if (input.Length != artifact.Size)
                        throw new DownloadFailedException(artifact.File + ": размер локального файла не совпадает с манифестом.");
                    using (var output = File.Create(temporary)) Downloader.Copy(input, output, cancel);
                }
                if (!IsVerified(temporary, artifact.Size, artifact.Sha256, cancel))
                    throw new DownloadFailedException(artifact.File + ": локальный файл не совпадает с манифестом.");
                if (File.Exists(destination)) File.Delete(destination);
                File.Move(temporary, destination);
            }
            finally
            {
                try { File.Delete(temporary); } catch (IOException) { }
            }
        }
    }
}
