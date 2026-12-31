using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Windows.Forms;

namespace SpinalAtlas.Setup
{
    internal static class Program
    {
        public const string Title = "Установка SpinalAtlas";

        [STAThread]
        static int Main(string[] args)
        {
            DpiBootstrap.Configure();
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
            if (args.Length == 1 && string.Equals(args[0], "/internal-gpu-probe", StringComparison.OrdinalIgnoreCase))
                return GpuProbe.RunProbeProcess();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var opt = Options.Parse(args);
            if (opt.Errors.Count > 0)
            {
                string msg = opt.Errors.Contains("help") ? Options.Help : string.Join("\n", opt.Errors) + "\n\n" + Options.Help;
                if (!opt.Quiet) MessageBox.Show(msg, Title);
                Console.Error.WriteLine(msg);
                return opt.Errors.Contains("help") ? 0 : ExitCodes.BadArgs;
            }
            Session session = null;
            try
            {
                session = new Session(opt);
                if (opt.Quiet && opt.Action == "cleanup")
                {
                    session.Cleanup(opt.Dir, opt.LegacyCache, CancellationToken.None);
                    return ExitCodes.Ok;
                }
                if (opt.Action == "uninstall")
                    return opt.Quiet ? session.RunUninstallQuiet() : session.RunUninstallInteractive();
                if (opt.Quiet) return session.RunQuiet();
                using (var form = new WizardForm(session))
                {
                    Application.Run(form);
                    return form.ExitCode;
                }
            }
            catch (Exception e)
            {
                session?.Log.Write("Ошибка: " + e);
                Console.Error.WriteLine(e.Message);
                if (!opt.Quiet) MessageBox.Show(e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return ExitCodes.Error;
            }
            finally
            {
                session?.Dispose();
            }
        }
    }

    /// <summary>Общее для мастера и тихого режима: комплект, журнал, анализ, установка, переход на полный.</summary>
    internal sealed class Session : IDisposable
    {
        public readonly Options Options;
        public readonly Log Log;
        public readonly Payload Payload;
        public SystemReport Report;
        public InstallRecord Installed;

        public Session(Options options)
        {
            Options = options;
            Log = new Log(options.LogFile);
            Payload = new Payload();
            string kindLabel = Payload.IsUpdateCpu ? ", автономное обновление для процессора"
                : Payload.IsUpdateCuda ? ", автономное обновление для NVIDIA GPU (CUDA)"
                : Payload.IsFullCpu ? ", автономный установщик для процессора"
                : Payload.IsFull ? ", полный установщик"
                : Payload.ClientOnly ? ", установщик клиента"
                : ", сетевой установщик";
            Log.Write("SpinalAtlas " + BuildVersion.Text + kindLabel);
        }

        public bool IsLite { get { return !Payload.IsFull && !Payload.IsUpdate; } }
        public bool IsClient { get { return Payload.ClientOnly; } }
        public bool IsUpdate { get { return Payload.IsUpdate; } }

        public SystemReport Analyze(CancellationToken cancel = default(CancellationToken))
        {
            Report = Analysis.Run(Payload, Payload.ReadProbe(), Options.Dir, Options.ArpKeyName, Log.Write, cancel);
            Log.Write(Report.Describe(IsLite));
            return Report;
        }

        /// <summary>Что ставить: явный выбор, затем прежний профиль, затем подходящий этому компьютеру.</summary>
        public string ProfileFor(string existing)
        {
            if (Options.Compute != "auto") return Options.Compute;
            if (Payload.ClientOnly) return "client";
            if (Payload.IsFullCpu || Payload.IsUpdateCpu) return "cpu";
            if (Payload.IsUpdateCuda) return "cuda";
            return !string.IsNullOrEmpty(existing) && Payload.HasProfile(existing) ? existing : Report.RecommendedCompute;
        }

