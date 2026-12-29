using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Xml;

namespace SpinalAtlas.Setup
{
    /// <summary>Только задания этой установки, описанные в настройках текущего пользователя.</summary>
    internal static class Autostart
    {
        static string Records
        {
            get
            {
                string root = Environment.GetEnvironmentVariable("SPINALATLAS_CONFIG");
                if (string.IsNullOrEmpty(root))
                    root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SpinalAtlas");
                return Path.Combine(root, "services");
            }
        }

        static bool SamePath(string a, string b)
        {
            return Path.IsPathRooted(a) && Path.IsPathRooted(b) &&
                string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase);
        }

        // У старых записей нет идентификатора. Для них обязательна полная сверка с живым заданием,
        // в том числе с путём launcher.exe. Одного имени, папки данных или up.lock недостаточно.
        internal static bool Matches(InstallRecord record, IDictionary<string, object> service, string xml)
        {
            string scope = record.AllUsers ? "machine" : "user";
            bool legacy = !service.ContainsKey("install_id") && !service.ContainsKey("launcher") && !service.ContainsKey("install_scope");
            if (!legacy && (Json.Str(service, "install_id") != record.InstallId ||
                Json.Str(service, "install_scope") != scope || !SamePath(Json.Str(service, "launcher"), record.LauncherExe))) return false;
            string role = Json.Str(service, "role");
            string trigger = Json.Str(service, "scope");
            if ((role != "worker" && role != "system") || (trigger != "system" && trigger != "user")) return false;
            var doc = new XmlDocument { XmlResolver = null };
            doc.LoadXml(xml);
            var ns = new XmlNamespaceManager(doc.NameTable);
            ns.AddNamespace("t", "http://schemas.microsoft.com/windows/2004/02/mit/task");
            Func<string, string> read = path => {
                XmlNode node = doc.SelectSingleNode("/t:Task/t:" + path, ns);
                return node == null ? "" : node.InnerText;
            };
            return read("RegistrationInfo/t:Description") == (legacy ? "SpinalAtlas" : "SpinalAtlas:" + scope + ":" + record.InstallId)
                && doc.SelectNodes("/t:Task/t:Actions/*", ns).Count == 1
                && SamePath(read("Actions/t:Exec/t:Command"), record.LauncherExe)
                && SamePath(read("Actions/t:Exec/t:WorkingDirectory"), Json.Str(service, "folder"))
                && read("Actions/t:Exec/t:Arguments") == Proc.Join(new[] { "run" }.Concat(Json.Strings(service, "args")))
                && read("Principals/t:Principal/t:LogonType") == (trigger == "system" ? "S4U" : "InteractiveToken")
                && doc.SelectSingleNode("/t:Task/t:Triggers/t:" + (trigger == "system" ? "BootTrigger" : "LogonTrigger"), ns) != null;
        }

        // Поддерживаем и старый runtime: при откате его Python ещё не знает про идентификатор установки.
        static void Visit(InstallRecord record, Action<string, IDictionary<string, object>, dynamic, dynamic> visit)
        {
            if (!Directory.Exists(Records)) return;
            dynamic folder = null;
            foreach (string file in Directory.GetFiles(Records, "*.json"))
            {
                string name = Path.GetFileNameWithoutExtension(file);
                if (!Regex.IsMatch(name, "^[a-z0-9][a-z0-9_-]{0,40}$")) continue;
                var service = Json.Parse(File.ReadAllText(file, Encoding.UTF8));
                if (Json.Str(service, "name") != name) continue;
                if (service.ContainsKey("install_id") && Json.Str(service, "install_id") != record.InstallId) continue;
                dynamic task;
                try
                {
                    if (folder == null)
                    {
                        dynamic scheduler = Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service", true));
                        scheduler.Connect();
                        folder = scheduler.GetFolder(@"\SpinalAtlas");
                    }
                    task = folder.GetTask(name);
                }
                catch (FileNotFoundException) { continue; }
                catch (DirectoryNotFoundException) { continue; }
                if (Matches(record, service, (string)task.Xml)) visit(name, service, folder, task);
            }
        }

        public static void Pause(InstallRecord record, Action<string> remember, Action<string> log, bool changingScope,
            IDictionary<string, string> temp = null, CancellationToken cancel = default(CancellationToken))
        {
            Visit(record, (name, service, folder, task) => {
                cancel.ThrowIfCancellationRequested();
                if (changingScope)
                    throw new InvalidOperationException("Перед сменой области установки снимите автозапуск " + name + ".");
                if ((int)task.State != 4) return; // TASK_STATE_RUNNING
                remember(name);
                if (Json.Str(service, "role") == "system")
                {
                    if (UserData.Python(record, log, temp, cancel, "-w", Json.Str(service, "folder"), "down") != 0)
                        throw new IOException("Не удалось остановить службу " + name + ".");
                }
                else task.Stop(0);
                var until = DateTime.UtcNow.AddSeconds(15);
                while ((int)task.State == 4 && DateTime.UtcNow < until)
                {
                    cancel.ThrowIfCancellationRequested();
                    Thread.Sleep(100);
                }
                if ((int)task.State == 4) throw new IOException("Задание ещё работает: " + name);
            });
        }

        public static void Resume(InstallRecord record, ICollection<string> names)
        {
            if (record == null || names.Count == 0) return;
            Visit(record, (name, service, folder, task) => {
                if (names.Contains(name) && (int)task.State != 4) task.Run(null);
            });
        }

        public static void Remove(InstallRecord record)
        {
            Visit(record, (name, service, folder, task) => {
                folder.DeleteTask(name, 0);
                File.Delete(Path.Combine(Records, name + ".json"));
                if (Json.Str(service, "role") == "worker") File.Delete(Path.Combine(Records, name + ".env"));
            });
        }
    }
}
