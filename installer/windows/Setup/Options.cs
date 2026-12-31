using System;
using System.Collections.Generic;
using System.Text;

namespace SpinalAtlas.Setup
{
    /// <summary>
    /// Параметры командной строки установщика:
    ///   /quiet                     без окон (массовая установка)
    ///   /passive                   только окно хода установки (используется при повторном запуске с правами)
    ///   /mode=own|existing         свой Python (по умолчанию) или существующий
    ///   /python=путь\python.exe    какой существующий Python использовать
    ///   /dir=путь                  папка программы
    ///   /workspace=путь            рабочее пространство
    ///   /learn=путь                папка курса
    ///   /allusers                  для всех пользователей (нужны права администратора)
    ///   /profile=auto|client|cpu|cuda  что ставить: клиент и курс или вся система, для процессора или видеокарты
    ///   /desktop-main=0|1          ярлык SpinalAtlas на рабочем столе
    ///   /desktop-learn=0|1          ярлык обучения на рабочем столе
    ///   /source=папка              локальный Full-комплект для Lite
    ///   /mirror=адрес|папка        зеркало частей артефактов
    ///   /log=файл                  журнал
    ///   /startmenu=папка           (для проверки) куда класть ярлыки меню «Пуск»
    ///   /noarp                     (для проверки) не регистрировать в «Программах и компонентах»
    /// </summary>
    internal sealed class Options
    {
        public bool Quiet;
        public bool Passive;
        public string Action = "install";
        public bool ActionSpecified;
        public string Mode;              // null — выбрать в мастере (в тихом режиме — own)
        public string Python;
        public string Compute = "auto";
        public string Dir;
        public string UserDir;
        public string WorkspaceDir;
        public string LearnDir;
        public bool AllUsers;
        public bool AllUsersSpecified;
        public bool Desktop;
        public bool DesktopMain;
        public bool DesktopLearn;
        public bool DesktopMainSpecified;
        public bool DesktopLearnSpecified;
        public string Mirror;
        public string Source;
        public bool FallbackFull;
        public string LogFile;
        public string StartMenu;
        public string ArpKeyName = InstallRecord.DefaultArpKeyName;
        public bool NoArp;
        public bool LegacyCache;
        public readonly List<string> Errors = new List<string>();

        public static Options Parse(string[] args)
        {
            var o = new Options();
            foreach (string raw in args)
            {
                string a = raw.Trim();
                if (a.Length == 0) continue;
                if (a[0] == '-') a = "/" + a.TrimStart('-');
                string key = a, value = null;
                int eq = a.IndexOf('=');
                if (eq > 0) { key = a.Substring(0, eq); value = a.Substring(eq + 1).Trim('"'); }
                switch (key.ToLowerInvariant())
                {
                    case "/quiet": case "/q": case "/s": o.Quiet = true; break;
                    case "/passive": o.Passive = true; break;
                    case "/legacycache": o.LegacyCache = true; break;
                    case "/action":
                        if (value == "install" || value == "repair" || value == "modify" || value == "uninstall" || value == "cleanup")
                        { o.Action = value; o.ActionSpecified = true; }
                        else o.Errors.Add("/action: нужно install, repair, modify, uninstall или cleanup");
                        break;
                    case "/mode":
                        if (value == "own" || value == "existing") o.Mode = value;
                        else o.Errors.Add("/mode: нужно own или existing");
                        break;
                    case "/python": o.Python = value; break;
                    case "/profile":
                        if (value == "auto" || value == "client" || value == "cpu" || value == "cuda") o.Compute = value;
                        else o.Errors.Add("/profile: нужно auto, client, cpu или cuda");
                        break;
                    case "/dir": o.Dir = value; break;
                    case "/user": o.UserDir = value; break;
                    case "/workspace": o.WorkspaceDir = value; break;
                    case "/learn": o.LearnDir = value; break;
                    case "/allusers": o.AllUsers = true; o.AllUsersSpecified = true; break;
                    case "/desktop": o.Desktop = value != "0"; o.DesktopMain = o.Desktop; o.DesktopLearn = o.Desktop;
                        o.DesktopMainSpecified = o.DesktopLearnSpecified = true; break;
                    case "/desktop-main": o.DesktopMain = value != "0"; o.DesktopMainSpecified = true; break;
                    case "/desktop-learn": o.DesktopLearn = value != "0"; o.DesktopLearnSpecified = true; break;
                    case "/mirror": o.Mirror = value; break;
                    case "/source": o.Source = value; break;
                    case "/fallback": o.FallbackFull = value == "full"; break;
                    case "/log": o.LogFile = value; break;
                    case "/startmenu": o.StartMenu = value; break;
                    case "/arpkey":
                        if (Uninstaller.IsValidArpKeyName(value)) o.ArpKeyName = value;
                        else o.Errors.Add("/arpkey: недопустимое имя ключа реестра");
                        break;
                    case "/noarp": o.NoArp = true; break;
                    case "/?": case "/help": o.Errors.Add("help"); break;
                    default: o.Errors.Add("Неизвестный параметр: " + raw); break;
                }
            }
            if (o.LegacyCache && o.Action != "cleanup") o.Errors.Add("/legacycache допустим только с /action=cleanup.");
            if (o.Quiet && o.Action == "cleanup" && string.IsNullOrWhiteSpace(o.Dir))
                o.Errors.Add("Укажите папку неудавшейся установки через /dir.");
            return o;
        }