        /// <summary>План из параметров командной строки (тихий режим, повторный запуск).</summary>
        public InstallPlan PlanFromOptions(out string error)
        {
            error = null;
            bool sameExisting = Report.Existing != null && (string.IsNullOrWhiteSpace(Options.Dir) ||
                Engine.SameDirectory(Options.Dir, Report.ExistingDir));
            bool allUsers = Options.AllUsersSpecified ? Options.AllUsers :
                sameExisting ? Report.Existing.AllUsers : Options.AllUsers;
            string requestedMode = Options.Mode ?? (sameExisting ? Report.Existing.Mode : "own");
            var plan = new InstallPlan
            {
                AllUsers = allUsers,
                ProgramDir = Options.Dir ?? (Report.Existing != null ? Report.ExistingDir : InstallPlan.DefaultProgramDir(Options.AllUsers)),
                UserDir = Options.UserDir ?? (sameExisting ? Report.Existing.UserDir : null),
                WorkspaceDir = Options.WorkspaceDir ?? (sameExisting ? Report.Existing.WorkspacePath : null),
                LearnDir = Options.LearnDir ?? (sameExisting ? Report.Existing.LearnPath : null),
                DesktopMain = Options.DesktopMainSpecified ? Options.DesktopMain : sameExisting && Report.Existing.DesktopMain,
                DesktopLearn = Options.DesktopLearnSpecified ? Options.DesktopLearn : sameExisting && Report.Existing.DesktopLearn,
                ComputeProfile = ProfileFor(sameExisting ? Report.Existing.ComputeProfile : null),
                ArpKeyName = Options.ArpKeyName,
                StartMenuOverride = Options.StartMenu,
                RegisterArp = !Options.NoArp,
                Quiet = Options.Quiet,
            };
            if (!Payload.HasProfile(plan.ComputeProfile))
            {
                error = Payload.IsUpdateCpu ? "Пакет обновления CPU подходит только для установки с профилем процессора (cpu)."
                    : Payload.IsUpdateCuda ? "Пакет обновления CUDA подходит только для установки с профилем видеокарты NVIDIA (cuda)."
                    : Payload.IsFullCpu ? "Комплект Full CPU содержит только версию для процессора."
                    : "Этот установщик содержит только клиент и курс. Для всей системы нужен установщик lite или full.";
                return null;
            }
            if (plan.ComputeProfile == "cuda" && !Report.CudaSupported)
            { error = Report.CudaReason; return null; }
            if (requestedMode == "existing")
            {
                plan.OwnPython = false;
                plan.Existing = string.IsNullOrEmpty(Options.Python)
                    ? (sameExisting && !string.IsNullOrWhiteSpace(Report.Existing.BasePython)
                        ? Report.SuitablePythons.FirstOrDefault(p => string.Equals(p.Exe, Path.GetFullPath(Report.Existing.BasePython), StringComparison.OrdinalIgnoreCase))
                        : Report.SuitablePythons.FirstOrDefault())
                    : Report.Pythons.FirstOrDefault(p => string.Equals(p.Exe, Path.GetFullPath(Options.Python), StringComparison.OrdinalIgnoreCase));
                if (plan.Existing == null) { error = "Подходящий Python не найден"; return null; }
                if (!plan.Existing.Suitable) { error = "Python не подходит: " + string.Join("; ", plan.Existing.Problems); return null; }
            }
            error = ValidateAction(plan);
            if (error != null) return null;
            return plan;
        }

