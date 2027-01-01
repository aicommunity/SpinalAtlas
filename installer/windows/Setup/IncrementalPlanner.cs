using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;

namespace SpinalAtlas.Setup
{
    internal enum UpdateStrategy
    {
        FullClean,
        AppOnly,
        LockDelta,
    }

    internal sealed class IncrementalPlan
    {
        public UpdateStrategy Strategy = UpdateStrategy.FullClean;
        public string Reason = "";
        public string OldRuntimeDir = "";
        public string OldPythonRoot = "";
        public string OldLockSha256 = "";
        public string NewLockSha256 = "";
        public readonly List<string> RemovedPackages = new List<string>();
        public readonly List<string> ChangedPackages = new List<string>();
        public readonly Dictionary<string, string> ReusedModels = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public readonly List<Artifact> NeededArtifacts = new List<Artifact>();
        public long DeltaBytes;
        public int TotalLockedPackages;

        public bool IsIncremental { get { return Strategy == UpdateStrategy.AppOnly || Strategy == UpdateStrategy.LockDelta; } }

        public string Describe(string oldVersion, string newVersion)
        {
            if (Strategy == UpdateStrategy.AppOnly)
                return "Быстрое обновление с " + oldVersion + " до " + newVersion
                    + " (обновляется только SpinalAtlas и документация; зависимости и веса нейросетей переиспользуются).";
            if (Strategy == UpdateStrategy.LockDelta)
                return "Дельта-обновление с " + oldVersion + " до " + newVersion
                    + " (обновляется SpinalAtlas и " + ChangedPackages.Count + " из " + TotalLockedPackages + " пакетов; неизменные пакеты и веса сохраняются).";
            return Reason;
        }
    }

    /// <summary>Единый планировщик инкрементального обновления для всех типов установщиков (lite, client, full, full-cpu, update-*).</summary>
    internal static class IncrementalPlanner
    {
        public static Dictionary<string, string> ParseLock(string text)
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (string.IsNullOrEmpty(text)) return map;
            foreach (string raw in text.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string line = raw.Trim();
                if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
                int hashIdx = line.IndexOf(" --hash=sha256:", StringComparison.Ordinal);
                if (hashIdx <= 0) continue;
                string spec = line.Substring(0, hashIdx).Trim();
                string digest = line.Substring(hashIdx + " --hash=sha256:".Length).Trim().ToLowerInvariant();
                int eq = spec.IndexOf("==", StringComparison.Ordinal);
                if (eq <= 0 || digest.Length != 64) continue;
                string name = RuntimeCloner.CanonicalPackageName(spec.Substring(0, eq));
                string ver = spec.Substring(eq + 2).Trim();
                map[name] = ver + "|" + digest;
            }
            return map;
        }

        public static string WheelPackageName(string wheelFileName)
        {
            string stem = Path.GetFileNameWithoutExtension(wheelFileName ?? "");
            int idx = stem.IndexOf('-');
            return RuntimeCloner.CanonicalPackageName(idx > 0 ? stem.Substring(0, idx) : stem);
        }

        static string ReadEmbeddedLockText(Payload payload, string profile)
        {
            Artifact tools = payload.ByKind("runtime-tools");
            string lockName = payload.LockFile(profile);
            using (var bundle = Assembly.GetExecutingAssembly().GetManifestResourceStream(tools.EmbeddedBundle))
            {
                if (bundle == null) return null;
                using (var outer = new ZipArchive(bundle, ZipArchiveMode.Read, false))
                {
                    var entry = outer.GetEntry(tools.EmbeddedEntry);
                    if (entry == null) return null;
                    using (var innerStream = new MemoryStream())
                    {
                        using (var src = entry.Open()) src.CopyTo(innerStream);
                        innerStream.Position = 0;
                        using (var inner = new ZipArchive(innerStream, ZipArchiveMode.Read, false))
                        {
                            var lockEntry = inner.GetEntry(lockName);
                            if (lockEntry == null) return null;
                            using (var reader = new StreamReader(lockEntry.Open(), Encoding.UTF8))
                                return reader.ReadToEnd();
                        }
                    }
                }
            }
        }