        /// <summary>Те же выбранные параметры — для повторного запуска (с правами, полным установщиком).</summary>
        public string ToArgs(bool quiet, bool passive)
        {
            var sb = new List<string>();
            sb.Add("/action=" + Action);
            if (quiet) sb.Add("/quiet");
            else if (passive) sb.Add("/passive");
            if (Mode != null) sb.Add("/mode=" + Mode);
            if (!string.IsNullOrEmpty(Python)) sb.Add("/python=" + Python);
            sb.Add("/profile=" + Compute);
            if (!string.IsNullOrEmpty(Dir)) sb.Add("/dir=" + Dir);
            if (!string.IsNullOrEmpty(UserDir)) sb.Add("/user=" + UserDir);
            if (!string.IsNullOrEmpty(WorkspaceDir)) sb.Add("/workspace=" + WorkspaceDir);
            if (!string.IsNullOrEmpty(LearnDir)) sb.Add("/learn=" + LearnDir);
            if (AllUsers) sb.Add("/allusers");
            sb.Add("/desktop-main=" + (DesktopMain ? "1" : "0"));
            sb.Add("/desktop-learn=" + (DesktopLearn ? "1" : "0"));
            if (!string.IsNullOrEmpty(Source)) sb.Add("/source=" + Source);
            if (!string.IsNullOrEmpty(Mirror)) sb.Add("/mirror=" + Mirror);
            if (!string.IsNullOrEmpty(LogFile)) sb.Add("/log=" + LogFile);
            if (!string.IsNullOrEmpty(StartMenu)) sb.Add("/startmenu=" + StartMenu);
            if (!string.Equals(ArpKeyName, InstallRecord.DefaultArpKeyName, StringComparison.Ordinal)) sb.Add("/arpkey=" + ArpKeyName);
            if (NoArp) sb.Add("/noarp");
            if (LegacyCache) sb.Add("/legacycache");
            return Proc.Join(sb);
        }

        public const string Help =
            "SpinalAtlasSetup-<версия>-x64-lite.exe | -x64-client.exe | -x64-full.exe | -x64-full-cpu.exe\n" +
            "SpinalAtlasUpdate-<версия>-from-<база>-x64-cpu.exe | -x64-cuda.exe\n" +
            "  [/quiet | /passive] [/action=install|repair|modify|uninstall|cleanup]\n" +
            "  /action=cleanup /dir=<path> [/legacycache]  Очистить неудавшуюся установку\n" +
            "  [/mode=own|existing] [/python=<python.exe>] [/profile=auto|client|cpu|cuda]\n" +
            "  [/dir=<path>] [/workspace=<path>] [/learn=<path>] [/allusers]\n" +
            "  [/desktop-main=0|1] [/desktop-learn=0|1] [/source=<Full-folder>] [/mirror=<path-or-URL>] [/log=<path>]\n\n" +
            "Коды возврата: 0 готово, 1 ошибка, 2 параметры, 3 артефакты, 4 Python, 5 отмена,\n" +
            "6 нужны права администратора, 7 проверка CUDA, 8 мало места, 9 заняты процессы, 3010 нужна перезагрузка.";
    }

    internal static class ExitCodes
    {
        public const int Ok = 0, Error = 1, BadArgs = 2, DownloadFailed = 3, NoPython = 4,
            Cancelled = 5, NeedAdmin = 6, CudaFailed = 7, DiskFull = 8, Busy = 9, RebootRequired = 3010;
    }

    /// <summary>Журнал установки: файл + обработчик для окна.</summary>
    internal sealed class Log
    {
        readonly object sync = new object();
        readonly StringBuilder buffer = new StringBuilder();
        public string Path { get; private set; }
        public event Action<string> Line;

        public Log(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            Path = System.IO.Path.GetFullPath(path);
            try
            {
                System.IO.Directory.CreateDirectory(System.IO.Path.GetDirectoryName(Path));
                System.IO.File.WriteAllText(Path, "", new UTF8Encoding(false));
            }
            catch (Exception) { Path = null; }
        }

        public void Write(string text)
        {
            string line = DateTime.Now.ToString("HH:mm:ss") + "  " + text;
            lock (sync)
            {
                if (buffer.Length > 2 * 1024 * 1024) buffer.Remove(0, 1024 * 1024);
                buffer.AppendLine(line);
                if (Path != null)
                {
                    try { System.IO.File.AppendAllText(Path, line + "\r\n", Encoding.UTF8); }
                    catch (Exception) { }
                }
            }
            var h = Line;
            if (h != null) h(text);
        }

        public bool CopyTo(string path)
        {
            lock (sync)
            {
                try
                {
                    if (Path == null) System.IO.File.WriteAllText(path, buffer.ToString(), new UTF8Encoding(false));
                    else if (!string.Equals(Path, System.IO.Path.GetFullPath(path), StringComparison.OrdinalIgnoreCase))
                        System.IO.File.Copy(Path, path, true);
                    return true;
                }
                catch (Exception) { return false; }
            }
        }
    }
}
