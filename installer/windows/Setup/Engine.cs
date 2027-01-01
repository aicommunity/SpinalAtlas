using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using System.Windows.Forms;

namespace SpinalAtlas.Setup
{
    internal sealed class InsufficientSpaceException : Exception
    {
        public InsufficientSpaceException(string message) : base(message) { }
    }

    internal sealed class RuntimeValidationException : Exception
    {
        public readonly string Profile;
        public RuntimeValidationException(string profile, string message) : base(message) { Profile = profile; }
    }

    /// <summary>Choices collected by the installer wizard.</summary>
    internal sealed class InstallPlan
    {
        public bool OwnPython = true;
        public PythonInfo Existing;
        public string ProgramDir;
        public string UserDir;
        public string WorkspaceDir;
        public string LearnDir;
        public string ComputeProfile = "cpu";
        public bool AllUsers;
        public bool DesktopMain;
        public bool DesktopLearn;
        public string ArpKeyName = InstallRecord.DefaultArpKeyName;
        public string StartMenuOverride;
        public bool RegisterArp = true;
        public bool Quiet;

        public static string DefaultProgramDir(bool allUsers)
        {
            return allUsers
                ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "SpinalAtlas")
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\SpinalAtlas");
        }
    }

    /// <summary>
    /// Installs into a new versioned runtime and changes install.json only after offline package and runtime
    /// validation succeeds. User Workspace and Learn folders are deliberately outside the program tree.
    /// Adapted from VirtualComputer/installer/windows/Setup/Engine.cs (MIT; see THIRD_PARTY_NOTICES.md).
    /// </summary>
    internal sealed class Engine
    {
        readonly Payload payload;
        readonly ArtifactSource source;
        readonly Log log;
        public event Action<int, string> Progress;

        public Engine(Payload payload, ArtifactSource source, Log log)
        { this.payload = payload; this.source = source; this.log = log; }

        internal static bool SameDirectory(string left, string right)
        {
            if (string.IsNullOrWhiteSpace(left) || string.IsNullOrWhiteSpace(right)) return false;
            try { return string.Equals(Path.GetFullPath(left).TrimEnd('\\', '/'),
                Path.GetFullPath(right).TrimEnd('\\', '/'), StringComparison.OrdinalIgnoreCase); }
            catch (Exception) { return false; }
        }

        void Step(int percent, string text)
        {
            log.Write("== " + text);
            var handler = Progress;
            if (handler != null) handler(percent, text);
        }

        InstallSwitch switchTransaction;

        public InstallRecord Run(InstallPlan plan, InstallRecord existing, InstallAttempt attempt, CancellationToken cancel)
        {
            return Run(plan, existing, attempt, null, cancel);
        }

        public InstallRecord Run(InstallPlan plan, InstallRecord existing, InstallAttempt attempt, IncrementalPlan incremental, CancellationToken cancel)
        {
            if (!payload.HasProfile(plan.ComputeProfile))
                throw new InvalidOperationException("В этом установщике нет профиля " + plan.ComputeProfile);
            string dir = Path.GetFullPath(plan.ProgramDir);
            if (existing != null && !SameDirectory(dir, existing.ProgramDir))
                throw new InvalidOperationException("Найденная установка находится в другой папке. Выберите её каталог или отдельный пустой каталог.");
            string userRoot = string.IsNullOrWhiteSpace(plan.UserDir)
                ? InstallRecord.DefaultUserDir() : Path.GetFullPath(plan.UserDir);
            string plannedWorkspace = string.IsNullOrWhiteSpace(plan.WorkspaceDir)
                ? Path.Combine(userRoot, "Workspace") : plan.WorkspaceDir;
            string plannedLearn = string.IsNullOrWhiteSpace(plan.LearnDir)
                ? Path.Combine(userRoot, "Learn") : plan.LearnDir;
            UserData.ValidateLocations(dir, plannedWorkspace, plannedLearn);
            bool isIncremental = incremental != null && incremental.IsIncremental;
            var selected = isIncremental
                ? new List<Artifact>(incremental.NeededArtifacts)
                : payload.ArtifactsFor(plan.ComputeProfile).Where(a => plan.OwnPython || a.Kind != "python").ToList();
            var pythonArtifact = selected.FirstOrDefault(a => a.Kind == "python");
            var modelArtifact = selected.FirstOrDefault(a => a.Kind == "model");
            var docsArtifact = selected.FirstOrDefault(a => a.Kind == "documentation");
            var toolsArtifact = selected.FirstOrDefault(a => a.Kind == "runtime-tools");
            var redistArtifact = selected.FirstOrDefault(a => a.Kind == "prerequisite");
            bool hasModel = modelArtifact != null || (isIncremental && incremental.ReusedModels.Count > 0) || plan.ComputeProfile == "client";
            bool hasRedist = redistArtifact != null || HasVCRedist(null);
            if (!hasModel || docsArtifact == null || toolsArtifact == null || !hasRedist)
                throw new InvalidDataException("Манифест не содержит обязательные модель, документацию, runtime-проверку или prerequisite.");

            string runtimeId = attempt.Id;
            string runtime = Path.Combine(dir, "r", runtimeId);
            var temp = attempt.ChildEnvironment();
            string stagedDocs = Path.Combine(dir, ".docs-" + runtimeId);
            string previousDocs = existing == null ? null : existing.DocsDir;
            var previousShortcuts = existing == null ? new List<string>() : new List<string>(existing.Shortcuts ?? new List<string>());
            string previousStartMenu = existing == null ? null : existing.StartMenuDir;
            Directory.CreateDirectory(runtime);
            Step(3, "Подготовка");

            string payloadDir = Path.Combine(runtime, ".payload");
            Directory.CreateDirectory(payloadDir);
            string wheels = Path.Combine(runtime, "wheelhouse");
            Directory.CreateDirectory(wheels);

            string python;
            string pythonw = "";
            string basePython = "";
            string toolsDir = Path.Combine(runtime, "tools");
            string lockPath;
            var lockInfo = Json.Obj(payload.Profile(plan.ComputeProfile), "lock");

            if (isIncremental)
            {
                Step(6, incremental.Describe(existing.Version, payload.Version));
                var runtimeTools = source.Get(toolsArtifact, payloadDir, null, cancel);
                ExtractZip(runtimeTools, toolsDir, cancel);
                lockPath = Path.Combine(toolsDir, payload.LockFile(plan.ComputeProfile));
                if (!File.Exists(lockPath) || !string.Equals(Downloader.Sha256(lockPath, cancel), Json.Str(lockInfo, "sha256"), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Lock-файл профиля не совпадает с манифестом.");

                Step(12, "Проверка системного Visual C++ Runtime");
                if (!HasVCRedist(log.Write))
                {
                    if (redistArtifact == null)
                        throw new InvalidOperationException("В системе отсутствует требуемый Visual C++ Runtime.");
                    string redist = source.Get(redistArtifact, payloadDir, null, cancel);
                    EnsureVCRedist(redist, attempt.Temp, cancel);
                }

                Step(18, "Клонирование окружения Python без изменения прежней версии");
                string newPythonRoot = plan.OwnPython ? Path.Combine(runtime, "python") : Path.Combine(runtime, "env");
                var skipPkgs = incremental.ChangedPackages.Concat(incremental.RemovedPackages).ToList();
                RuntimeCloner.ClonePython(incremental.OldPythonRoot, newPythonRoot, skipPkgs, log.Write, cancel);
                if (plan.OwnPython)
                {
                    python = Path.Combine(newPythonRoot, "python.exe");
                    pythonw = Path.Combine(newPythonRoot, "pythonw.exe");
                }
                else
                {
                    basePython = plan.Existing != null ? Path.GetFullPath(plan.Existing.Exe) : existing.BasePython;
                    python = Path.Combine(newPythonRoot, "Scripts", "python.exe");
                    pythonw = Path.Combine(newPythonRoot, "Scripts", "pythonw.exe");
                }
                if (!File.Exists(python)) throw new InvalidDataException("После клонирования среды не найден python.exe.");
                cancel.ThrowIfCancellationRequested();

                if (incremental.Strategy == UpdateStrategy.LockDelta && incremental.ChangedPackages.Count > 0)
                {
                    var deltaWheels = selected.Where(a => a.Kind == "wheel" && !a.File.StartsWith("spinalatlas-", StringComparison.OrdinalIgnoreCase)).ToList();
                    foreach (var artifact in deltaWheels)
                    {
                        cancel.ThrowIfCancellationRequested();
                        Step(28, "Подготовка пакета " + artifact.File);
                        source.Get(artifact, wheels, null, cancel);
                    }
                    string deltaLock = WriteDeltaLock(lockPath, Path.Combine(payloadDir, "delta.lock"), incremental.ChangedPackages);
                    Step(34, "Установка обновлённых пакетов (" + incremental.ChangedPackages.Count + ")");
                    int pipDelta = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "install", "--no-index", "--find-links", wheels,
                        "--require-hashes", "--no-deps", "--disable-pip-version-check", "-r", deltaLock }, runtime, log.Write, 45 * 60 * 1000, python, temp, cancel);
                    if (pipDelta != 0) throw new InvalidOperationException("Установка дельта-пакетов завершилась с кодом " + pipDelta + ".");
                }

                Artifact spinalatlasWheel = selected.FirstOrDefault(a => a.Kind == "wheel" && a.File.StartsWith("spinalatlas-", StringComparison.OrdinalIgnoreCase));
                if (spinalatlasWheel == null) throw new InvalidDataException("В установщике нет самой программы SpinalAtlas.");
                Step(55, "Обновление SpinalAtlas " + payload.Version);
                string appWheel = source.Get(spinalatlasWheel, payloadDir, null, cancel);
                int appRc = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "install", "--no-index", "--no-deps", "--force-reinstall", appWheel }, runtime, log.Write,
                    5 * 60 * 1000, python, temp, cancel);
                if (appRc != 0) throw new InvalidOperationException("Не удалось установить SpinalAtlas из комплекта (код " + appRc + ").");

                Step(65, "Обновление путей в Scripts и окружении");
                string relocateScript = Path.Combine(toolsDir, "relocate_runtime.py");
                if (!File.Exists(relocateScript))
                    throw new InvalidDataException("В комплекте отсутствует relocate_runtime.py.");
                var relocArgs = new List<string> { "-E", "-X", "utf8", "-s", relocateScript,
                    "--old-runtime", existing.RuntimeDir, "--new-runtime", runtime, "--new-python", python };
                if (!plan.OwnPython) { relocArgs.Add("--venv-dir"); relocArgs.Add(newPythonRoot); }
                int relocRc = Proc.Run(python, relocArgs, runtime, log.Write, 5 * 60 * 1000, python, temp, cancel);
                if (relocRc != 0) throw new InvalidOperationException("Релокация окружения завершилась с кодом " + relocRc + ".");

                Step(72, "Проверка зависимостей Python");
                int check = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "check" }, runtime, log.Write,
                    5 * 60 * 1000, python, temp, cancel);
                if (check != 0) throw new InvalidOperationException("pip check обнаружил несовместимые пакеты (код " + check + ").");
            }
            else
            {
                foreach (var artifact in selected.Where(a => a.Kind == "wheel"))
                {
                    cancel.ThrowIfCancellationRequested();
                    Step(5, "Подготовка пакета " + artifact.File);
                    source.Get(artifact, wheels, null, cancel);
                }

                if (plan.OwnPython)
                {
                    if (pythonArtifact == null) throw new InvalidDataException("В комплекте нет переносимого CPython.");
                    Step(10, "Распаковка переносимого CPython " + payload.PythonVersion);
                    string archive = source.Get(pythonArtifact, payloadDir, null, cancel);
                    string pythonDir = Path.Combine(runtime, "python");
                    int count = TarGz.Extract(archive, pythonDir, "python/", cancel);
                    log.Write("Распаковано элементов Python: " + count);
                    python = Path.Combine(pythonDir, "python.exe");
                    pythonw = Path.Combine(pythonDir, "pythonw.exe");
                    if (!File.Exists(python)) throw new InvalidDataException("В архиве CPython не найден python.exe.");
                }
                else
                {
                    if (plan.Existing == null || !plan.Existing.Suitable)
                        throw new InvalidOperationException("Выбранный системный Python не прошёл проверку совместимости.");
                    basePython = Path.GetFullPath(plan.Existing.Exe);
                    Step(10, "Создание изолированного окружения CPython 3.13");
                    int venv = Proc.Run(basePython, new[] { "-E", "-X", "utf8", "-s", "-m", "venv", Path.Combine(runtime, "env") }, runtime, log.Write,
                        5 * 60 * 1000, basePython, temp, cancel);
                    if (venv != 0) throw new InvalidOperationException("Не удалось создать отдельное окружение Python (код " + venv + ").");
                    python = Path.Combine(runtime, "env", "Scripts", "python.exe");
                    pythonw = Path.Combine(runtime, "env", "Scripts", "pythonw.exe");
                    if (!File.Exists(python)) throw new InvalidDataException("После создания venv не найден python.exe.");
                }
                cancel.ThrowIfCancellationRequested();

                var runtimeTools = source.Get(toolsArtifact, payloadDir, null, cancel);
                ExtractZip(runtimeTools, toolsDir, cancel);
                lockPath = Path.Combine(toolsDir, payload.LockFile(plan.ComputeProfile));
                if (!File.Exists(lockPath) || !string.Equals(Downloader.Sha256(lockPath, cancel), Json.Str(lockInfo, "sha256"), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Lock-файл профиля не совпадает с манифестом.");

                Step(25, "Проверка системного Visual C++ Runtime");
                if (!HasVCRedist(log.Write))
                {
                    string redist = source.Get(redistArtifact, payloadDir, null, cancel);
                    EnsureVCRedist(redist, attempt.Temp, cancel);
                }

                Step(28, "Установка пакетов Python");
                int pip = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "install", "--no-index", "--find-links", wheels,
                    "--require-hashes", "--disable-pip-version-check", "-r", lockPath }, runtime, log.Write, 90 * 60 * 1000, python, temp, cancel);
                if (pip != 0) throw new InvalidOperationException("Установка пакетов из локального wheelhouse завершилась с кодом " + pip + ".");

                Artifact spinalatlasWheel = selected.FirstOrDefault(a => a.Kind == "wheel" && a.File.StartsWith("spinalatlas-", StringComparison.OrdinalIgnoreCase));
                if (spinalatlasWheel == null) throw new InvalidDataException("В установщике нет самой программы SpinalAtlas.");
                string appWheel = source.Get(spinalatlasWheel, payloadDir, null, cancel);
                int appRc = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "install", "--no-index", "--no-deps", appWheel }, runtime, log.Write,
                    5 * 60 * 1000, python, temp, cancel);
                if (appRc != 0) throw new InvalidOperationException("Не удалось установить SpinalAtlas из комплекта (код " + appRc + ").");

                int check = Proc.Run(python, new[] { "-E", "-X", "utf8", "-s", "-m", "pip", "check" }, runtime, log.Write,
                    5 * 60 * 1000, python, temp, cancel);
                if (check != 0) throw new InvalidOperationException("pip check обнаружил несовместимые пакеты (код " + check + ").");
            }

            Step(78, "Документация и веса нейросетей");
            string models = Path.Combine(runtime, "assets", "models");
            Directory.CreateDirectory(models);
            var recordedHashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (isIncremental)
            {
                foreach (var kv in incremental.ReusedModels)
                {
                    string fileName = Path.GetFileName(kv.Value);
                    string dstModel = Path.Combine(models, fileName);
                    bool linked = RuntimeCloner.TryHardLinkOrCopy(kv.Value, dstModel, cancel);
                    log.Write((linked ? "Модель подключена без копирования (NTFS hardlink): " : "Модель скопирована из прежней установки: ") + fileName);
                    Artifact meta = payload.ArtifactsFor(plan.ComputeProfile).FirstOrDefault(a => string.Equals(a.Id, kv.Key, StringComparison.OrdinalIgnoreCase));
                    if (meta == null && payload.UpdateBase != null)
                        meta = payload.UpdateBase.ReusedArtifacts.FirstOrDefault(a => string.Equals(a.Id, kv.Key, StringComparison.OrdinalIgnoreCase));
                    if (meta != null) recordedHashes[meta.File] = meta.Sha256;
                }
            }
            if (modelArtifact != null)
            {
                source.Get(modelArtifact, models, null, cancel);
                recordedHashes[modelArtifact.File] = modelArtifact.Sha256;
            }
            string docsZip = source.Get(docsArtifact, payloadDir, null, cancel);
            ExtractZip(docsZip, stagedDocs, cancel);

            string runtimeManifest = Path.Combine(runtime, "runtime-manifest.json");
            WriteRuntimeManifest(runtimeManifest, runtime, plan.ComputeProfile, payload.BuildId, payload.Version);
            string validation = Path.Combine(runtime, "runtime-validation.json");
            Step(82, plan.ComputeProfile == "client" ? "Проверка интерфейса и курса"
                : "Проверка программы и нейросетей. Расчёт на процессоре может занять несколько минут.");
            var environment = new Dictionary<string, string>(temp) { { "SPINALATLAS_MODELS", models } };
            var validationArgs = new List<string> { "-E", "-X", "utf8", "-s", Path.Combine(toolsDir, "runtime_validation.py"),
                "--profile", plan.ComputeProfile, "--lock", lockPath, "--manifest", runtimeManifest, "--output", validation };
            if (existing != null && !string.IsNullOrWhiteSpace(existing.RuntimeDir))
            {
                validationArgs.Add("--old-runtime");
                validationArgs.Add(existing.RuntimeDir);
            }
            if (incremental != null && incremental.RemovedPackages.Count > 0)
            {
                validationArgs.Add("--removed");
                validationArgs.Add(string.Join(",", incremental.RemovedPackages));
            }
            int validationRc = Proc.Run(python, validationArgs, runtime, log.Write, 45 * 60 * 1000, python, environment, cancel);
            if (validationRc != 0)
                throw new RuntimeValidationException(plan.ComputeProfile,
                    "Проверка установленной программы не пройдена. Прежняя установка, если она была, не изменилась. "
                    + ValidationFailureSummary(validation, validationRc));
            cancel.ThrowIfCancellationRequested();

            switchTransaction = new InstallSwitch(dir, plan.StartMenuOverride, plan.ArpKeyName);
            if (existing != null)
            {
                Step(89, "Остановка предыдущей версии");
                CloseExisting(existing, plan, temp, cancel);
            }
            Step(91, "Удаление временных файлов");
            if (Directory.Exists(wheels)) DeleteTreeWithoutFollowingLinks(wheels, cancel);
            if (Directory.Exists(payloadDir)) DeleteTreeWithoutFollowingLinks(payloadDir, cancel);
            cancel.ThrowIfCancellationRequested();
            Step(94, "Переключение на новую версию");
            foreach (string filename in new[] { "launcher.exe", "uninstall.exe", "spinalatlas.ico", "install.json" })
                switchTransaction.TrackFile(Path.Combine(dir, filename));
            WriteEmbedded("launcher.exe", Path.Combine(dir, "launcher.exe"));
            WriteEmbedded("launcher.exe", Path.Combine(dir, "uninstall.exe"));
            WriteEmbedded("app.ico", Path.Combine(dir, "spinalatlas.ico"));
            string newDocs = Path.Combine(dir, "docs", runtimeId);
            Directory.CreateDirectory(Path.GetDirectoryName(newDocs));
            if (Directory.Exists(newDocs)) throw new IOException("Каталог документации версии уже существует: " + newDocs);
            Directory.Move(stagedDocs, newDocs);

            var record = existing == null ? new InstallRecord() : existing.Copy();
            record.Version = payload.Version;
            record.BuildId = payload.BuildId;
            record.Mode = plan.OwnPython ? "own" : "existing";
            record.ProgramDir = dir;
            record.RuntimeId = runtimeId;
            record.RuntimeDir = runtime;
            record.Python = python;
            record.Pythonw = pythonw;
            record.BasePython = basePython;
            record.ComputeProfile = plan.ComputeProfile;
            record.LockSha256 = Json.Str(lockInfo, "sha256");
            record.PythonVersion = payload.PythonVersion;
            record.ArtifactHashes = recordedHashes;
            record.UserDir = plan.UserDir ?? "";
            record.WorkspacePath = plan.WorkspaceDir ?? "";
            record.LearnPath = plan.LearnDir ?? "";
            record.AllUsers = plan.AllUsers;
            record.ArpKeyName = plan.ArpKeyName;
            record.RegisteredArp = plan.RegisterArp;
            record.DocsPath = newDocs;
            record.DesktopMain = plan.DesktopMain;
            record.DesktopLearn = plan.DesktopLearn;
            record.InstalledAt = DateTime.Now.ToString("s");
            record.LastValidation = validation;

            // These operations can be rolled back, unlike a user's workspace.
            CreateShortcuts(record, plan);
            if (plan.RegisterArp) RegisterArp(record);
            cancel.ThrowIfCancellationRequested();
            if (!plan.AllUsers)
                UserData.Ensure(record, log.Write, temp, cancel);
            cancel.ThrowIfCancellationRequested();
            DeleteTreeWithoutFollowingLinks(attempt.Work, cancel);
            cancel.ThrowIfCancellationRequested();
            record.Save(); // Still rollback-safe until the journal is committed.
            cancel.ThrowIfCancellationRequested();
            switchTransaction.Commit();
            Step(98, "Завершение установки");
            switchTransaction.Resume(record);

            try
            {
                if (existing != null && !string.IsNullOrWhiteSpace(existing.RuntimeDir) &&
                    !SameDirectory(existing.RuntimeDir, runtime)) DeleteOwnedRuntime(existing.RuntimeDir, dir);
                if (!string.IsNullOrWhiteSpace(previousDocs) && !SameDirectory(previousDocs, newDocs))
                    DeleteOwnedDocs(previousDocs, dir);
                foreach (string oldShortcut in previousShortcuts)
                    if (!record.Shortcuts.Contains(oldShortcut, StringComparer.OrdinalIgnoreCase))
                        try { if (File.Exists(oldShortcut)) File.Delete(oldShortcut); }
                        catch (Exception e) { log.Write("Не удалось удалить прежний ярлык " + oldShortcut + ": " + e.Message); }
                if (!string.IsNullOrWhiteSpace(previousStartMenu) &&
                    !string.Equals(previousStartMenu, record.StartMenuDir, StringComparison.OrdinalIgnoreCase))
                    try { if (Directory.Exists(previousStartMenu) && Directory.GetFileSystemEntries(previousStartMenu).Length == 0) Directory.Delete(previousStartMenu); }
                    catch (Exception e) { log.Write("Не удалось удалить прежнюю пустую папку меню «Пуск»: " + e.Message); }
            }
            catch (Exception e) { log.Write("Новый runtime активен; старую версию пока не удалось очистить: " + e.Message); }
            Step(100, "Установка завершена.");
            return record;
        }

        static string WriteDeltaLock(string fullLockPath, string deltaLockPath, IEnumerable<string> changedPackages)
        {
            var wanted = new HashSet<string>(changedPackages, StringComparer.OrdinalIgnoreCase);
            var lines = new List<string>();
            foreach (string raw in File.ReadAllLines(fullLockPath, Encoding.UTF8))
            {
                string line = raw.Trim();
                if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
                int eq = line.IndexOf("==", StringComparison.Ordinal);
                if (eq <= 0) continue;
                string name = RuntimeCloner.CanonicalPackageName(line.Substring(0, eq));
                if (wanted.Contains(name)) lines.Add(line);
            }
            if (lines.Count != wanted.Count)
                throw new InvalidDataException("Не удалось сформировать дельта-список пакетов: найдено " + lines.Count + " из " + wanted.Count + ".");
            File.WriteAllLines(deltaLockPath, lines, new UTF8Encoding(false));
            return deltaLockPath;
        }

        static string ValidationFailureSummary(string reportPath, int exitCode)
        {
            try
            {
                var report = Json.Parse(File.ReadAllText(reportPath, Encoding.UTF8));
                var failures = Json.List(report, "checks").Where(check => !Json.Bool(check, "ok"))
                    .Select(check => Json.Str(check, "name") + ": " + Json.Str(check, "detail"))
                    .Take(5).ToList();
                return failures.Count == 0 ? "Код проверки: " + exitCode + "." : string.Join(Environment.NewLine, failures);
            }
            catch (Exception e) { return "Код проверки: " + exitCode + "; не удалось прочитать отчёт: " + e.Message; }
        }

        /// <summary>Закрывает только прежнюю копию. Список активных заданий сохраняется до их остановки.</summary>
        void CloseExisting(InstallRecord existing, InstallPlan plan, IDictionary<string, string> temp, CancellationToken cancel)
        {
            if (TrayControl.IsRunning(existing.LauncherExe) && !plan.Quiet && MessageBox.Show("SpinalAtlas сейчас работает. Его нужно закрыть перед обновлением. Незаконченные расчёты вернутся в очередь. Продолжить?",
                "SpinalAtlas", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes)
                throw new OperationCanceledException("Обновление отменено пользователем.");
            cancel.ThrowIfCancellationRequested();
            Autostart.Pause(existing, switchTransaction.Remember, log.Write, plan.AllUsers != existing.AllUsers, temp, cancel);
            cancel.ThrowIfCancellationRequested();
            if (!TrayControl.Close(existing, log.Write, cancel))
                throw new InvalidOperationException("SpinalAtlas не удалось закрыть. Завершите его через значок возле часов и повторите обновление.");
        }

        // Keep in sync with installer/payload.toml: never downgrade a newer v14 runtime.
        internal static bool VCRedistMeetsMinimum(bool installed, string value)
        {
            Version version;
            return installed && Version.TryParse((value ?? "").TrimStart('v', 'V'), out version)
                && version >= new Version(14, 44, 35211, 0);
        }

        internal static bool HasVCRedist(Action<string> log)
        {
            foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
            {
                try
                {
                    using (var hive = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view))
                    using (var key = hive.OpenSubKey(@"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"))
                    {
                        if (key == null) continue;
                        string version = Convert.ToString(key.GetValue("Version", ""));
                        if (string.IsNullOrWhiteSpace(version))
                            version = string.Join(".", new[] { "Major", "Minor", "Bld", "Rbld" }
                                .Select(name => Convert.ToString(key.GetValue(name, 0))));
                        if (!VCRedistMeetsMinimum(Convert.ToInt32(key.GetValue("Installed", 0)) == 1, version)) continue;
                        if (log != null) log("Microsoft Visual C++ Runtime x64 " + version + " уже установлен; файл redist не требуется.");
                        return true;
                    }
                }
                catch (Exception e) { if (log != null) log("Не удалось прочитать состояние Visual C++ Runtime: " + e.Message); }
            }
            return false;
        }

        void EnsureVCRedist(string path, string temp, CancellationToken cancel)
        {
            if (HasVCRedist(log.Write)) return;
            cancel.ThrowIfCancellationRequested();
            log.Write("Устанавливаю Microsoft Visual C++ Redistributable x64 с запросом UAC.");
            string arguments = Proc.Join(new[] { "/install", "/quiet", "/norestart", "/log", Path.Combine(temp, "vc-redist.log") });
            var psi = new ProcessStartInfo(path, arguments) { UseShellExecute = true, Verb = "runas", WorkingDirectory = Path.GetDirectoryName(path) };
            using (var process = Process.Start(psi))
            {
                if (process == null) throw new InvalidOperationException("Не удалось запустить установщик Visual C++ Runtime.");
                var timer = Stopwatch.StartNew();
                try
                {
                    while (!process.WaitForExit(250))
                    {
                        cancel.ThrowIfCancellationRequested();
                        if (timer.ElapsedMilliseconds < 5 * 60 * 1000) continue;
                        Proc.KillTree(process);
                        throw new TimeoutException("Установка Visual C++ Runtime превысила 5 минут.");
                    }
                }
                catch (OperationCanceledException) { Proc.KillTree(process); throw; }
                if (process.ExitCode != 0 && process.ExitCode != 3010)
                    throw new InvalidOperationException("Visual C++ Redistributable завершился с кодом " + process.ExitCode + ".");
                if (process.ExitCode == 3010) log.Write("Visual C++ Runtime сообщил, что может потребоваться перезагрузка Windows.");
            }
        }

        static void ExtractZip(string archive, string destination, CancellationToken cancel)
        {
            string root = Path.GetFullPath(destination).TrimEnd('\\') + "\\";
            Directory.CreateDirectory(root);
            using (var file = File.OpenRead(archive))
            using (var zip = new ZipArchive(file, ZipArchiveMode.Read))
            {
                foreach (var entry in zip.Entries)
                {
                    cancel.ThrowIfCancellationRequested();
                    if (string.IsNullOrEmpty(entry.Name)) continue;
                    ArtifactPart.ValidateRelative(entry.FullName);
                    string target = Path.GetFullPath(Path.Combine(root, entry.FullName.Replace('/', '\\')));
                    if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("Путь в архиве выходит за каталог назначения: " + entry.FullName);
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (var input = entry.Open())
                    using (var output = File.Create(target)) Downloader.Copy(input, output, cancel);
                }
            }
        }

        static void WriteRuntimeManifest(string path, string runtime, string profile, string buildId, string version)
        {
            var data = new Dictionary<string, object>
            {
                { "schema_version", 1 }, { "product", "SpinalAtlas" }, { "product_version", version },
                { "build_id", buildId }, { "runtime_root", Path.GetFullPath(runtime) },
                { "compute_profile", profile },
            };
            string temporary = path + ".tmp";
            File.WriteAllText(temporary, Json.Pretty(new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(data)), new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temporary, path, null); else File.Move(temporary, path);
        }

        static void WriteEmbedded(string name, string target)
        {
            var assembly = Assembly.GetExecutingAssembly();
            using (var input = assembly.GetManifestResourceStream(name))
            {
                if (input == null) throw new FileNotFoundException("В установщике отсутствует ресурс " + name);
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                string temp = target + ".new";
                using (var output = File.Create(temp)) input.CopyTo(output, 1 << 20);
                if (File.Exists(target))
                {
                    string backup = target + ".previous";
                    try { File.Replace(temp, target, backup, true); }
                    finally { try { if (File.Exists(backup)) File.Delete(backup); } catch (IOException) { } }
                }
                else File.Move(temp, target);
            }
        }

        static void DeleteOwnedRuntime(string runtime, string programDir)
        {
            string root = Path.GetFullPath(Path.Combine(programDir, "r")).TrimEnd('\\') + "\\";
            string full = Path.GetFullPath(runtime).TrimEnd('\\') + "\\";
            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase) || !Directory.Exists(full)) return;
            var info = new DirectoryInfo(full);
            if ((info.Attributes & FileAttributes.ReparsePoint) != 0) throw new IOException("Отказ удалять runtime через ссылку/junction: " + full);
            DeleteTreeWithoutFollowingLinks(full);
        }

        static void DeleteOwnedDocs(string docs, string programDir)
        {
            string root = Path.GetFullPath(Path.Combine(programDir, "docs")).TrimEnd('\\') + "\\";
            string full = Path.GetFullPath(docs).TrimEnd('\\') + "\\";
            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase) || !Directory.Exists(full)) return;
            var info = new DirectoryInfo(full);
            if ((info.Attributes & FileAttributes.ReparsePoint) != 0) throw new IOException("Отказ удалять документацию через ссылку/junction: " + full);
            DeleteTreeWithoutFollowingLinks(full);
        }

        internal static void DeleteTreeWithoutFollowingLinks(string directory, CancellationToken cancel = default(CancellationToken))
        {
            cancel.ThrowIfCancellationRequested();
            if ((File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Отказ удалять каталог через ссылку: " + directory);
            foreach (string file in Directory.GetFiles(directory))
            {
                cancel.ThrowIfCancellationRequested();
                if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) == 0)
                    File.SetAttributes(file, FileAttributes.Normal);
                File.Delete(file);
            }
            foreach (string child in Directory.GetDirectories(directory))
            {
                if ((File.GetAttributes(child) & FileAttributes.ReparsePoint) != 0)
                    Directory.Delete(child, false);
                else DeleteTreeWithoutFollowingLinks(child, cancel);
            }
            Directory.Delete(directory, false);
        }

        void CreateShortcuts(InstallRecord record, InstallPlan plan)
        {
            string programs = plan.StartMenuOverride ?? Environment.GetFolderPath(
                plan.AllUsers ? Environment.SpecialFolder.CommonPrograms : Environment.SpecialFolder.Programs);
            string menu = Path.Combine(programs, "SpinalAtlas");
            record.StartMenuDir = menu;
            record.Shortcuts = new List<string>();
            CreateShortcut(record, menu, "SpinalAtlas.lnk", "open", "Интерфейс SpinalAtlas");
            CreateShortcut(record, menu, "SpinalAtlas — Курс.lnk", "learn", "Учебный курс SpinalAtlas");
            CreateShortcut(record, menu, "SpinalAtlas — Консоль.lnk", "console", "Команды SpinalAtlas");
            CreateShortcut(record, menu, "SpinalAtlas — Документация.lnk", "docs", "Документация SpinalAtlas");
            CreateShortcut(record, menu, "Удалить SpinalAtlas.lnk", "uninstall", "Удалить SpinalAtlas");
            string desktop = plan.StartMenuOverride != null ? Path.Combine(plan.StartMenuOverride, "Desktop")
                : Environment.GetFolderPath(plan.AllUsers ? Environment.SpecialFolder.CommonDesktopDirectory : Environment.SpecialFolder.DesktopDirectory);
            if (plan.DesktopMain) CreateShortcut(record, desktop, "SpinalAtlas.lnk", "open", "Интерфейс SpinalAtlas");
            if (plan.DesktopLearn) CreateShortcut(record, desktop, "SpinalAtlas — Курс.lnk", "learn", "Учебный курс SpinalAtlas");
        }

        void CreateShortcut(InstallRecord record, string folder, string name, string args, string description)
        {
            string path = Path.Combine(folder, name);
            if (switchTransaction != null) switchTransaction.TrackFile(path);
            Directory.CreateDirectory(folder);
            WindowsShortcut.Save(path, record.LauncherExe, args, record.ProgramDir, description,
                Path.Combine(record.ProgramDir, "spinalatlas.ico"));
            record.Shortcuts.Add(path);
            log.Write("Ярлык: " + path);
        }

        void RegisterArp(InstallRecord record)
        {
            if (switchTransaction != null) switchTransaction.TrackRegistry(record);
            RegistryKey root = record.AllUsers ? Registry.LocalMachine : Registry.CurrentUser;
            using (var key = root.CreateSubKey(Uninstaller.ArpPathFor(record.ArpKeyName)))
            {
                key.SetValue("DisplayName", "SpinalAtlas");
                key.SetValue("DisplayVersion", record.Version);
                key.SetValue("Publisher", "SpinalAtlas");
                key.SetValue("InstallLocation", record.ProgramDir);
                key.SetValue("DisplayIcon", Path.Combine(record.ProgramDir, "spinalatlas.ico"));
                key.SetValue("UninstallString", Proc.Quote(record.UninstallExe));
                key.SetValue("QuietUninstallString", Proc.Quote(record.UninstallExe) + " /quiet");
                key.SetValue("URLInfoAbout", "https://pypi.org/project/spinalatlas/");
                key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
                key.SetValue("NoModify", 0, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 0, RegistryValueKind.DWord);
            }
        }
    }
}
