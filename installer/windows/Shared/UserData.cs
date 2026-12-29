using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;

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
                { "SPINALATLAS_INSTALL_ID", record.InstallId },
                { "SPINALATLAS_INSTALL_SCOPE", record.AllUsers ? "machine" : "user" },
            };
        }

        public static int Python(InstallRecord record, Action<string> log, params string[] command)
        {
            var args = new List<string> { "-E", "-X", "utf8", "-s", "-m", "spinalatlas" };
            args.AddRange(command);
            return Proc.Run(record.Python, args, record.ProgramDir, log, 2 * 60 * 1000, record.Python, Variables(record));
        }

        public static void Ensure(InstallRecord record, Action<string> log,
            IDictionary<string, string> temp = null, CancellationToken cancel = default(CancellationToken))
        {
            ValidateLocations(record.ProgramDir, record.WorkspaceDir, record.LearnDir);
            Directory.CreateDirectory(record.LearnDir);
            if (record.ComputeProfile == "client" || File.Exists(Path.Combine(record.WorkspaceDir, "spinalatlas.json"))) return;
            Directory.CreateDirectory(record.WorkspaceDir);
            var env = Variables(record);
            if (temp != null) foreach (var item in temp) env[item.Key] = item.Value;
            int rc = Proc.Run(record.Python, new[] { "-E", "-X", "utf8", "-s", "-m", "spinalatlas", "init" },
                record.ProgramDir, log, 2 * 60 * 1000, record.Python, env, cancel);
            if (rc != 0) throw new InvalidOperationException("Не удалось подготовить рабочее пространство " + record.WorkspaceDir + " (код " + rc + ").");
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
