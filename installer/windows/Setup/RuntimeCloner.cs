using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;

namespace SpinalAtlas.Setup
{
    /// <summary>Клонирование Python/venv из действующего runtime в новый каталог r/&lt;new&gt; с помощью NTFS hardlink без мутации r/&lt;old&gt;.</summary>
    internal static class RuntimeCloner
    {
        [DllImport("Kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateHardLink(string lpFileName, string lpExistingFileName, IntPtr lpSecurityAttributes);

        internal static bool TryHardLinkOrCopy(string sourceFile, string destFile, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            Directory.CreateDirectory(Path.GetDirectoryName(destFile));
            if (File.Exists(destFile))
            {
                if ((File.GetAttributes(destFile) & FileAttributes.ReparsePoint) == 0)
                    File.SetAttributes(destFile, FileAttributes.Normal);
                File.Delete(destFile);
            }
            if (CreateHardLink(destFile, sourceFile, IntPtr.Zero))
                return true;
            using (var input = File.OpenRead(sourceFile))
            using (var output = File.Create(destFile))
                Downloader.Copy(input, output, cancel);
            return false;
        }

        internal static string CanonicalPackageName(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return "";
            var chars = new List<char>(name.Length);
            bool dash = false;
            foreach (char ch in name.Trim().ToLowerInvariant())
            {
                if (ch == '-' || ch == '_' || ch == '.')
                {
                    if (!dash) { chars.Add('-'); dash = true; }
                }
                else
                {
                    chars.Add(ch);
                    dash = false;
                }
            }
            return new string(chars.ToArray()).Trim('-');
        }

        /// <summary>Находит относительные пути файлов, принадлежащих пропускаемым пакетам (по .dist-info/RECORD).</summary>
        static HashSet<string> CollectSkippedRelativePaths(string oldPythonRoot, HashSet<string> skipPackages)
        {
            var skipped = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string sitePackages = Path.Combine(oldPythonRoot, "Lib", "site-packages");
            if (!Directory.Exists(sitePackages)) return skipped;

            string rootFull = Path.GetFullPath(oldPythonRoot).TrimEnd('\\', '/') + "\\";
            foreach (string distInfo in Directory.GetDirectories(sitePackages, "*.dist-info"))
            {
                string folder = Path.GetFileName(distInfo);
                int sep = folder.IndexOf('-');
                string pkgName = sep > 0 ? folder.Substring(0, sep) : folder;
                string canonical = CanonicalPackageName(pkgName);
                if (!skipPackages.Contains(canonical)) continue;

                // Пропускаем весь каталог .dist-info
                string relDist = MakeRelative(rootFull, distInfo);
                if (relDist != null) skipped.Add(relDist);

                string recordFile = Path.Combine(distInfo, "RECORD");
                if (!File.Exists(recordFile)) continue;
                foreach (string rawLine in File.ReadAllLines(recordFile))
                {
                    if (string.IsNullOrWhiteSpace(rawLine)) continue;
                    string entry = ParseRecordPath(rawLine);
                    if (string.IsNullOrWhiteSpace(entry) || entry.EndsWith("/", StringComparison.Ordinal)) continue;
                    try
                    {
                        string abs = Path.GetFullPath(Path.Combine(sitePackages, entry.Replace('/', '\\')));
                        if (abs.StartsWith(rootFull, StringComparison.OrdinalIgnoreCase))
                        {
                            string rel = abs.Substring(rootFull.Length);
                            skipped.Add(rel);
                            if (rel.EndsWith(".py", StringComparison.OrdinalIgnoreCase))
                            {
                                string dirPart = Path.GetDirectoryName(rel) ?? "";
                                string stem = Path.GetFileNameWithoutExtension(rel);
                                skipped.Add(Path.Combine(dirPart, "__pycache__", stem + ".cpython-313.pyc"));
                                skipped.Add(Path.Combine(dirPart, "__pycache__", stem + ".cpython-313.opt-1.pyc"));
                                skipped.Add(Path.Combine(dirPart, "__pycache__", stem + ".cpython-313.opt-2.pyc"));
                            }
                        }
                    }
                    catch (Exception) { }
                }
            }
            // Дополнительно гарантируем пропуск пакета spinalatlas и его CLI-обёрток
            skipped.Add(@"Lib\site-packages\spinalatlas");
            skipped.Add(@"Scripts\spinalatlas.exe");
            skipped.Add(@"Scripts\spinalatlas-script.py");
            return skipped;
        }

        static string ParseRecordPath(string line)
        {
            if (line.StartsWith("\"", StringComparison.Ordinal))
            {
                int end = line.IndexOf('"', 1);
                return end > 1 ? line.Substring(1, end - 1) : "";
            }
            int comma = line.IndexOf(',');
            return comma > 0 ? line.Substring(0, comma) : line;
        }

        static string MakeRelative(string rootWithSlash, string path)
        {
            string full = Path.GetFullPath(path);
            return full.StartsWith(rootWithSlash, StringComparison.OrdinalIgnoreCase)
                ? full.Substring(rootWithSlash.Length).TrimEnd('\\', '/')
                : null;
        }

        static bool MustCopyInsteadOfHardLink(string relPath)
        {
            if (relPath.StartsWith(@"Scripts\", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.Equals("pyvenv.cfg", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.EndsWith(".pth", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.EndsWith(@"\RECORD", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.EndsWith(@"\INSTALLER", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.EndsWith(@"\direct_url.json", StringComparison.OrdinalIgnoreCase)) return true;
            if (relPath.EndsWith(".pyc", StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        public static void ClonePython(string oldPythonRoot, string newPythonRoot, IEnumerable<string> skipPackageNames,
                                       Action<string> log, CancellationToken cancel)
        {
            oldPythonRoot = Path.GetFullPath(oldPythonRoot);
            newPythonRoot = Path.GetFullPath(newPythonRoot);
            if (!Directory.Exists(oldPythonRoot))
                throw new DirectoryNotFoundException("Исходный каталог Python не найден: " + oldPythonRoot);
            if ((File.GetAttributes(oldPythonRoot) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Отказ клонировать Python через ссылку/junction: " + oldPythonRoot);

            var skipPkgs = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "spinalatlas" };
            if (skipPackageNames != null)
                foreach (string p in skipPackageNames)
                    if (!string.IsNullOrWhiteSpace(p)) skipPkgs.Add(CanonicalPackageName(p));

            var skipped = CollectSkippedRelativePaths(oldPythonRoot, skipPkgs);
            string rootWithSlash = oldPythonRoot.TrimEnd('\\', '/') + "\\";
            int linked = 0, copied = 0, omitted = 0;

            void Walk(string srcDir, string dstDir)
            {
                cancel.ThrowIfCancellationRequested();
                if ((File.GetAttributes(srcDir) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("Отказ переходить по ссылке/junction при клонировании: " + srcDir);
                Directory.CreateDirectory(dstDir);
                foreach (string file in Directory.GetFiles(srcDir))
                {
                    cancel.ThrowIfCancellationRequested();
                    if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0) continue;
                    string rel = file.Substring(rootWithSlash.Length);
                    if (skipped.Contains(rel)) { omitted++; continue; }
                    string target = Path.Combine(dstDir, Path.GetFileName(file));
                    if (MustCopyInsteadOfHardLink(rel))
                    {
                        using (var input = File.OpenRead(file))
                        using (var output = File.Create(target))
                            Downloader.Copy(input, output, cancel);
                        copied++;
                    }
                    else
                    {
                        if (TryHardLinkOrCopy(file, target, cancel)) linked++; else copied++;
                    }
                }
                foreach (string child in Directory.GetDirectories(srcDir))
                {
                    cancel.ThrowIfCancellationRequested();
                    if ((File.GetAttributes(child) & FileAttributes.ReparsePoint) != 0) continue;
                    string rel = child.Substring(rootWithSlash.Length).TrimEnd('\\', '/');
                    if (skipped.Contains(rel)) { omitted++; continue; }
                    Walk(child, Path.Combine(dstDir, Path.GetFileName(child)));
                }
            }

            Walk(oldPythonRoot, newPythonRoot);
            if (log != null)
                log("Клонирование среды завершено: жёстких ссылок " + linked + ", скопировано " + copied + ", пропущено обновляемых " + omitted + ".");
        }
    }
}
