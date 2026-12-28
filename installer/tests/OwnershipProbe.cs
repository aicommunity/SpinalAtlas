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
        if (args[1] == "recover")
        {
            InstallSwitch.Recover(dir);
            InstallSwitch.Recover(dir);
            return 0;
        }
        if (args[1] == "before" || args[1] == "after")
        {
            var change = new InstallSwitch(dir);
            foreach (string name in new[] { "launcher.exe", "new.txt", "install.json" })
            {
                string path = Path.Combine(dir, name);
                change.TrackFile(path);
                File.WriteAllText(path, "new");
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
