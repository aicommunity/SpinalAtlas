using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace SpinalAtlas.Setup
{
    // Write-ahead backups cover every externally visible switch operation.
    internal sealed class InstallSwitch
    {
        readonly string directory;
        readonly string journal;
        readonly string startMenuOverride;
        readonly string arpKeyName;
        readonly JavaScriptSerializer serializer = new JavaScriptSerializer();
        readonly List<Dictionary<string, object>> files = new List<Dictionary<string, object>>();
        readonly List<string> paused = new List<string>();
        Dictionary<string, object> registry;
        bool committed;

        public InstallSwitch(string programDir, string startMenuOverride = null, string arpKeyName = InstallRecord.DefaultArpKeyName)
        {
            this.startMenuOverride = startMenuOverride;
            this.arpKeyName = arpKeyName;
            directory = Path.Combine(ProgramFolder(programDir), ".install-switch");
            journal = Path.Combine(directory, "journal.json");
            CheckPath(directory);
            if (Directory.Exists(directory))
                throw new IOException("Незавершённое переключение установки: " + directory);
            Directory.CreateDirectory(directory);
            Save();
        }

        void Save()
        {
            var value = new Dictionary<string, object> {
                { "files", files }, { "registry", registry }, { "committed", committed }, { "paused", paused }
            };
            string temp = journal + ".tmp";
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                byte[] bytes = Encoding.UTF8.GetBytes(serializer.Serialize(value));
                stream.Write(bytes, 0, bytes.Length);
                stream.Flush(true);
            }
            if (File.Exists(journal)) File.Replace(temp, journal, null); else File.Move(temp, journal);
        }

        public void TrackFile(string target)
        {
            target = Path.GetFullPath(target);
            if (files.Any(item => string.Equals((string)item["target"], target, StringComparison.OrdinalIgnoreCase))) return;
            CheckTarget(Path.GetDirectoryName(directory), target, startMenuOverride);
            // WriteEmbedded and InstallRecord.Save use reserved temporary names.
            // Do not overwrite or later remove a file found here before the switch.
            if (ScratchFiles(target).Any())
                throw new IOException("Временные файлы уже существуют рядом с " + target);
            bool existed = File.Exists(target);
            string backup = files.Count.ToString("D4") + ".bak";
            if (existed) File.Copy(target, Path.Combine(directory, backup), false);
            files.Add(new Dictionary<string, object> { { "target", target }, { "backup", backup }, { "existed", existed },
                { "created_parent", !Directory.Exists(Path.GetDirectoryName(target)) } });
            Save();
        }

        public void TrackRegistry(InstallRecord record)
        {
            RegistryKey root = record.AllUsers ? Registry.LocalMachine : Registry.CurrentUser;
            string path = Uninstaller.ArpPathFor(record.ArpKeyName);
            if (!Same(path, Uninstaller.ArpPathFor(arpKeyName)))
                throw new IOException("Ключ удаления не соответствует параметрам установки.");
            var values = new List<Dictionary<string, object>>();
            bool existed;
            using (var key = root.OpenSubKey(path))
            {
                existed = key != null;
                if (key != null)
                    foreach (string name in key.GetValueNames())
                        values.Add(new Dictionary<string, object> { { "name", name }, { "kind", (int)key.GetValueKind(name) },
                            { "value", key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames) } });
            }
            registry = new Dictionary<string, object> { { "all_users", record.AllUsers }, { "path", path },
                { "existed", existed }, { "values", values } };
            Save();
        }

        public void Remember(string name)
        {
            paused.Add(name);
            Save();
        }

        public void Commit()
        {
            committed = true;
            Save();
        }

        public void Resume(InstallRecord record)
        {
            Autostart.Resume(record, paused);
            // A cleanup failure after this durable marker must not roll back an active runtime.
            try { Cleanup(); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
        public void Rollback() { Recover(Path.GetDirectoryName(directory), startMenuOverride, arpKeyName); }

        static bool Same(string a, string b) { return string.Equals(a, b, StringComparison.OrdinalIgnoreCase); }

        static string ProgramFolder(string path)
        {
            string full = Path.GetFullPath(path);
            if (Same(full.TrimEnd('\\', '/'), Path.GetPathRoot(full).TrimEnd('\\', '/')))
                throw new IOException("Корень диска не может быть папкой установки.");
            return full.TrimEnd('\\', '/');
        }

        internal static void CheckPath(string path)
        {
            for (string part = path; part != null; part = Path.GetDirectoryName(part))
            {
                try
                {
                    if ((File.GetAttributes(part) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("Отказ восстанавливать через ссылку или junction: " + part);
                }
                catch (FileNotFoundException) { }
                catch (DirectoryNotFoundException) { }
            }
        }

        // The journal is persisted in the selected folder. Never use it to
        // choose an arbitrary file, registry key or shortcut directory.
        static void CheckTarget(string programDir, string target, string startMenuOverride)
        {
            string folder = Path.GetDirectoryName(target);
            string name = Path.GetFileName(target);
            var programFiles = new[] { "launcher.exe", "uninstall.exe", "spinalatlas.ico", InstallRecord.FileName };
            var desktopLinks = new[] { "SpinalAtlas.lnk", "SpinalAtlas — Курс.lnk" };
            var menuLinks = new[] { "SpinalAtlas — Консоль.lnk", "SpinalAtlas — Документация.lnk", "Удалить SpinalAtlas.lnk" };
            bool valid = Same(folder, programDir) && programFiles.Contains(name, StringComparer.OrdinalIgnoreCase);
            foreach (bool machine in new[] { false, true })
            {
                if (valid) break;
                string programs = startMenuOverride ?? Environment.GetFolderPath(machine
                    ? Environment.SpecialFolder.CommonPrograms : Environment.SpecialFolder.Programs);
                string desktop = startMenuOverride != null ? Path.Combine(startMenuOverride, "Desktop")
                    : Environment.GetFolderPath(machine ? Environment.SpecialFolder.CommonDesktopDirectory : Environment.SpecialFolder.DesktopDirectory);
                bool desktopLink = desktopLinks.Contains(name, StringComparer.OrdinalIgnoreCase);
                valid = (!string.IsNullOrEmpty(programs) && Same(folder, Path.GetFullPath(Path.Combine(programs, "SpinalAtlas")))
                    && (desktopLink || menuLinks.Contains(name, StringComparer.OrdinalIgnoreCase)))
                    || (!string.IsNullOrEmpty(desktop) && Same(folder, Path.GetFullPath(desktop)) && desktopLink);
            }
            if (!valid || !Same(target, Path.GetFullPath(target)) || Directory.Exists(target))
                throw new IOException("Недопустимый путь в журнале восстановления: " + target);
            CheckPath(target);
        }

        static IEnumerable<string> ScratchFiles(string target)
        {
            if (Same(Path.GetExtension(target), ".lnk")) yield break;
            if (Same(Path.GetFileName(target), InstallRecord.FileName))
            {
                if (File.Exists(target + ".bak")) yield return target + ".bak";
                foreach (string file in Directory.EnumerateFiles(Path.GetDirectoryName(target), "install.json.*.tmp"))
                    if (Regex.IsMatch(Path.GetFileName(file), @"^install\.json\.[0-9a-f]{32}\.tmp$")) yield return file;
            }
            else
            {
                if (File.Exists(target + ".new")) yield return target + ".new";
                if (File.Exists(target + ".previous")) yield return target + ".previous";
            }
        }

        static void CheckDirectory(string directory)
        {
            CheckPath(directory);
            foreach (string path in Directory.EnumerateFileSystemEntries(directory))
            {
                if ((File.GetAttributes(path) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0 ||
                    !Regex.IsMatch(Path.GetFileName(path), @"\A(journal\.json(\.tmp|\.done)?|00(0[0-9]|10)\.bak)\z"))
                    throw new IOException("Посторонний файл или ссылка в папке восстановления: " + path);
            }
            if (File.Exists(Path.Combine(directory, "journal.json")) && File.Exists(Path.Combine(directory, "journal.json.done")))
                throw new IOException("Одновременно найдены открытый и закрытый журналы в " + directory);
        }

        public static void Recover(string programDir, string startMenuOverride = null, string arpKeyName = InstallRecord.DefaultArpKeyName)
        {
            programDir = ProgramFolder(programDir);
            string directory = Path.Combine(programDir, ".install-switch");
            string journal = Path.Combine(directory, "journal.json");
            if (!Directory.Exists(directory)) return;
            CheckDirectory(directory);
            if (!File.Exists(journal))
            {
                // A stop while creating the initial journal cannot have changed a tracked file.
                // A retired journal means that rollback or resume already finished.
                if (File.Exists(journal + ".done") ||
                    Directory.EnumerateFileSystemEntries(directory).All(p => p == journal + ".tmp"))
                {
                    CleanupDirectory(directory);
                    return;
                }
                throw new IOException("Нет журнала восстановления: " + directory);
            }
            var serializer = new JavaScriptSerializer();
            var value = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(journal, Encoding.UTF8));
            bool committed = (bool)value["committed"];
            var files = ((System.Collections.IEnumerable)value["files"]).Cast<Dictionary<string, object>>().ToList();
            // TrackFile may have copied the next file just before a crash, but
            // no later backup can exist until this journal has been replaced.
            foreach (string file in Directory.EnumerateFiles(directory, "*.bak"))
            {
                int index = int.Parse(Path.GetFileNameWithoutExtension(file));
                if (index > files.Count || (index < files.Count && !Json.Bool(files[index], "existed")))
                    throw new IOException("Лишняя резервная копия: " + file);
            }
            var scratch = new List<string>();
            var createdFolders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var targets = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            // Validate every entry before changing even the first target. A
            // missing backup must leave the entire transaction available to retry.
            for (int i = 0; i < files.Count; i++)
            {
                var item = files[i];
                string target = (string)item["target"];
                string backup = i.ToString("D4") + ".bak";
                CheckTarget(programDir, target, startMenuOverride);
                if (!targets.Add(target) || (string)item["backup"] != backup || !(item["existed"] is bool)
                    || (!committed && (bool)item["existed"] && !File.Exists(Path.Combine(directory, backup))))
                    throw new IOException("Повреждена запись резервной копии для " + target);
                scratch.AddRange(ScratchFiles(target));
                string folder = Path.GetDirectoryName(target);
                if (Json.Bool(item, "created_parent") && Same(Path.GetExtension(target), ".lnk")
                    && (Same(Path.GetFileName(folder), "SpinalAtlas") || startMenuOverride != null))
                    createdFolders.Add(folder);
            }
            foreach (string temp in scratch) CheckPath(temp);
            var registry = (Dictionary<string, object>)value["registry"];
            var paused = value.ContainsKey("paused")
                ? ((System.Collections.IEnumerable)value["paused"]).Cast<string>().ToList() : new List<string>();
            if (registry != null && !Same((string)registry["path"], Uninstaller.ArpPathFor(arpKeyName)))
                throw new IOException("Ключ удаления в журнале не соответствует параметрам установки.");
            if (!committed)
            {
                Action restoreRegistry = registry == null ? null : PrepareRegistryRestore(registry, programDir);
                foreach (var item in files.AsEnumerable().Reverse())
                {
                    string target = (string)item["target"];
                    if ((bool)item["existed"])
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(target));
                        string backup = Path.Combine(directory, (string)item["backup"]);
                        string temp = target + ".restore-" + Guid.NewGuid().ToString("N");
                        try
                        {
                            File.Copy(backup, temp);
                            if (File.Exists(target)) File.Replace(temp, target, null); else File.Move(temp, target);
                        }
                        finally { if (File.Exists(temp)) File.Delete(temp); }
                    }
                    else if (File.Exists(target)) File.Delete(target);
                }
                foreach (string folder in createdFolders)
                    if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
                if (restoreRegistry != null) restoreRegistry();
            }
            foreach (string temp in scratch) File.Delete(temp);
            Autostart.Resume(InstallRecord.Load(programDir), paused);
            CleanupDirectory(directory);
        }

        static Action PrepareRegistryRestore(Dictionary<string, object> registry, string programDir)
        {
            RegistryKey root = (bool)registry["all_users"] ? Registry.LocalMachine : Registry.CurrentUser;
            string path = (string)registry["path"];
            bool existed = (bool)registry["existed"];
            var values = new List<Action<RegistryKey>>();
            foreach (Dictionary<string, object> entry in (System.Collections.IEnumerable)registry["values"])
            {
                string name = (string)entry["name"];
                var kind = (RegistryValueKind)Convert.ToInt32(entry["kind"]);
                object data = entry["value"];
                if (kind == RegistryValueKind.MultiString) data = ((System.Collections.IEnumerable)data).Cast<object>().Select(Convert.ToString).ToArray();
                else if (kind == RegistryValueKind.Binary) data = ((System.Collections.IEnumerable)data).Cast<object>().Select(Convert.ToByte).ToArray();
                else if (kind == RegistryValueKind.DWord) data = Convert.ToInt32(data);
                else if (kind == RegistryValueKind.QWord) data = Convert.ToInt64(data);
                else if ((kind != RegistryValueKind.String && kind != RegistryValueKind.ExpandString) || !(data is string))
                    throw new IOException("Неверное значение ключа удаления: " + name);
                values.Add(key => key.SetValue(name, data, kind));
            }
            return () =>
            {
                using (var key = root.OpenSubKey(path))
                {
                    string owner = key == null ? "" : Convert.ToString(key.GetValue("InstallLocation"));
                    if (!string.IsNullOrEmpty(owner) && !Same(Path.GetFullPath(owner).TrimEnd('\\', '/'), programDir)) return;
                }
                root.DeleteSubKey(path, false);
                if (existed)
                    using (var key = root.CreateSubKey(path))
                        foreach (var restore in values) restore(key);
            };
        }

        void Cleanup() { CleanupDirectory(directory); }
        static void CleanupDirectory(string directory)
        {
            CheckDirectory(directory);
            // Retire the journal before removing a single backup. Otherwise a crash
            // after rollback can leave a live journal referring to a missing backup.
            string journal = Path.Combine(directory, "journal.json");
            string retired = journal + ".done";
            if (File.Exists(journal)) File.Move(journal, retired);
            foreach (string file in Directory.GetFiles(directory))
            {
                if (file == retired) continue;
                if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("Ссылка в резервной копии: " + file);
                File.Delete(file);
            }
            if (File.Exists(retired)) File.Delete(retired);
            Directory.Delete(directory);
        }
    }
}
