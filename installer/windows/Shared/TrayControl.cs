using System;
using System.Diagnostics;
using System.IO.Pipes;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;

namespace SpinalAtlas.Setup
{
    /// <summary>Связь со значком возле часов: открыть страницу, закрыть программу перед обновлением и удалением.</summary>
    internal static class TrayControl
    {
        public static string PipeName(string installId, string workspace)
        {
            string sid = WindowsIdentity.GetCurrent().User == null
                ? Environment.UserName
                : WindowsIdentity.GetCurrent().User.Value;
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(
                    sid + "\n" + installId + "\n" + System.IO.Path.GetFullPath(workspace).TrimEnd('\\').ToUpperInvariant()));
                return "SpinalAtlas-" + BitConverter.ToString(hash, 0, 16).Replace("-", "");
            }
        }

        public static bool Send(string installId, string workspace, string command, int timeoutMs)
        {
            try
            {
                using (var pipe = new NamedPipeClientStream(".", PipeName(installId, workspace), PipeDirection.Out))
                {
                    pipe.Connect(timeoutMs);
                    using (var writer = new System.IO.StreamWriter(pipe, Encoding.UTF8, 1024, true))
                    { writer.WriteLine(command); writer.Flush(); }
                }
                return true;
            }
            catch (TimeoutException) { return false; }
            catch (InvalidOperationException) { return false; }
            catch (System.IO.IOException) { return false; }
        }

        /// <summary>Закрывает значок и систему этой установки. Незаконченные расчёты возвращаются в очередь.</summary>
        public static bool Close(InstallRecord record, Action<string> log, CancellationToken cancel = default(CancellationToken))
        {
            if (IsRunning(record.LauncherExe) && Send(record.InstallId, record.WorkspaceDir, "shutdown", 3000))
                WaitForExit(record.LauncherExe, 45000, cancel);
            // Другая установка может использовать ту же рабочую папку. Её up.lock не даёт права на остановку.
            return WaitForExit(record.LauncherExe, 10000, cancel);
        }

        public static bool WaitForExit(string executable, int timeoutMs, CancellationToken cancel = default(CancellationToken))
        {
            string expected = System.IO.Path.GetFullPath(executable);
            var until = DateTime.UtcNow.AddMilliseconds(timeoutMs);
            do
            {
                if (!IsRunning(expected)) return true;
                cancel.ThrowIfCancellationRequested();
                Thread.Sleep(100);
            } while (DateTime.UtcNow < until);
            return false;
        }

        public static bool IsRunning(string executable)
        {
            string expected = System.IO.Path.GetFullPath(executable);
            foreach (var process in Process.GetProcessesByName("launcher"))
            {
                try
                {
                    if (string.Equals(process.MainModule.FileName, expected, StringComparison.OrdinalIgnoreCase))
                        return true;
                }
                catch (Exception) { }
                finally { process.Dispose(); }
            }
            return false;
        }
    }
}
