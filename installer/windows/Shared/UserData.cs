using System;
using System.Collections.Generic;
using System.IO;

namespace SpinalAtlas.Setup
{
    /// <summary>Папки пользователя и запуск установленной программы. Существующие файлы не заменяются.</summary>
    internal static class UserData
    {
        /// <summary>Переменные, по которым программа находит свои папки. Имена — в spinalatlas/core/paths.py и core/nets.py.</summary>
        public static Dictionary<string, string> Variables(InstallRecord record)
        {
            return new Dictionary<string, string>
            {
                { "SPINALATLAS_HOME", record.WorkspaceDir }, { "SPINALATLAS_LEARN", record.LearnDir },
                { "SPINALATLAS_MODELS", Path.Combine(record.RuntimeDir, "assets", "models") },
                { "SPINALATLAS_LAUNCHER", record.LauncherExe },
            };
        }

        public static int Python(InstallRecord record, Action<string> log, params string[] command)
        {
            var args = new List<string> { "-E", "-X", "utf8", "-s", "-m", "spinalatlas" };
            args.AddRange(command);
            return Proc.Run(record.Python, args, record.ProgramDir, log, 2 * 60 * 1000, record.Python, Variables(record));
        }

        public static void Ensure(InstallRecord record, Action<string> log)
        {
            ValidateLocations(record.ProgramDir, record.WorkspaceDir, record.LearnDir);
            Directory.CreateDirectory(record.LearnDir);
            if (record.ComputeProfile == "client" || File.Exists(Path.Combine(record.WorkspaceDir, "spinalatlas.json"))) return;
            Directory.CreateDirectory(record.WorkspaceDir);
            int rc = Python(record, log, "init");
            if (rc != 0) throw new InvalidOperationException("Не удалось подготовить рабочее пространство " + record.WorkspaceDir + " (код " + rc + ").");
        }

        /// <summary>Работает ли система этого рабочего пространства: её замок занят, пока жив надзиратель.</summary>
        public static bool IsRunning(InstallRecord record)
        {
            string path = Path.Combine(record.WorkspaceDir, "state", "up.lock");
            if (!File.Exists(path)) return false;
            try
            {
                using (var file = new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite | FileShare.Delete))
                {
                    file.Lock(0, 1);
                    file.Unlock(0, 1);
                }
                return false;
            }
            catch (IOException) { return true; }
            catch (UnauthorizedAccessException) { return false; }
        }

        public static void ValidateLocations(string program, string workspace, string learn)
        {
            if (Overlaps(program, workspace) || Overlaps(program, learn) || Overlaps(workspace, learn))
                throw new InvalidOperationException("Папки программы, рабочего пространства и курса не должны совпадать или лежать одна в другой.");
        }

        static bool Overlaps(string left, string right)
        {
            string a = Path.GetFullPath(left).TrimEnd('\\', '/');
            string b = Path.GetFullPath(right).TrimEnd('\\', '/');
            return SameOrParent(a, b) || SameOrParent(b, a);
        }

        static bool SameOrParent(string parent, string child)
        {
            return string.Equals(parent, child, StringComparison.OrdinalIgnoreCase) ||
                child.StartsWith(parent + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
        }
    }
}