        public string ValidateAction(InstallPlan plan)
        {
            if (!Payload.HasProfile(plan.ComputeProfile))
                return "В этом комплекте нет профиля " + plan.ComputeProfile + ". Выберите другой установщик.";
            if (Payload.IsUpdate)
            {
                if (Options.Action == "uninstall") return null;
                if (Options.Action == "repair")
                    return "Пакет обновления не поддерживает полную переустановку (repair). Используйте полный (Full) или сетевой (Lite) установщик.";
                if (Options.Action == "modify")
                    return "Пакет обновления сохраняет текущий профиль и режим Python. Для изменения параметров используйте полный (Full) или сетевой (Lite) установщик.";
                if (Options.Action != "install")
                    return "Неизвестное действие установщика: " + Options.Action;
                if (Report == null || Report.Existing == null)
                    return "Не найдена установленная версия SpinalAtlas. Этот пакет предназначен только для обновления существующей установки ("
                        + (Payload.UpdateBase != null ? "с " + Payload.UpdateBase.FromLabel + " " : "") + "до " + Payload.Version
                        + "). Для новой установки используйте полный (Full) или сетевой (Lite) установщик.";
                if (!Engine.SameDirectory(plan.ProgramDir, Report.ExistingDir))
                    return "Пакет обновления можно применить только к существующей папке установки: " + Report.ExistingDir;
                if (!string.Equals(plan.ComputeProfile, Report.Existing.ComputeProfile, StringComparison.OrdinalIgnoreCase))
                    return "Этот пакет обновления собран для профиля " + (Payload.IsUpdateCuda ? "cuda" : "cpu")
                        + ", а установлена версия с профилем " + Report.Existing.ComputeProfile + ".";
                bool existingOwnPython = string.Equals(Report.Existing.Mode, "own", StringComparison.OrdinalIgnoreCase);
                if (plan.OwnPython != existingOwnPython)
                    return "Пакет обновления сохраняет текущий режим Python (" + Report.Existing.Mode + ").";
                return null;
            }
            if (Options.Action == "install" || Options.Action == "uninstall") return null;
            if (Options.Action != "repair" && Options.Action != "modify")
                return "Неизвестное действие установщика: " + Options.Action;
            if (Report == null || Report.Existing == null)
                return "Действие «" + Options.Action + "» требует существующую установку SpinalAtlas.";
            if (!Engine.SameDirectory(plan.ProgramDir, Report.ExistingDir))
                return "Действие «" + Options.Action + "» разрешено только для найденной установки: " + Report.ExistingDir;
            if (Options.Action == "repair")
            {
                InstallRecord existing = Report.Existing;
                if (!string.Equals(plan.ComputeProfile, existing.ComputeProfile, StringComparison.OrdinalIgnoreCase))
                    return "Состав нельзя менять при восстановлении. Выберите действие «modify».";
                bool existingOwnPython = string.Equals(existing.Mode, "own", StringComparison.OrdinalIgnoreCase);
                if (plan.OwnPython != existingOwnPython)
                    return "Режим Python нельзя менять при восстановлении. Выберите действие «modify».";
                if (plan.AllUsers != existing.AllUsers)
                    return "Область установки нельзя менять при восстановлении. Выберите действие «modify».";
                string plannedUserDir = string.IsNullOrWhiteSpace(plan.UserDir)
                    ? InstallRecord.DefaultUserDir() : plan.UserDir;
                if (!Engine.SameDirectory(plannedUserDir, existing.ResolveUserDir()))
                    return "Папку пользовательских данных нельзя менять при восстановлении. Выберите действие «modify».";
                string plannedWorkspace = string.IsNullOrWhiteSpace(plan.WorkspaceDir)
                    ? Path.Combine(plannedUserDir, "Workspace") : plan.WorkspaceDir;
                string plannedLearn = string.IsNullOrWhiteSpace(plan.LearnDir)
                    ? Path.Combine(plannedUserDir, "Learn") : plan.LearnDir;
                if (!Engine.SameDirectory(plannedWorkspace, existing.WorkspaceDir) ||
                    !Engine.SameDirectory(plannedLearn, existing.LearnDir))
                    return "Папки данных нельзя менять при восстановлении. Выберите действие «modify».";
                if (plan.Existing != null && !string.IsNullOrWhiteSpace(existing.BasePython) &&
                    !string.Equals(Path.GetFullPath(plan.Existing.Exe), Path.GetFullPath(existing.BasePython), StringComparison.OrdinalIgnoreCase))
                    return "Python нельзя менять при восстановлении. Выберите действие «modify».";
            }
            return null;
        }

        public bool NeedsElevation(InstallPlan plan)
        {
            bool replacingAllUsers = ExistingForPlan(plan) != null && Report.Existing.AllUsers;
            return !Report.IsAdmin && (plan.AllUsers || replacingAllUsers);
        }

        InstallRecord ExistingForPlan(InstallPlan plan)
        {
            return Report.Existing != null && Engine.SameDirectory(plan.ProgramDir, Report.ExistingDir)
                ? Report.Existing : null;
        }