        static string ProbePythonVersion(string pythonExe, CancellationToken cancel)
        {
            int rc;
            string outText = Proc.Capture(pythonExe, new[] { "-E", "-X", "utf8", "-s", "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))" },
                15000, out rc, cancel);
            if (rc != 0 || string.IsNullOrWhiteSpace(outText)) return null;
            return outText.Trim().Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries).LastOrDefault()?.Trim();
        }

        static bool VerifyExistingFile(string path, long size, string sha256, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return false;
            if (new FileInfo(path).Length != size) return false;
            return string.Equals(Downloader.Sha256(path, cancel), sha256, StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>Быстрая предварительная проверка совместимости установленной базы с дельта-пакетом на шаге анализа.</summary>
        public static string CheckUpdateCompatibility(Payload payload, InstallRecord existing, CancellationToken cancel)
        {
            if (payload == null || !payload.IsUpdate) return null;
            string baseLabel = payload.UpdateBase != null ? payload.UpdateBase.FromLabel : "предыдущей версии";
            if (existing == null)
                return "На этом компьютере не найдена установленная версия SpinalAtlas. Для новой установки используйте полный (Full) или сетевой (Lite) установщик.";
            if (!payload.HasProfile(existing.ComputeProfile))
                return "Установленная версия " + existing.Version + " использует профиль «" + existing.ComputeProfile
                    + "», а этот пакет обновления собран только для профиля «" + (payload.IsUpdateCuda ? "cuda" : "cpu") + "».";
            if (string.IsNullOrWhiteSpace(existing.RuntimeDir) || !Directory.Exists(existing.RuntimeDir) ||
                (File.GetAttributes(existing.RuntimeDir) & FileAttributes.ReparsePoint) != 0)
                return "Каталог среды прежней установки отсутствует или повреждён. Для восстановления используйте полный (Full) или сетевой (Lite) установщик.";
            if (string.IsNullOrWhiteSpace(existing.Python) || !File.Exists(existing.Python))
                return "В прежней установке не найден Python. Используйте полный (Full) или сетевой (Lite) установщик.";
            string oldPyVer = ProbePythonVersion(existing.Python, cancel);
            if (!string.Equals(oldPyVer, payload.PythonVersion, StringComparison.OrdinalIgnoreCase))
                return "Версия Python прежней установки (" + (oldPyVer ?? "не определяется") + ") отличается от требуемой ("
                    + payload.PythonVersion + "). Используйте полный (Full) или сетевой (Lite) установщик.";
            string oldLockPath = Path.Combine(existing.RuntimeDir, "tools", payload.LockFile(existing.ComputeProfile));
            if (!File.Exists(oldLockPath))
                return "В прежней установке не найден lock-файл зависимостей. Используйте полный (Full) или сетевой (Lite) установщик.";
            string oldLockSha = Downloader.Sha256(oldLockPath, cancel).ToLowerInvariant();
            if (!string.IsNullOrWhiteSpace(existing.LockSha256) &&
                !string.Equals(oldLockSha, existing.LockSha256, StringComparison.OrdinalIgnoreCase))
                return "Контрольная сумма зависимостей прежней установки не совпадает с install.json. Выполните восстановление через полный или сетевой установщик.";
            if (payload.UpdateBase != null && !payload.UpdateBase.AllowsBaseLock(existing.ComputeProfile, oldLockSha))
                return "Установленная версия " + existing.Version + " не соответствует базе этого пакета обновления ("
                    + baseLabel + "). Используйте полный (Full) или сетевой (Lite) установщик.";
            return null;
        }

        public static IncrementalPlan Evaluate(Payload payload, InstallPlan plan, InstallRecord existing, string action,
                                               bool needsRedist, Action<string> log, CancellationToken cancel)
        {
            var result = new IncrementalPlan();
            var profileSpec = payload.Profile(plan.ComputeProfile);
            var lockInfo = Json.Obj(profileSpec, "lock");
            result.NewLockSha256 = Json.Str(lockInfo, "sha256").ToLowerInvariant();

            if (string.Equals(action, "repair", StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Режим восстановления всегда выполняет полную чистую установку.";
                return result;
            }
            if (existing == null || !Engine.SameDirectory(plan.ProgramDir, existing.ProgramDir))
            {
                result.Reason = "Новая установка SpinalAtlas (предыдущая установка в выбранной папке не найдена).";
                return result;
            }
            if (!string.Equals(existing.ComputeProfile, plan.ComputeProfile, StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Меняется профиль вычислений (" + existing.ComputeProfile + " → " + plan.ComputeProfile + "): требуется полная установка.";
                return result;
            }
            string wantedMode = plan.OwnPython ? "own" : "existing";
            if (!string.Equals(existing.Mode, wantedMode, StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Меняется режим Python (" + existing.Mode + " → " + wantedMode + "): требуется полная установка.";
                return result;
            }
            if (!plan.OwnPython && plan.Existing != null && !string.IsNullOrWhiteSpace(existing.BasePython) &&
                !string.Equals(Path.GetFullPath(plan.Existing.Exe), Path.GetFullPath(existing.BasePython), StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Выбран другой базовый Python: требуется полная установка.";
                return result;
            }
            if (string.IsNullOrWhiteSpace(existing.RuntimeDir) || !Directory.Exists(existing.RuntimeDir) ||
                (File.GetAttributes(existing.RuntimeDir) & FileAttributes.ReparsePoint) != 0)
            {
                result.Reason = "Каталог прежней среды отсутствует или повреждён: требуется полная установка.";
                return result;
            }
            string oldPythonRoot = plan.OwnPython
                ? Path.Combine(existing.RuntimeDir, "python")
                : Path.Combine(existing.RuntimeDir, "env");
            if (!Directory.Exists(oldPythonRoot) || !File.Exists(existing.Python))
            {
                result.Reason = "В прежней среде не найден Python: требуется полная установка.";
                return result;
            }

            string oldPyVer = ProbePythonVersion(existing.Python, cancel);
            if (!string.Equals(oldPyVer, payload.PythonVersion, StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Версия Python отличается (" + (oldPyVer ?? "не читается") + " ≠ " + payload.PythonVersion + "): требуется полная установка.";
                return result;
            }

            string oldLockPath = Path.Combine(existing.RuntimeDir, "tools", payload.LockFile(plan.ComputeProfile));
            if (!File.Exists(oldLockPath))
            {
                result.Reason = "В прежней среде отсутствует lock-файл зависимостей: требуется полная установка.";
                return result;
            }
            string oldLockSha = Downloader.Sha256(oldLockPath, cancel).ToLowerInvariant();
            if (!string.IsNullOrWhiteSpace(existing.LockSha256) &&
                !string.Equals(oldLockSha, existing.LockSha256, StringComparison.OrdinalIgnoreCase))
            {
                result.Reason = "Контрольная сумма lock-файла прежней среды не совпадает с install.json: требуется полная установка.";
                return result;
            }
            if (payload.IsUpdate && payload.UpdateBase != null && !payload.UpdateBase.AllowsBaseLock(plan.ComputeProfile, oldLockSha))
            {
                result.Reason = "Установленная версия " + existing.Version + " не соответствует базе обновления (" + payload.UpdateBase.FromLabel + "). Используйте полный или сетевой установщик.";
                return result;
            }

            string oldLockText = File.ReadAllText(oldLockPath, Encoding.UTF8);
            string newLockText = ReadEmbeddedLockText(payload, plan.ComputeProfile);
            if (string.IsNullOrWhiteSpace(newLockText))
            {
                result.Reason = "Не удалось прочитать новый lock-файл из комплекта.";
                return result;
            }

            var oldPkgs = ParseLock(oldLockText);
            var newPkgs = ParseLock(newLockText);
            result.OldRuntimeDir = existing.RuntimeDir;
            result.OldPythonRoot = oldPythonRoot;
            result.OldLockSha256 = oldLockSha;
            result.TotalLockedPackages = newPkgs.Count;

            foreach (var kv in oldPkgs)
                if (!newPkgs.ContainsKey(kv.Key)) result.RemovedPackages.Add(kv.Key);
            foreach (var kv in newPkgs)
            {
                string oldVal;
                if (!oldPkgs.TryGetValue(kv.Key, out oldVal) || !string.Equals(oldVal, kv.Value, StringComparison.OrdinalIgnoreCase))
                    result.ChangedPackages.Add(kv.Key);
            }

            if (string.Equals(oldLockSha, result.NewLockSha256, StringComparison.OrdinalIgnoreCase) &&
                result.ChangedPackages.Count == 0 && result.RemovedPackages.Count == 0)
            {
                result.Strategy = UpdateStrategy.AppOnly;
            }
            else if (oldPkgs.Count > 0 && result.ChangedPackages.Count < newPkgs.Count)
            {
                result.Strategy = UpdateStrategy.LockDelta;
            }
            else
            {
                result.Reason = "Все зависимости изменились: требуется полная установка.";
                return result;
            }

            // Проверяем переиспользуемые модели (включая обязательные для update-*)
            var allModels = payload.ArtifactsFor(plan.ComputeProfile).Where(a => a.Kind == "model").ToList();
            if (payload.IsUpdate && payload.UpdateBase != null)
            {
                foreach (var reused in payload.UpdateBase.ReusedArtifacts)
                {
                    if (!reused.Profiles.Contains("common") && !reused.Profiles.Contains(plan.ComputeProfile)) continue;
                    if (reused.Kind != "model") continue;
                    if (!allModels.Any(m => string.Equals(m.Id, reused.Id, StringComparison.OrdinalIgnoreCase)))
                        allModels.Add(reused);
                }
            }
            foreach (var model in allModels)
            {
                string candidatePath = Path.Combine(existing.RuntimeDir, "assets", "models", model.File);
                if (VerifyExistingFile(candidatePath, model.Size, model.Sha256, cancel))
                {
                    result.ReusedModels[model.Id] = candidatePath;
                    if (log != null) log("Проверена существующая модель (SHA-256 совпадает): " + model.File);
                }
                else if (payload.IsUpdate && !payload.ArtifactsFor(plan.ComputeProfile).Any(a => a.Id == model.Id))
                {
                    result.Strategy = UpdateStrategy.FullClean;
                    result.Reason = "В существующей установке отсутствует или повреждена модель " + model.File
                        + ". Обновление дельта-пакетом невозможно — используйте полный (Full) или сетевой (Lite) установщик.";
                    return result;
                }
            }

            // Формируем минимальный список артефактов, которые реально нужны для Preflight
            var changedSet = new HashSet<string>(result.ChangedPackages, StringComparer.OrdinalIgnoreCase);
            var available = payload.ArtifactsFor(plan.ComputeProfile);
            foreach (var a in available)
            {
                if (a.Kind == "python") continue;
                if (a.Kind == "prerequisite" && !needsRedist) continue;
                if (a.Kind == "model" && result.ReusedModels.ContainsKey(a.Id)) continue;
                if (a.Kind == "wheel")
                {
                    bool isApp = a.File.StartsWith("spinalatlas-", StringComparison.OrdinalIgnoreCase);
                    if (!isApp && !changedSet.Contains(WheelPackageName(a.File))) continue;
                }
                result.NeededArtifacts.Add(a);
            }

            // Для update-* проверяем, что все изменённые колёса действительно есть в комплекте
            if (payload.IsUpdate)
            {
                var providedWheels = new HashSet<string>(
                    result.NeededArtifacts.Where(a => a.Kind == "wheel").Select(a => WheelPackageName(a.File)),
                    StringComparer.OrdinalIgnoreCase);
                var missingWheels = result.ChangedPackages.Where(p => !providedWheels.Contains(p)).ToList();
                if (missingWheels.Count > 0)
                {
                    result.Strategy = UpdateStrategy.FullClean;
                    result.Reason = "В пакете обновления нет колёс для: " + string.Join(", ", missingWheels.Take(5))
                        + ". Используйте полный или сетевой установщик.";
                    return result;
                }
                if (needsRedist && !result.NeededArtifacts.Any(a => a.Kind == "prerequisite"))
                {
                    result.Strategy = UpdateStrategy.FullClean;
                    result.Reason = "В системе отсутствует требуемый Visual C++ Runtime, а в дельта-пакете его нет. Используйте полный или сетевой установщик.";
                    return result;
                }
            }

            result.DeltaBytes = result.NeededArtifacts.Sum(a => a.Size);
            result.Reason = result.Describe(existing.Version, payload.Version);
            return result;
        }
    }
}
