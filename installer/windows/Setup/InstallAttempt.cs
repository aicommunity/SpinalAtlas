using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace SpinalAtlas.Setup
{
    // One lock from the first byte of preflight through activation or rollback.
    // The marker contains no paths. All deletion targets are derived from its
    // strictly formatted id and the directory chosen by the user.
    internal sealed class InstallAttempt
    {
        const string Prefix = ".spinalatlas-setup-";
        static readonly Regex IdFormat = new Regex(@"\A[0-9]{8}T[0-9]{6}-[a-f0-9]{8}\z");
        readonly string dir;
        public readonly string Id;
        public string Work { get { return Path.Combine(dir, ".sa-" + Id); } }
        public string Temp { get { return Path.Combine(Work, "tmp"); } }
        public string Cache { get { return Path.Combine(Work, "cache"); } }
        string Marker { get { return Path.Combine(dir, Prefix + Id); } }
        string Runtime { get { return Path.Combine(dir, "r", Id); } }
        string Docs { get { return Path.Combine(dir, "docs", Id); } }
        string Staged { get { return Path.Combine(dir, ".docs-" + Id); } }

        InstallAttempt(string directory, string id)
        {
            dir = directory;
            Id = id;
        }

        public static string Target(string path)
        {
            if (string.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path) || Path.GetPathRoot(path).Length < 3)
                throw new IOException("Укажите полный путь к папке программы.");
            string dir = Path.GetFullPath(path).TrimEnd('\\', '/');
            if (string.Equals(dir, Path.GetPathRoot(path).TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase))
                throw new IOException("Нельзя выбрать корень диска как папку программы.");
            return dir;
        }

        static string Key(string path)
        {
            using (var hash = SHA256.Create())
                return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(path.ToUpperInvariant()))).Replace("-", "");
        }

        public static T Locked<T>(string dir, Func<T> operation)
        {
            using (var mutex = new Mutex(false, @"Global\SpinalAtlas.Setup." + Key(dir)))
            {
                bool acquired;
                try { acquired = mutex.WaitOne(0); } catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new IOException("Для этой папки уже выполняется установка или очистка SpinalAtlas.");
                try
                {
                    InstallSwitch.CheckPath(dir);
                    CheckDirectory(Path.Combine(dir, "r"));
                    CheckDirectory(Path.Combine(dir, "docs"));
                    return operation();
                }
                finally { mutex.ReleaseMutex(); }
            }
        }

        static void CheckDirectory(string path)
        {
            if (Directory.Exists(path) && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Папка является ссылкой или точкой соединения: " + path);
        }

        public static InstallAttempt Begin(string dir)
        {
            var id = DateTime.UtcNow.ToString("yyyyMMddTHHmmss", CultureInfo.InvariantCulture)
                + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
            var attempt = new InstallAttempt(dir, id);
            if (new[] { attempt.Work, attempt.Runtime, attempt.Docs, attempt.Staged }.Any(Directory.Exists))
                throw new IOException("Идентификатор установки уже занят.");
            Directory.CreateDirectory(dir);
            using (File.Open(attempt.Marker, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { }
            return attempt;
        }

        public Dictionary<string, string> ChildEnvironment()
        {
            Directory.CreateDirectory(Temp);
            return new Dictionary<string, string> {
                { "TEMP", Temp }, { "TMP", Temp }, { "TMPDIR", Temp },
                { "PIP_CACHE_DIR", Path.Combine(Temp, "pip") }, { "PIP_NO_CACHE_DIR", "1" },
                { "PIP_CONFIG_FILE", "NUL" }, { "TORCH_HOME", Path.Combine(Temp, "torch") },
                { "MPLCONFIGDIR", Path.Combine(Temp, "mpl") }, { "NUMBA_CACHE_DIR", Path.Combine(Temp, "numba") },
                { "XDG_CACHE_HOME", Path.Combine(Temp, "cache") }
            };
        }

        static void DeleteTree(string path, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            CheckDirectory(path);
            if (Directory.Exists(path)) Engine.DeleteTreeWithoutFollowingLinks(path, cancel);
        }

        static void DeleteEmpty(string path)
        {
            CheckDirectory(path);
            if (Directory.Exists(path) && !Directory.EnumerateFileSystemEntries(path).Any()) Directory.Delete(path);
        }

        public void Finish(InstallRecord active, CancellationToken cancel)
        {
            DeleteTree(Work, cancel);
            DeleteTree(Staged, cancel);
            bool activated = active != null && (active.RuntimeId == Id || Engine.SameDirectory(active.RuntimeDir, Runtime)
                || Engine.SameDirectory(active.DocsDir, Docs));
            if (!activated)
            {
                DeleteTree(Runtime, cancel);
                DeleteTree(Docs, cancel);
                DeleteEmpty(Path.Combine(dir, "r"));
                DeleteEmpty(Path.Combine(dir, "docs"));
            }
            // Keep the marker until even locked files have been removed.
            File.Delete(Marker);
            if (active == null) DeleteEmpty(dir);
        }

        static bool LegacyRuntime(string path, string id)
        {
            CheckDirectory(path);
            string manifest = Path.Combine(path, "runtime-manifest.json");
            if (File.Exists(manifest))
            {
                var data = Json.Parse(File.ReadAllText(manifest, Encoding.UTF8));
                return Json.Str(data, "product") == "SpinalAtlas" && Engine.SameDirectory(Json.Str(data, "runtime_root"), path);
            }
            // Older versions created these two folders before copying wheels.
            return IdFormat.IsMatch(id) && Directory.Exists(Path.Combine(path, ".payload"))
                && Directory.Exists(Path.Combine(path, "wheelhouse"));
        }

        internal static IEnumerable<string> MarkedIds(string dir)
        {
            foreach (var marker in Directory.GetFiles(dir, Prefix + "*"))
            {
                string name = Path.GetFileName(marker);
                if (!name.StartsWith(Prefix, StringComparison.Ordinal)) continue;
                string id = name.Substring(Prefix.Length);
                var info = new FileInfo(marker);
                if (IdFormat.IsMatch(id) && (info.Attributes & FileAttributes.ReparsePoint) == 0 && info.Length == 0)
                    yield return id;
            }
        }

        public static InstallRecord Recover(string dir, string menu, string arp, bool includeLegacy,
            Action<string> log, CancellationToken cancel)
        {
            if (!Directory.Exists(dir)) return null;
            cancel.ThrowIfCancellationRequested();
            InstallSwitch.Recover(dir, menu, arp);
            var active = InstallRecord.Load(dir);
            if (active == null && File.Exists(InstallRecord.PathIn(dir)))
                throw new IOException("Не удалось прочитать install.json. Установка сохранена для проверки.");
            var ids = new HashSet<string>(MarkedIds(dir));
            string runtimes = Path.Combine(dir, "r");
            if (includeLegacy && Directory.Exists(runtimes))
            {
                foreach (string runtime in Directory.GetDirectories(runtimes))
                {
                    var id = Path.GetFileName(runtime);
                    if (ids.Contains(id) || !IdFormat.IsMatch(id) ||
                        (active != null && (id == active.RuntimeId || Engine.SameDirectory(runtime, active.RuntimeDir)))) continue;
                    if (!LegacyRuntime(runtime, id)) continue;
                    // If cleanup itself stops, the legacy evidence might already have been deleted.
                    using (File.Open(Path.Combine(dir, Prefix + id), FileMode.CreateNew, FileAccess.Write, FileShare.None)) { }
                    ids.Add(id);
                }
                if (active == null && !Directory.EnumerateFileSystemEntries(runtimes).Any()
                    && Directory.EnumerateFileSystemEntries(dir).Count() == 1)
                {
                    DeleteEmpty(runtimes);
                    DeleteEmpty(dir);
                }
            }
            foreach (string id in ids)
            {
                log("Очистка незавершённой установки " + id + " в " + dir);
                new InstallAttempt(dir, id).Finish(active, cancel);
            }
            if (ids.Count == 0) log("Незавершённых установок в выбранной папке не найдено.");
            return active;
        }

        public static readonly string LegacyCache = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SpinalAtlas", "installer-cache");

        static IEnumerable<string> LegacySessions()
        {
            // Previous Setup created probe.py and, unless /log was supplied, install.log.
            // Ignore active/reused process ids and any folder with unexpected contents.
            string temp = Path.GetTempPath();
            if (!Directory.Exists(temp)) yield break;
            foreach (var path in Directory.GetDirectories(temp, "spinalatlas-setup-*"))
            {
                var match = Regex.Match(Path.GetFileName(path), @"\Aspinalatlas-setup-([0-9]+)\z");
                int pid;
                if (!match.Success || !int.TryParse(match.Groups[1].Value, out pid)) continue;
                try { using (Process.GetProcessById(pid)) { continue; } }
                catch (ArgumentException) { }
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) continue;
                var entries = Directory.GetFileSystemEntries(path);
                if (entries.All(item => (File.GetAttributes(item) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) == 0
                    && (Path.GetFileName(item) == "probe.py" || Path.GetFileName(item) == "install.log")))
                    yield return path;
            }
        }

        public static bool HasLegacyFiles()
        {
            try { return Directory.Exists(LegacyCache) || LegacySessions().Any(); }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        // Explicit opt-in only. Older installers shared this cache across targets.
        public static void CleanLegacyCache(CancellationToken cancel)
        {
            using (var mutex = new Mutex(false, @"Global\SpinalAtlas.Cache." + Key(LegacyCache)))
            {
                bool acquired;
                try { acquired = mutex.WaitOne(0); } catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new IOException("Кэш занят другим установщиком. Повторите очистку после его закрытия.");
                try
                {
                    InstallSwitch.CheckPath(LegacyCache);
                    CleanHashes(Path.Combine(LegacyCache, "parts"), cancel);
                    CleanHashes(LegacyCache, cancel);
                    foreach (var session in LegacySessions())
                    {
                        cancel.ThrowIfCancellationRequested();
                        InstallSwitch.CheckPath(session);
                        File.Delete(Path.Combine(session, "probe.py"));
                        File.Delete(Path.Combine(session, "install.log"));
                        DeleteEmpty(session);
                    }
                }
                finally { mutex.ReleaseMutex(); }
            }
        }

        static void CleanHashes(string root, CancellationToken cancel)
        {
            if (!Directory.Exists(root)) return;
            CheckDirectory(LegacyCache);
            CheckDirectory(root);
            foreach (var bucket in Directory.GetDirectories(root))
            {
                string prefix = Path.GetFileName(bucket);
                if (!Regex.IsMatch(prefix, @"\A[a-f0-9]{2}\z")) continue;
                CheckDirectory(bucket);
                foreach (var path in Directory.GetDirectories(bucket))
                    if (Regex.IsMatch(Path.GetFileName(path), @"\A" + prefix + @"[a-f0-9]{62}\z"))
                        DeleteTree(path, cancel);
                DeleteEmpty(bucket);
            }
            DeleteEmpty(root);
        }
    }
}