        public void Cleanup(string directory, bool legacyCache, CancellationToken cancel)
        {
            string dir = InstallAttempt.Target(directory);
            InstallAttempt.Locked(dir, () =>
            {
                InstallAttempt.Recover(dir, Options.StartMenu, Options.ArpKeyName, true, Log.Write, cancel);
                if (legacyCache) InstallAttempt.CleanLegacyCache(cancel);
                return true;
            });
            Log.Write("Очистка завершена. Рабочие данные и активная версия сохранены.");
        }

        public InstallRecord Install(InstallPlan plan, Action<int, string> progress, CancellationToken cancel)
        {
            plan.ProgramDir = InstallAttempt.Target(plan.ProgramDir);
            string dir = plan.ProgramDir;
            return InstallAttempt.Locked(dir, () =>
            {
                var existing = InstallAttempt.Recover(dir, plan.StartMenuOverride, plan.ArpKeyName, false, Log.Write, cancel);
                if (existing == null && Directory.Exists(dir) && Directory.EnumerateFileSystemEntries(dir).Any())
                    throw new IOException("Папка программы не пуста. Для остатков прежней установки выберите «Очистить» или укажите другую папку.");
                var expected = ExistingForPlan(plan);
                if ((existing == null) != (expected == null) ||
                    (existing != null && (existing.RuntimeId != expected.RuntimeId || existing.AllUsers != expected.AllUsers)))
                    throw new IOException("Состояние установки изменилось. Запустите мастер повторно, чтобы проверить параметры.");
                bool needsRedist = !Engine.HasVCRedist(Log.Write);
                var incremental = IncrementalPlanner.Evaluate(Payload, plan, existing, Options.Action, needsRedist, Log.Write, cancel);
                Log.Write("Стратегия установки: " + incremental.Strategy + " — " + incremental.Reason);
                if (Payload.IsUpdate && !incremental.IsIncremental)
                    throw new InvalidOperationException(incremental.Reason);
                var fullSelected = Payload.ArtifactsFor(plan.ComputeProfile)
                    .Where(a => plan.OwnPython || a.Kind != "python")
                    .Where(a => needsRedist || a.Kind != "prerequisite").ToList();
                var selected = incremental.IsIncremental ? incremental.NeededArtifacts : fullSelected;
                long required = incremental.IsIncremental
                    ? RequiredIncrementalBytes(incremental.DeltaBytes)
                    : RequiredBytes(plan.ComputeProfile, fullSelected.Sum(a => a.Size));
                long available = AvailableBytes(dir);
                if (available < required)
                    throw new InsufficientSpaceException("Недостаточно места на " + Path.GetPathRoot(dir)
                        + ". С временными файлами нужно около " + FormatBytes(required) + ", свободно " + FormatBytes(available)
                        + ". Выберите другой диск для программы или освободите место.");
                cancel.ThrowIfCancellationRequested();
                var attempt = InstallAttempt.Begin(dir);
                try
                {
                    Log.Write("Кэш и временные файлы установки: " + attempt.Work);
                    Directory.CreateDirectory(attempt.Work);
                    Report.LongPaths = LongPathPolicy.Probe(attempt.Work);
                    Log.Write("Длинные пути Windows: " + Report.LongPaths.Detail);
                    LongPathPolicy.EnsureSupportedForInstall(dir, Payload.MaxWheelMemberPathChars(plan.ComputeProfile), Report.LongPaths);
                    var source = new ArtifactSource(Payload, Options.Mirror, Options.Source, Log.Write, attempt.Cache,
                        existing == null ? null : existing.RuntimeDir);
                    int percent = 0;
                    source.Status = text => progress?.Invoke(percent, text);
                    Log.Write("Проверяю " + selected.Count + " файлов до переключения установки (" + plan.ComputeProfile + ").");
                    source.Preflight(selected, MapProgress((value, title) =>
                    {
                        percent = value;
                        progress?.Invoke(value, title);
                    }, 0, 20, "Получение комплекта"), cancel);
                    cancel.ThrowIfCancellationRequested();
                    var engine = new Engine(Payload, source, Log);
                    engine.Progress += (value, text) =>
                    {
                        percent = 20 + value * 80 / 100;
                        progress?.Invoke(percent, text);
                    };
                    if (!Payload.IsUpdate && incremental.IsIncremental)
                    {
                        try
                        {
                            Installed = engine.Run(plan, existing, attempt, incremental, cancel);
                        }
                        catch (Exception incErr) when (!(incErr is OperationCanceledException) && !(incErr is InsufficientSpaceException))
                        {
                            Log.Write("Инкрементальное обновление не завершилось (" + incErr.Message + "). Переключаюсь на полную чистую установку.");
                            InstallSwitch.Recover(dir, plan.StartMenuOverride, plan.ArpKeyName);
                            string stagedRuntime = Path.Combine(dir, "r", attempt.Id);
                            if (Directory.Exists(stagedRuntime)) Engine.DeleteTreeWithoutFollowingLinks(stagedRuntime, cancel);
                            string stagedDocs = Path.Combine(dir, ".docs-" + attempt.Id);
                            if (Directory.Exists(stagedDocs)) Engine.DeleteTreeWithoutFollowingLinks(stagedDocs, cancel);
                            long fullRequired = RequiredBytes(plan.ComputeProfile, fullSelected.Sum(a => a.Size));
                            long fullAvailable = AvailableBytes(dir);
                            if (fullAvailable < fullRequired)
                                throw new InsufficientSpaceException("Инкрементальное обновление не удалось, а для полной установки недостаточно места на "
                                    + Path.GetPathRoot(dir) + " (нужно " + FormatBytes(fullRequired) + ", свободно " + FormatBytes(fullAvailable) + ").");
                            Log.Write("Проверяю полный комплект (" + fullSelected.Count + " файлов) для чистой установки.");
                            source.Preflight(fullSelected, MapProgress((value, title) =>
                            {
                                percent = value;
                                progress?.Invoke(value, title);
                            }, 0, 20, "Получение комплекта"), cancel);
                            cancel.ThrowIfCancellationRequested();
                            Installed = engine.Run(plan, existing, attempt, new IncrementalPlan(), cancel);
                        }
                    }
                    else
                    {
                        Installed = engine.Run(plan, existing, attempt, incremental, cancel);
                    }
                    attempt.Finish(Installed, CancellationToken.None);
                    Log.CopyTo(Path.Combine(dir, "install.log"));
                    return Installed;
                }
                catch (Exception failure)
                {
                    Log.Write(failure is OperationCanceledException ? "Установка отменена." : "Ошибка: " + failure.Message);
                    try
                    {
                        progress?.Invoke(0, "Удаление временных файлов…");
                        InstallSwitch.Recover(dir, plan.StartMenuOverride, plan.ArpKeyName);
                        var active = InstallRecord.Load(dir);
                        if (active == null && File.Exists(InstallRecord.PathIn(dir)))
                            throw new IOException("Не удалось прочитать install.json.");
                        attempt.Finish(active, CancellationToken.None);
                    }
                    catch (Exception cleanup)
                    {
                        throw new IOException(failure.Message + "\nНе все файлы удалось удалить. Закройте занятые файлы и повторите очистку папки "
                            + dir + ".\n" + cleanup.Message, failure);
                    }
                    throw;
                }
            });
        }

