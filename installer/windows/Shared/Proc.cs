using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

namespace SpinalAtlas.Setup
{
    /// <summary>Запуск процессов (Python, pip) с очищенным окружением и записью вывода в журнал.</summary>
    internal static class Proc
    {
        /// <summary>Переменные, которые ломают чужой Python (например, PYTHONHOME от другой версии).</summary>
        public static readonly string[] PythonVars =
        {
            "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE",
            "PYTHONSAFEPATH", "PYTHONNOUSERSITE", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "CONDA_PREFIX",
            "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_FIND_LINKS", "PIP_NO_INDEX", "PIP_CONFIG_FILE",
            "PIP_TRUSTED_HOST", "PIP_CERT", "PIP_CLIENT_CERT",
        };

        public static string Quote(string arg)
        {
            if (arg.Length > 0 && arg.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return arg;
            var sb = new StringBuilder("\"");
            int slashes = 0;
            foreach (char c in arg)
            {
                if (c == '\\') { slashes++; continue; }
                if (c == '"') { sb.Append('\\', slashes * 2 + 1).Append('"'); slashes = 0; continue; }
                sb.Append('\\', slashes).Append(c);
                slashes = 0;
            }
            sb.Append('\\', slashes * 2).Append('"');
            return sb.ToString();
        }

        public static string Join(IEnumerable<string> args)
        {
            var parts = new List<string>();
            foreach (var a in args) parts.Add(Quote(a));
            return string.Join(" ", parts);
        }

        /// <summary>Убрать переменные PYTHON* и поставить папки Python первыми в PATH.</summary>
        public static void CleanPythonEnv(IDictionary<string, string> env, string pythonExe)
        {
            foreach (var v in PythonVars) env.Remove(v);
            if (string.IsNullOrEmpty(pythonExe)) return;
            string dir = Path.GetDirectoryName(pythonExe);
            var dirs = new List<string> { dir };
            string scripts = Path.Combine(dir, "Scripts");
            if (Directory.Exists(scripts)) dirs.Add(scripts);
            string path;
            env.TryGetValue("PATH", out path);
            env["PATH"] = string.Join(";", dirs) + ";" + (path ?? "");
            env["PYTHONIOENCODING"] = "utf-8";
            env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1";
            env["PIP_NO_INPUT"] = "1";
        }

        /// <summary>Запустить и дождаться. Вывод построчно уходит в log. Возвращает код выхода.</summary>
        public static int Run(string exe, IEnumerable<string> args, string cwd, Action<string> log,
                              int timeoutMs = 30 * 60 * 1000, string pythonForEnv = null,
                              IDictionary<string, string> extraEnvironment = null,
                              CancellationToken cancellation = default(CancellationToken))
        {
            var psi = new ProcessStartInfo(exe, Join(args))
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = cwd ?? Environment.CurrentDirectory,
            };
            CleanPythonEnv(psi.Environment, pythonForEnv ?? exe);
            if (extraEnvironment != null)
                foreach (var item in extraEnvironment) psi.Environment[item.Key] = item.Value;
            if (log != null) log("> " + exe + " " + psi.Arguments);
            try { return Execute(psi, timeoutMs, log, log, cancellation); }
            catch (OperationCanceledException)
            {
                if (log != null) log("Остановка по отмене: " + Path.GetFileName(exe));
                throw;
            }
            catch (TimeoutException e) { if (log != null) log(e.Message); throw; }
        }

        /// <summary>Запустить и вернуть stdout целиком (для проверки Python).</summary>
        public static string Capture(string exe, IEnumerable<string> args, int timeoutMs, out int exitCode,
                                     CancellationToken cancel = default(CancellationToken))
        {
            var psi = new ProcessStartInfo(exe, Join(args))
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
            };
            CleanPythonEnv(psi.Environment, exe);
            exitCode = -1;
            try
            {
                var output = new StringBuilder();
                exitCode = Execute(psi, timeoutMs, line => output.AppendLine(line), null, cancel);
                return output.ToString();
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { return null; }
        }

        static int Execute(ProcessStartInfo psi, int timeoutMs, Action<string> stdout, Action<string> stderr,
                           CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            using (var p = new Process { StartInfo = psi })
            {
                var outputDone = new TaskCompletionSource<bool>();
                var errorDone = new TaskCompletionSource<bool>();
                p.OutputDataReceived += (s, e) => { if (e.Data == null) outputDone.TrySetResult(true); else if (stdout != null) stdout(e.Data); };
                p.ErrorDataReceived += (s, e) => { if (e.Data == null) errorDone.TrySetResult(true); else if (stderr != null) stderr(e.Data); };
                p.Start();
                try
                {
                    using (var job = TrackChildren(p))
                    {
                        p.BeginOutputReadLine();
                        p.BeginErrorReadLine();
                        var timer = Stopwatch.StartNew();
                        while (!p.WaitForExit(100))
                        {
                            cancel.ThrowIfCancellationRequested();
                            if (timer.ElapsedMilliseconds >= timeoutMs)
                                throw new TimeoutException("Превышено время ожидания " + Path.GetFileName(psi.FileName)
                                    + " (" + TimeSpan.FromMilliseconds(timeoutMs).TotalSeconds + " с).");
                        }
                    }
                    // WaitForExit() with no timeout can block forever on inherited pipe handles.
                    cancel.ThrowIfCancellationRequested();
                    if (!Task.WhenAll(outputDone.Task, errorDone.Task).Wait(2000, cancel))
                        throw new TimeoutException("Не завершилось чтение вывода " + Path.GetFileName(psi.FileName) + ".");
                    return p.ExitCode;
                }
                catch
                {
                    if (!p.WaitForExit(250)) KillTree(p);
                    throw;
                }
            }
        }

        // Kill-on-close covers both cancellation and an interrupted installer. A parent Windows
        // job may forbid nested jobs, so keep taskkill as a fallback for that configuration.
        [StructLayout(LayoutKind.Sequential)]
        struct JobLimits
        {
            public long ProcessTime, JobTime;
            public uint Flags;
            public UIntPtr MinWorkingSet, MaxWorkingSet;
            public uint ActiveProcesses;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
            public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
            public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        static extern SafeFileHandle CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll")]
        static extern bool SetInformationJobObject(SafeFileHandle job, int type, ref JobLimits limits, int size);
        [DllImport("kernel32.dll")]
        static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);

        static SafeFileHandle TrackChildren(Process p)
        {
            const int JobObjectExtendedLimitInformation = 9;
            const uint KillOnJobClose = 0x2000;
            var job = CreateJobObject(IntPtr.Zero, null);
            var limits = new JobLimits { Flags = KillOnJobClose };
            if (!job.IsInvalid && SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref limits,
                Marshal.SizeOf(typeof(JobLimits))) && AssignProcessToJobObject(job, p.Handle)) return job;
            job.Dispose();
            return null;
        }

        public static void KillTree(Process process)
        {
            if (process == null) return;
            try
            {
                if (process.HasExited) return;
                using (var kill = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "taskkill.exe"),
                    "/PID " + process.Id + " /T /F") { UseShellExecute = false, CreateNoWindow = true }))
                {
                    if (kill != null && !kill.WaitForExit(2000)) kill.Kill();
                }
            }
            catch (Exception) { }
            try
            {
                if (!process.HasExited) process.Kill();
                process.WaitForExit(2000);
            }
            catch (Exception) { }
        }
    }
}
