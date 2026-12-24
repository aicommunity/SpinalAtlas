using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace SpinalAtlas.Setup
{
    /// <summary>Постоянная точка входа для ярлыков и автозапуска: папка Python меняется при обновлении, а launcher.exe остаётся.</summary>
    internal static class Program
    {
        const string Title = "SpinalAtlas";

        [STAThread]
        static int Main(string[] args)
        {
            int? configuredExit = DpiBootstrap.Run(args);
            if (configuredExit.HasValue) return configuredExit.Value;
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string exe = Process.GetCurrentProcess().MainModule.FileName;
            string programDir = Path.GetDirectoryName(exe);
            bool uninstallExe = Path.GetFileNameWithoutExtension(exe).StartsWith("uninstall", StringComparison.OrdinalIgnoreCase);
            string command = args.Length > 0 && !args[0].StartsWith("/") ? args[0].ToLowerInvariant()
                : uninstallExe ? "uninstall" : "open";
            if (command == "uninstall" && (args.Length == 0 || args[0].StartsWith("/"))) args = Prepend("uninstall", args);
            try
            {
                if (command == "uninstall") return Uninstall(exe, programDir, args);
                InstallRecord record = InstallRecord.Load(programDir);
                if (record == null) return Fail("Рядом с launcher.exe не найдена корректная install.json. Запустите восстановление установки.");
                foreach (var item in UserData.Variables(record)) Environment.SetEnvironmentVariable(item.Key, item.Value, EnvironmentVariableTarget.Process);
                UserData.Ensure(record, null);
                switch (command)
                {
                    case "open": return RunTray(record, "");
                    case "learn": return RunTray(record, "/learn");
                    case "console": return LaunchConsole(record, false);
                    case "doctor": return LaunchConsole(record, true);
                    case "docs": return OpenDocs(record);
                    case "run": return RunHidden(record, args);
                    default: return Fail("Неизвестная команда: " + command + "\nЕсть команды open, learn, console, docs, doctor, run и uninstall.");
                }
            }
            catch (Exception e) { return Fail(e.Message); }
        }

        static string[] Prepend(string first, string[] rest)
        {
            var list = new List<string> { first }; list.AddRange(rest); return list.ToArray();
        }

        /// <summary>Команда программы без окна: так работает автозапуск. Код возврата передаётся дальше.</summary>
        static int RunHidden(InstallRecord record, string[] args)
        {
            var command = new List<string> { "-E", "-X", "utf8", "-s", "-m", "spinalatlas" };
            for (int i = 1; i < args.Length; i++) command.Add(args[i]);
            var start = new ProcessStartInfo(record.Python, Proc.Join(command)) { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = record.ProgramDir };
            Proc.CleanPythonEnv(start.Environment, record.Python);
            using (var process = Process.Start(start)) { process.WaitForExit(); return process.ExitCode; }
        }

        static int LaunchConsole(InstallRecord record, bool doctor)
        {
            string folder = record.ComputeProfile == "client" ? record.LearnDir : record.WorkspaceDir;
            var psi = new ProcessStartInfo(Environment.GetEnvironmentVariable("ComSpec") ?? "cmd.exe")
            {
                UseShellExecute = false, CreateNoWindow = false, WorkingDirectory = folder,
                Arguments = "/D /K " + Proc.Quote(doctor
                    ? "title SpinalAtlas & chcp 65001 >nul & spinalatlas doctor"
                    : "title SpinalAtlas & chcp 65001 >nul & echo SpinalAtlas " + record.Version + " & echo Список команд: spinalatlas --help & echo."),
            };
            Proc.CleanPythonEnv(psi.Environment, record.Python);
            psi.Environment.Remove("PIP_NO_INPUT");
            Process.Start(psi);
            return 0;
        }

        static int OpenDocs(InstallRecord record)
        {
            string page = Path.Combine(record.DocsDir, "index.html");
            if (!File.Exists(page)) return Fail("Документация не найдена. Запустите восстановление установки.");
            Process.Start(new ProcessStartInfo(page) { UseShellExecute = true });
            return 0;
        }

        static int RunTray(InstallRecord record, string page)
        {
            string pipeName = TrayControl.PipeName(record.InstallId, record.WorkspaceDir);
            bool created;
            using (var mutex = new Mutex(true, pipeName, out created))
            {
                if (!created)
                {
                    try
                    {
                        using (var pipe = new NamedPipeClientStream(".", pipeName, PipeDirection.Out))
                        {
                            pipe.Connect(2000);
                            using (var writer = new StreamWriter(pipe, Encoding.UTF8, 1024, true)) { writer.WriteLine("open " + page); writer.Flush(); }
                        }
                        return 0;
                    }
                    catch (Exception e) { return Fail("SpinalAtlas уже запущен, но не отвечает: " + e.Message); }
                }

                string logs = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SpinalAtlas", "logs");
                Directory.CreateDirectory(logs);
                string logPath = Path.Combine(logs, "launcher.log");
                var start = new ProcessStartInfo(record.Python,
                    Proc.Join(new[] { "-E", "-X", "utf8", "-s", "-m", "spinalatlas", "launch", record.ComputeProfile == "client" ? "client" : "full" }))
                {
                    UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = record.ProgramDir, RedirectStandardInput = true,
                    RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8,
                };
                Proc.CleanPythonEnv(start.Environment, record.Python);
                start.Environment["PYTHONIOENCODING"] = "utf-8";
                Process process = Process.Start(start);
                if (process == null) return Fail("Не удалось запустить SpinalAtlas.");
                var startupError = new StringBuilder();
                var logLock = new object();
                Action<string> writeLog = line =>
                {
                    if (line == null) return;
                    lock (logLock) File.AppendAllText(logPath, DateTime.Now.ToString("s") + " " + line + Environment.NewLine, Encoding.UTF8);
                };
                process.ErrorDataReceived += (s, e) => { if (e.Data != null) { lock (startupError) startupError.AppendLine(e.Data); writeLog(e.Data); } };
                process.BeginErrorReadLine();
                string readyLine = null;
                try
                {
                    var read = process.StandardOutput.ReadLineAsync();
                    if (!read.Wait(TimeSpan.FromSeconds(120))) throw new TimeoutException("SpinalAtlas не запустился за две минуты.");
                    readyLine = read.Result;
                    if (readyLine == null || !readyLine.StartsWith("SPINALATLAS_READY\t", StringComparison.Ordinal))
                    {
                        string error; lock (startupError) error = startupError.ToString();
                        throw new InvalidOperationException(string.IsNullOrWhiteSpace(error) ? "Программа завершилась до запуска страницы." : error.Trim());
                    }
                    string json = readyLine.Substring("SPINALATLAS_READY\t".Length);
                    var data = Json.Parse(json);
                    string url = Json.Str(data, "url");
                    if (!IsLoopbackUrl(url)) throw new InvalidOperationException("Программа вернула неожиданный адрес: " + url);
                    writeLog("Запущено: " + url);
                    if (Json.Bool(data, "external"))
                    {
                        // Система уже работает как служба: значок не нужен, он бы её не останавливал.
                        Process.Start(new ProcessStartInfo(url + page) { UseShellExecute = true });
                        return 0;
                    }
                    var drain = new Thread(() => { try { while (process.StandardOutput.ReadLine() != null) { } } catch (Exception) { } }) { IsBackground = true };
                    drain.Start();
                    var context = new TrayContext(record, pipeName, url, process, mutex, logPath);
                    context.Page = page;
                    context.OpenBrowser();
                    Application.Run(context);
                    return 0;
                }
                catch (Exception e)
                {
                    try { KillTree(process); } catch (Exception) { }
                    writeLog("Ошибка запуска: " + e);
                    return Fail("Не удалось открыть SpinalAtlas: " + e.Message + "\nЖурнал: " + logPath);
                }
            }
        }

        static bool IsLoopbackUrl(string value)
        {
            Uri uri;
            return Uri.TryCreate(value, UriKind.Absolute, out uri) && uri.Scheme == "http" &&
                (uri.Host == "127.0.0.1" || uri.Host == "localhost") && uri.IsLoopback;
        }

        static void KillTree(Process process)
        {
            if (process == null || process.HasExited) return;
            try
            {
                using (var kill = Process.Start(new ProcessStartInfo("taskkill.exe", "/PID " + process.Id + " /T /F")
                    { UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true, RedirectStandardOutput = true }))
                    if (kill != null) kill.WaitForExit(5000);
            }
            catch (Exception) { try { process.Kill(); } catch (Exception) { } }
        }

        sealed class TrayContext : ApplicationContext
        {
            readonly InstallRecord record; readonly string pipeName, url, logPath;
            readonly Process server; readonly Mutex mutex; readonly NotifyIcon icon; readonly Form dispatcher;
            public string Page = "";

            public TrayContext(InstallRecord rec, string pipe, string address, Process child, Mutex owner, string log)
            {
                record = rec; pipeName = pipe; url = address; server = child; mutex = owner; logPath = log;
                dispatcher = new Form { ShowInTaskbar = false, ShowIcon = false, Opacity = 0,
                    FormBorderStyle = FormBorderStyle.FixedToolWindow, WindowState = FormWindowState.Minimized };
                dispatcher.Show(); dispatcher.Hide();
                var menu = new ContextMenuStrip();
                menu.Items.Add("Открыть SpinalAtlas", null, (s, e) => { Page = ""; OpenBrowser(); });
                menu.Items.Add("Открыть курс", null, (s, e) => { Page = "/learn"; OpenBrowser(); });
                menu.Items.Add("Папка с данными", null, (s, e) => OpenFolder());
                menu.Items.Add("Журнал", null, (s, e) => OpenLog());
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Завершить", null, (s, e) => Shutdown());
                string iconPath = Path.Combine(rec.ProgramDir, "spinalatlas.ico");
                icon = new NotifyIcon { Icon = File.Exists(iconPath) ? new Icon(iconPath) : SystemIcons.Application,
                    Text = "SpinalAtlas", ContextMenuStrip = menu, Visible = true };
                icon.DoubleClick += (s, e) => OpenBrowser();
                server.EnableRaisingEvents = true;
                server.Exited += (s, e) => { try { dispatcher.BeginInvoke((Action)ExitThread); } catch (InvalidOperationException) { } };
                if (server.HasExited) dispatcher.BeginInvoke((Action)ExitThread);
                new Thread(PipeLoop) { IsBackground = true, Name = "SpinalAtlas tray pipe" }.Start();
            }

            public void OpenBrowser()
            {
                try { Process.Start(new ProcessStartInfo(url + Page) { UseShellExecute = true }); }
                catch (Exception e) { MessageBox.Show("Не удалось открыть браузер: " + e.Message + "\nАдрес: " + url, Title, MessageBoxButtons.OK, MessageBoxIcon.Error); }
            }
            void OpenFolder() { try { Process.Start(new ProcessStartInfo("explorer.exe", Proc.Quote(record.ComputeProfile == "client" ? record.LearnDir : record.WorkspaceDir)) { UseShellExecute = false }); } catch (Exception e) { MessageBox.Show(e.Message, Title); } }
            void OpenLog() { try { Process.Start(new ProcessStartInfo(logPath) { UseShellExecute = true }); } catch (Exception e) { MessageBox.Show(e.Message, Title); } }

            void PipeLoop()
            {
                while (!server.HasExited)
                {
                    try
                    {
                        var security = new PipeSecurity();
                        security.SetAccessRuleProtection(true, false);
                        security.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,
                            PipeAccessRights.FullControl, AccessControlType.Allow));
                        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                            PipeAccessRights.FullControl, AccessControlType.Allow));
                        using (var pipe = new NamedPipeServerStream(pipeName, PipeDirection.In, 1,
                            PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 0, 0, security))
                        {
                            pipe.WaitForConnection();
                            using (var reader = new StreamReader(pipe, Encoding.UTF8))
                            {
                                string command = reader.ReadLine();
                                if (command != null && command.StartsWith("open ", StringComparison.Ordinal))
                                {
                                    string page = command.Substring(5) == "/learn" ? "/learn" : "";
                                    dispatcher.BeginInvoke((Action)(() => { Page = page; OpenBrowser(); }));
                                }
                                else if (command == "shutdown") dispatcher.BeginInvoke((Action)Shutdown);
                            }
                        }
                    }
                    catch (Exception) { return; }
                }
            }

            /// <summary>Закрытый ввод — просьба остановиться: вычислитель успеет вернуть задание в очередь.</summary>
            void Shutdown()
            {
                try { icon.Text = "SpinalAtlas останавливается…"; server.StandardInput.Close(); } catch (Exception) { }
                if (!server.WaitForExit(40000)) KillTree(server);
                ExitThread();
            }

            protected override void ExitThreadCore()
            {
                if (icon != null) { icon.Visible = false; icon.Dispose(); }
                if (dispatcher != null) dispatcher.Dispose();
                if (server != null && !server.HasExited) KillTree(server);
                if (mutex != null) { try { mutex.ReleaseMutex(); } catch (ApplicationException) { } }
                base.ExitThreadCore();
            }
        }

        static int Uninstall(string exe, string programDir, string[] args)
        {
            bool quiet = Array.Exists(args, a => a.Equals("/quiet", StringComparison.OrdinalIgnoreCase));
            int fromIndex = Array.FindIndex(args, a => a.Equals("/from", StringComparison.OrdinalIgnoreCase));
            string target = fromIndex >= 0 && fromIndex + 1 < args.Length ? args[fromIndex + 1] : programDir;
            InstallRecord record = InstallRecord.Load(target);
            if (record == null) return Fail("Не найдено install.json в " + target);
            string rest = "uninstall /from " + Proc.Quote(target) + (quiet ? " /quiet" : "");
            if (record.AllUsers && !IsAdmin())
            {
                string copy = CopyToTemp(exe);
                try { var elevated = Process.Start(new ProcessStartInfo(copy, rest) { UseShellExecute = true, Verb = "runas" });
                    if (quiet && elevated != null) { elevated.WaitForExit(); return elevated.ExitCode; } return 0; }
                catch (System.ComponentModel.Win32Exception) { return Fail("Для удаления нужны права администратора."); }
            }
            if (exe.StartsWith(target.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            {
                string copy = CopyToTemp(exe); var child = Process.Start(new ProcessStartInfo(copy, rest) { UseShellExecute = false });
                if (quiet && child != null) { child.WaitForExit(); return child.ExitCode; } return 0;
            }
            if (!quiet && MessageBox.Show("Удалить SpinalAtlas " + record.Version + "?\n\nСрезы, результаты и успехи в курсе останутся в папке\n" + record.ResolveUserDir(), Title, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return 5;
            if (!TrayControl.Close(record, null)) return quiet ? 9 : Fail("Завершите SpinalAtlas через значок возле часов и повторите удаление.");
            var log = new List<string>(); bool removed = Uninstaller.Remove(record, log.Add); Uninstaller.ScheduleSelfDelete(exe);
            bool onlyLauncherLeft = Directory.Exists(target) && Array.TrueForAll(Directory.GetFileSystemEntries(target),
                f => Array.Exists(new[] { "launcher.exe", "uninstall.exe", InstallRecord.FileName },
                    name => string.Equals(name, Path.GetFileName(f), StringComparison.OrdinalIgnoreCase)));
            if (!removed && onlyLauncherLeft) { Uninstaller.Remove(record, log.Add, false); Uninstaller.ScheduleDirDelete(target); }
            bool ok = !Directory.Exists(target) || (!removed && onlyLauncherLeft);
            if (!quiet) MessageBox.Show(ok ? "SpinalAtlas удалён. Ваши данные сохранены." : "Удаление не завершено:\n" + target,
                Title, MessageBoxButtons.OK, ok ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
            return ok ? 0 : 1;
        }

        static string CopyToTemp(string exe)
        {
            string tmp = Path.Combine(Path.GetTempPath(), "spinalatlas-uninstall-" + Guid.NewGuid().ToString("N").Substring(0, 8) + ".exe");
            File.Copy(exe, tmp, true); return tmp;
        }
        static bool IsAdmin() { return new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator); }
        static int Fail(string message) { MessageBox.Show(message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error); return 1; }
    }
}