        public long RequiredBytes(string profile, long downloadBytes)
        {
            return 2 * downloadBytes + Json.Long(Payload.Profile(profile), "installed_bytes_estimate") + 512L * 1024 * 1024;
        }

        public long RequiredIncrementalBytes(long deltaBytes)
        {
            return 2 * deltaBytes + 512L * 1024 * 1024;
        }

        static long AvailableBytes(string path)
        {
            try { return new DriveInfo(Path.GetPathRoot(Path.GetFullPath(path))).AvailableFreeSpace; }
            catch (Exception e) { throw new InsufficientSpaceException("Не удалось проверить свободное место для " + path + ": " + e.Message); }
        }

        static string FormatBytes(long bytes)
        {
            return (bytes / (double)(1024L * 1024 * 1024)).ToString("0.0") + " ГиБ";
        }

        static Action<long, long> MapProgress(Action<int, string> progress, int from, int to, string title)
        {
            if (progress == null) return null;
            int last = -1;
            return (done, total) =>
            {
                if (total <= 0) return;
                int percent = from + (int)((to - from) * Math.Min(total, done) / total);
                if (percent == last) return;
                last = percent;
                progress(percent, title + ": " + (done >> 20) + " / " + (total >> 20) + " МиБ");
            };
        }

        // --- тихий режим ---------------------------------------------------------

