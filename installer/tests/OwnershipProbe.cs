// Изолированная проверка контракта Python / C#. Не открывает планировщик задач или реестр.
using System;
using System.IO;
using System.Text;
using SpinalAtlas.Setup;

class OwnershipProbe
{
    static int Main(string[] args)
    {
        string dir = Path.GetFullPath(args[0]);
        string menu = args.Length > 2 ? args[2] : null;
        if (args[1] == "recover" || args[1] == "reject")
        {
            try
            {
                InstallSwitch.Recover(dir, menu);
                InstallSwitch.Recover(dir, menu);
                return args[1] == "recover" ? 0 : 9;
            }
            catch (IOException) { if (args[1] == "reject") return 0; throw; }
        }
        if (args[1] == "before" || args[1] == "after")
        {
            var change = new InstallSwitch(dir, menu);
            foreach (string name in new[] { "launcher.exe", "uninstall.exe", "install.json" })
            {
                string path = Path.Combine(dir, name);
                change.TrackFile(path);
                File.WriteAllText(path, "new");
            }
            if (menu != null)
            {
                string path = Path.Combine(menu, "SpinalAtlas", "SpinalAtlas.lnk");
                change.TrackFile(path);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.WriteAllText(path, "shortcut");
            }
            if (args[1] == "after") change.Commit();
            // End this disposable test process without rollback, resume or cleanup.
            Environment.Exit(23);
        }
        var service = Json.Parse(File.ReadAllText(Path.Combine(dir, "service.json"), Encoding.UTF8));
        string task = File.ReadAllText(Path.Combine(dir, "task.xml"), Encoding.UTF8);
        var record = new InstallRecord { ProgramDir = dir, InstallId = new string('a', 32), AllUsers = args[1] == "machine" };
        if (!Autostart.Matches(record, service, task)) return 1;
        if (Autostart.Matches(record, service, task.Replace("launcher.exe", "foreign.exe"))) return 2;
        if (Autostart.Matches(record, service, task.Replace("run ", "wrong "))) return 3;
        if (Autostart.Matches(record, service, task.Replace("S4U", "x").Replace("InteractiveToken", "x"))) return 4;
        record.ProgramDir = Path.Combine(dir, "parallel");
        if (Autostart.Matches(record, service, task)) return 5;
        record.ProgramDir = dir;
        if (service.ContainsKey("install_id"))
        {
            record.AllUsers = !record.AllUsers;
            if (Autostart.Matches(record, service, task)) return 6;
            record.AllUsers = !record.AllUsers;
            record.InstallId = new string('b', 32);
            if (Autostart.Matches(record, service, task)) return 7;
        }
        string file = Path.Combine(dir, "install.json");
        File.WriteAllText(file, "previous");
        var switcher = new InstallSwitch(dir);
        switcher.TrackFile(file);
        File.WriteAllText(file, "broken");
        InstallSwitch.Recover(dir); // повторный запуск после прерывания
        if (File.ReadAllText(file) != "previous") return 8;
        return 0;
    }
}