        public int RunQuiet()
        {
            Analyze();
            string error;
            var plan = PlanFromOptions(out error);
            if (plan == null)
            {
                Log.Write(error);
                if (Options.Compute == "cuda" || (Options.Compute == "auto" && Report.Existing != null &&
                    string.Equals(Report.Existing.ComputeProfile, "cuda", StringComparison.OrdinalIgnoreCase) && !Report.CudaSupported))
                    return ExitCodes.CudaFailed;
                if (Options.Action == "repair" || Options.Action == "modify") return ExitCodes.Error;
                return error != null && error.IndexOf("Python", StringComparison.OrdinalIgnoreCase) >= 0
                    ? ExitCodes.NoPython : ExitCodes.Error;
            }
            if (NeedsElevation(plan)) { Log.Write("Для установки для всех пользователей нужны права администратора"); return ExitCodes.NeedAdmin; }
            try
            {
                Install(plan, null, CancellationToken.None);
                Log.Write("Установлено в " + plan.ProgramDir);
                return ExitCodes.Ok;
            }
            catch (DownloadFailedException e)
            {
                Log.Write("Не удалось получить файлы установки. " + e.Message);
                return ExitCodes.DownloadFailed;
            }
            catch (RuntimeValidationException e)
            {
                Log.Write(e.Message);
                return e.Profile == "cuda" ? ExitCodes.CudaFailed : ExitCodes.Error;
            }
            catch (InsufficientSpaceException e) { Log.Write(e.Message); return ExitCodes.DiskFull; }
            catch (Exception e)
            {
                Log.Write("Ошибка: " + e.Message);
                return ExitCodes.Error;
            }
        }

        public int RunUninstallQuiet()
        {
            Analyze();
            if (Report.Existing == null) { Log.Write("Установка SpinalAtlas не найдена."); return ExitCodes.Ok; }
            if (Report.Existing.AllUsers && !Report.IsAdmin)
            { Log.Write("Для удаления установки для всех пользователей запустите установщик с правами администратора."); return ExitCodes.NeedAdmin; }
            string preservedLog = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "SpinalAtlas", "logs", "uninstall.log");
            Log.CopyTo(preservedLog);
            if (!RemoveExisting()) return ExitCodes.Busy;
            return ExitCodes.Ok;
        }

        public int RunUninstallInteractive()
        {
            Analyze();
            if (Report.Existing == null)
            { MessageBox.Show("Установка SpinalAtlas не найдена.", Program.Title, MessageBoxButtons.OK, MessageBoxIcon.Information); return ExitCodes.Ok; }
            if (Report.Existing.AllUsers && !Report.IsAdmin)
            { MessageBox.Show("Для удаления SpinalAtlas для всех пользователей запустите установщик с правами администратора.", Program.Title); return ExitCodes.NeedAdmin; }
            if (MessageBox.Show("Удалить SpinalAtlas? Ваши срезы, разметка, результаты и успехи в курсе останутся на месте.",
                Program.Title, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return ExitCodes.Cancelled;
            string preservedLog = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "SpinalAtlas", "logs", "uninstall.log");
            Log.CopyTo(preservedLog);
            return RemoveExisting() ? ExitCodes.Ok : ExitCodes.Busy;
        }

        bool RemoveExisting()
        {
            string dir = InstallAttempt.Target(Report.ExistingDir);
            return InstallAttempt.Locked(dir, () =>
            {
                var active = InstallAttempt.Recover(dir, Options.StartMenu, Options.ArpKeyName, false, Log.Write, CancellationToken.None);
                return active != null && active.InstallId == Report.Existing.InstallId && Uninstaller.Remove(active, Log.Write);
            });
        }

        public void Dispose()
        {
            Payload.Dispose();
        }
    }
}
