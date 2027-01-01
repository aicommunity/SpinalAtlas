using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SpinalAtlas.Setup
{
    /// <summary>
    /// Мастер установки: о программе → проверка компьютера → выбор Python → папки и ярлыки → установка → готово.
    /// В режиме /passive (повторный запуск с правами администратора) сразу идёт установка.
    ///
    /// WinForms scales existing controls once; dynamically created pages use the current DeviceDpi.
    /// </summary>
    internal sealed class WizardForm : Form
    {
        const int PageWelcomeIndex = 0;
        const int PageAnalysisIndex = 1;
        const int PageActionIndex = 2;
        const int PageModeIndex = 3;
        const int PageFoldersIndex = 4;
        const int PageInstallIndex = 5;
        const int PageDoneIndex = 6;
        const int PageCleanupIndex = 7;

        readonly Session s;
        bool initialized;
        float scale { get { return initialized ? DeviceDpi / 96f : 1f; } }
        readonly Label header, subHeader;
        readonly Panel body;
        readonly Button back, next, cancel;
        int page;
        public int ExitCode = ExitCodes.Cancelled;
        CancellationTokenSource cts;
        bool busy;
        bool committed;
        string updateCompatError;
        CheckBox chkLegacy;
        TextBox cleanupDir;

        RadioButton rbOwn, rbExisting;
        RadioButton rbActionInstall, rbActionRepair, rbActionModify, rbActionUninstall;
        ComboBox cbPython;
        TextBox tbDir, tbUser;
        CheckBox chkAllUsers, chkDesktopMain, chkDesktopLearn, chkLaunch;
        RadioButton rbClient, rbCpu, rbCuda;
        ProgressBar bar;
        Label stage;
        TextBox logBox;
        InstallPlan plan;

        static readonly Font BaseFont = new Font("Segoe UI", 9f);

        int D(int px) { return (int)Math.Round(px * scale); }

        int BodyWidth { get { return body.ClientSize.Width - body.Padding.Horizontal; } }
        int BodyHeight { get { return body.ClientSize.Height - body.Padding.Vertical; } }

        public WizardForm(Session session)
        {
            s = session;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96f, 96f);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = Program.Title + " " + BuildVersion.Title + "";
            Font = BaseFont;
            ClientSize = new Size(D(680), D(500));
            FormBorderStyle = FormBorderStyle.Sizable;
            MaximizeBox = true;
            MinimumSize = new Size(480, 360);
            StartPosition = FormStartPosition.CenterScreen;
            using (var ico = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico"))
                if (ico != null) Icon = new Icon(ico);

            var headerFont = new Font("Segoe UI", 13f, FontStyle.Bold);
            header = new Label { Dock = DockStyle.Fill, AutoSize = true, Font = headerFont, Margin = new Padding(0, 0, 0, 4) };
            subHeader = new Label { Dock = DockStyle.Fill, AutoSize = true, ForeColor = Color.DimGray, Margin = Padding.Empty };
            var top = new TableLayoutPanel { Dock = DockStyle.Top, AutoSize = true, ColumnCount = 1,
                Padding = new Padding(16, 10, 16, 10), BackColor = Color.White };
            top.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            top.Controls.Add(header, 0, 0);
            top.Controls.Add(subHeader, 0, 1);
            var line = new Label { Dock = DockStyle.Top, Height = 1, BackColor = Color.Silver };

            var bottom = new FlowLayoutPanel { Dock = DockStyle.Bottom, AutoSize = true,
                AutoSizeMode = AutoSizeMode.GrowAndShrink, FlowDirection = FlowDirection.RightToLeft,
                WrapContents = true, Padding = new Padding(8) };
            back = new Button { Text = "< Назад", TabIndex = 0, AutoSize = true, MinimumSize = new Size(100, 30) };
            next = new Button { Text = "Далее >", TabIndex = 1, AutoSize = true, MinimumSize = new Size(116, 30) };
            cancel = new Button { Text = "Отмена", TabIndex = 2, AutoSize = true, MinimumSize = new Size(100, 30) };
            bottom.Controls.AddRange(new Control[] { cancel, next, back });
            back.Click += (o, e) => Show(page == PageCleanupIndex ? PageWelcomeIndex : page - 1);
            next.Click += (o, e) => Next();
            cancel.Click += (o, e) => Close();
            AcceptButton = next;

            body = new Panel { Dock = DockStyle.Fill, AutoScroll = true, Padding = new Padding(D(20), D(14), D(20), D(8)) };
            Controls.Add(body);
            Controls.Add(bottom);
            Controls.Add(line);
            Controls.Add(top);
            FormClosing += OnClosing;
            Shown += (o, e) => { initialized = true; FitWorkingArea(); Show(s.Options.Action == "cleanup" ? PageCleanupIndex : s.Options.Passive ? PageInstallIndex : PageWelcomeIndex); };
            DpiChanged += (o, e) => BeginInvoke((Action)FitWorkingArea);
            ResumeLayout(true);
        }

        void FitWorkingArea()
        {
            var area = Screen.FromHandle(Handle).WorkingArea;
            int margin = D(12);
            int maxWidth = Math.Max(240, area.Width - margin * 2);
            int maxHeight = Math.Max(200, area.Height - margin * 2);
            MinimumSize = new Size(Math.Min(D(480), maxWidth), Math.Min(D(320), maxHeight));
            Size = new Size(Math.Min(Width, maxWidth), Math.Min(Height, maxHeight));
            Left = Math.Max(area.Left + margin, Math.Min(Left, area.Right - Width - margin));
            Top = Math.Max(area.Top + margin, Math.Min(Top, area.Bottom - Height - margin));
        }

        void OnClosing(object sender, FormClosingEventArgs e)
        {
            if (!busy) return;
            e.Cancel = true;
            var pending = cts;
            if (committed || pending == null || pending.IsCancellationRequested) return;
            string message = page == PageAnalysisIndex ? "Прервать проверку компьютера?"
                : page == PageCleanupIndex ? "Прервать очистку? Её можно повторить."
                : "Остановить установку и удалить временные файлы?";
            if (MessageBox.Show(this, message, Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes
                || !busy || committed || cts != pending) return;
            cancel.Enabled = false;
            SetHeader("Остановка…", page == PageInstallIndex ? "Останавливаю процессы и удаляю временные файлы." : "Дождитесь завершения операции.");
            pending.Cancel();
        }

        void SetHeader(string h, string sub)
        {
            header.Text = h;
            subHeader.Text = sub;
        }

        /// <summary>Абзац текста с переносом строк; top и left — в точках при 96 dpi.</summary>
        Label Para(string text, int top, int left = 0, Color? color = null)
        {
            var l = new Label { Left = body.Padding.Left + D(left), Top = body.Padding.Top + D(top), Width = BodyWidth - D(left) };
            if (color.HasValue) l.ForeColor = color.Value;
            body.Controls.Add(l);
            SetText(l, text);
            return l;
        }

        /// <summary>Текст абзаца и высота по нему (с переносом по ширине).</summary>
        static void SetText(Label l, string text)
        {
            l.Text = text;
            l.Height = TextRenderer.MeasureText(text.Length == 0 ? " " : text, l.Font, new Size(l.Width, int.MaxValue),
                TextFormatFlags.WordBreak).Height + 2;
        }

        /// <summary>Поставить элемент под предыдущим с отступом gap (в точках при 96 dpi).</summary>
        static T Below<T>(T c, Control prev, int gap, float scale) where T : Control
        {
            c.Top = BottomRelativeTo(prev, c.Parent) + (int)Math.Round(gap * scale);
            return c;
        }

        T Below<T>(T c, Control prev, int gap) where T : Control { return Below(c, prev, gap, scale); }

        static int BottomRelativeTo(Control control, Control parent)
        {
            int bottom = control.Bottom;
            Control current = control.Parent;
            while (current != parent && current != null)
            {
                bottom += current.Top;
                current = current.Parent;
            }
            if (current == null)
                throw new InvalidOperationException("Controls must share a parent or be in its child tree.");
            return bottom;
        }

        T PlaceIn<T>(Control parent, T c, int left, int top) where T : Control
        {
            c.Left = D(left);
            c.Top = D(top);
            parent.Controls.Add(c);
            return c;
        }

        T Place<T>(T c, int left, int top, int width = -1, int height = -1) where T : Control
        {
            c.Left = body.Padding.Left + D(left);
            c.Top = body.Padding.Top + D(top);
            if (width >= 0) c.Width = D(width);
            if (height >= 0) c.Height = D(height);
            body.Controls.Add(c);
            return c;
        }

        void Show(int p)
        {
            page = p;
            body.AutoScrollPosition = Point.Empty;
            body.Controls.Clear();
            back.Enabled = p > 0 && p < PageInstallIndex;
            next.Enabled = true;
            next.Text = "Далее >";
            cancel.Enabled = true;
            switch (p)
            {
                case PageWelcomeIndex: PageWelcome(); break;
                case PageAnalysisIndex: PageAnalysis(); break;
                case PageActionIndex: PageAction(); break;
                case PageModeIndex: PageMode(); break;
                case PageFoldersIndex: PageFolders(); break;
                case PageInstallIndex: PageInstall(); break;
                case PageDoneIndex: PageDone(); break;
                case PageCleanupIndex: PageCleanup(); break;
            }
        }

        void Next()
        {
            switch (page)
            {
                case PageCleanupIndex: StartCleanup(); break;
                case PageWelcomeIndex:
                    if (s.Options.Action == "cleanup") { s.Options.Action = "install"; s.Options.LegacyCache = false; }
                    Show(PageAnalysisIndex);
                    break;
                case PageAnalysisIndex: Show(PageActionIndex); break;
                case PageActionIndex:
                    if (s.Report.Existing == null && s.Options.ActionSpecified && s.Options.Action != "install")
                    {
                        ExitCode = ExitCodes.Error;
                        ShowError("Действие «" + s.Options.Action + "» требует существующей установки SpinalAtlas.");
                        return;
                    }
                    s.Options.Action = rbActionRepair.Checked ? "repair" : rbActionModify.Checked ? "modify"
                        : rbActionUninstall.Checked ? "uninstall" : "install";
                    s.Options.ActionSpecified = true;
                    if (s.Options.Action == "uninstall")
                    {
                        ExitCode = s.RunUninstallInteractive();
                        Close();
                        return;
                    }
                    Show(PageModeIndex);
                    break;
                case PageModeIndex:
                    if (rbExisting.Checked && cbPython.SelectedItem == null) return;
                    if (s.Options.Action == "repair" && s.Report.Existing != null && !s.Payload.HasProfile(s.Report.Existing.ComputeProfile))
                    {
                        MessageBox.Show(this, "Этот комплект не содержит установленный профиль. Выберите другой установщик или «Изменить параметры установки».", Text);
                        return;
                    }
                    if (s.Options.Action == "repair" && s.Report.Existing != null &&
                        string.Equals(s.Report.Existing.ComputeProfile, "cuda", StringComparison.OrdinalIgnoreCase) &&
                        !s.Report.CudaSupported)
                    {
                        MessageBox.Show(this, "Установленная версия работает на видеокарте NVIDIA, а сейчас подходящей видеокарты или драйвера нет. Вернитесь назад и выберите «Изменить параметры установки», чтобы перейти на процессор.",
                            Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        return;
                    }
                    if (rbCuda.Checked && !s.Report.CudaSupported)
                    {
                        MessageBox.Show(this, s.Report.CudaReason, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        return;
                    }
                    Show(PageFoldersIndex);
                    break;
                case PageFoldersIndex:
                    if (!BuildPlan()) return;
                    if (s.NeedsElevation(plan)) { Elevate(); return; }
                    Show(PageInstallIndex);
                    break;
                case PageDoneIndex:
                    if (chkLaunch != null && chkLaunch.Checked && s.Installed != null)
                        TryStart(s.Installed.LauncherExe, "open");
                    Close();
                    break;
            }
        }

        // --- страницы ------------------------------------------------------------

        void PageWelcome()
        {
            string actionTitle = s.Payload.IsUpdate ? "Обновление SpinalAtlas"
                : s.Options.Action == "repair" ? "Восстановление установки SpinalAtlas"
                : s.Options.Action == "modify" ? "Изменение установки SpinalAtlas"
                : "Установка SpinalAtlas";
            SetHeader(actionTitle + " " + BuildVersion.Title, "Атлас спинного мозга кошки и разметка гистологических срезов");
            var about = Para("SpinalAtlas оценивает уровень среза, переносит на него пластины и ядра из опубликованного атласа, "
               + "находит нейроны и считает их по областям. Работа идёт в браузере. Внутри есть курс для начинающих, он работает без интернета.\n\n"
               + "Это исследовательская программа: границы атласа оцифрованы автоматически и пока не просмотрены гистологом. "
               + "Поиск нейронов предназначен для некоммерческой научной работы.\n\n"
               + "Ваши данные хранятся отдельно от программы и остаются при обновлении и удалении.", 0);
            string baseLabel = s.Payload.UpdateBase != null ? s.Payload.UpdateBase.FromLabel : "предыдущей версии";
            var net = Para(s.Payload.IsUpdateCpu ? "Автономное обновление для процессора (" + baseLabel + " → " + s.Payload.Version + "). Обновляет только изменившиеся файлы существующей установки. Интернет не нужен."
                : s.Payload.IsUpdateCuda ? "Автономное обновление для видеокарты NVIDIA (" + baseLabel + " → " + s.Payload.Version + "). Обновляет только изменившиеся файлы существующей установки. Интернет не нужен."
                : s.IsClient ? "Этот установщик ставит интерфейс и курс. Расчёты выполняет сервер, к которому вы подключитесь. Интернет для установки не нужен."
                : s.IsLite ? "Нужные файлы скачаются во время установки. Сколько именно, показано на странице выбора."
                : s.Payload.IsFullCpu ? "Full CPU устанавливает всю систему для процессора. Файлы .bin должны лежать рядом с установщиком. Интернет не нужен."
                : "Всё необходимое лежит рядом с установщиком, интернет не нужен.", 0, 0, Color.DimGray);
            net.Top = about.Bottom + D(18);
            var hint = Below(Para("Нажмите «Далее», чтобы продолжить.", 0, 0, Color.DimGray), net, 6);
            CleanupLink(hint);
        }

        void CleanupLink(Control above)
        {
            var link = Below(Place(new LinkLabel { AutoSize = true, Text = "Очистить файлы неудавшейся установки…" }, 0, 0), above, 14);
            link.LinkClicked += (o, e) => Show(PageCleanupIndex);
        }

        void PageCleanup()
        {
            SetHeader("Очистка после сбоя", "Выберите папку программы, которую указывали при установке.");
            var hint = Para("Будут удалены временные файлы и незавершённые версии SpinalAtlas. Действующая версия, срезы, результаты и курс сохранятся.", 0);
            string dir = s.Options.Dir ?? s.Report?.ExistingDir ?? InstallPlan.DefaultProgramDir(s.Options.AllUsers);
            cleanupDir = Below(Place(new TextBox { Text = dir }, 0, 0), hint, 16);
            cleanupDir.Width = BodyWidth - D(110);
            var browse = Place(new Button { Text = "Обзор…", AutoSize = true }, 0, 0, 100, 30);
            browse.Left = cleanupDir.Right + D(10);
            browse.Top = cleanupDir.Top;
            browse.Click += (o, e) => Browse(cleanupDir);
            chkLegacy = Below(Place(new CheckBox { AutoSize = true, Checked = s.Options.LegacyCache,
                Text = "Также удалить старый кэш и временные файлы установщиков SpinalAtlas" }, 0, 0), browse, 14);
            chkLegacy.Visible = InstallAttempt.HasLegacyFiles();
            if (chkLegacy.Visible) Below(Para(InstallAttempt.LegacyCache + "\n" + Path.Combine(Path.GetTempPath(), "spinalatlas-setup-<номер процесса>"), 0, 20, Color.DimGray), chkLegacy, 6);
            back.Enabled = true;
            next.Text = "Очистить";
        }

        void StartCleanup()
        {
            string dir;
            try { dir = InstallAttempt.Target(cleanupDir.Text.Trim()); }
            catch (Exception e) { MessageBox.Show(this, e.Message, Text); return; }
            bool legacy = chkLegacy.Checked;
            if (MessageBox.Show(this, "Очистить остатки установки в папке " + dir + "?"
                + (legacy ? "\nБудут также удалены старый кэш и временные файлы завершённых установщиков." : ""), Text,
                MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            s.Options.Dir = dir;
            body.Controls.Clear();
            SetHeader("Очистка", "Проверяю установку и удаляю оставшиеся файлы…");
            next.Enabled = back.Enabled = false;
            busy = true;
            cts = new CancellationTokenSource();
            var token = cts.Token;
            Task.Run(() => s.Cleanup(dir, legacy, token), token).ContinueWith(t =>
            {
                EndOperation();
                if (t.IsCanceled || t.Exception?.InnerException is OperationCanceledException)
                { ExitCode = ExitCodes.Cancelled; Close(); return; }
                if (t.Exception != null)
                {
                    ExitCode = ExitCodes.Error;
                    ShowError("Не удалось завершить очистку.\n" + t.Exception.InnerException.Message);
                    return;
                }
                ExitCode = ExitCodes.Ok;
                SetHeader("Очистка завершена", "Рабочие данные и действующая версия сохранены.");
                Para("Проверена папка " + dir + ".\nУдалены только распознанные остатки установки SpinalAtlas.", 0);
                page = PageDoneIndex;
                next.Text = "Закрыть";
                next.Enabled = true;
                cancel.Enabled = false;
            }, TaskScheduler.FromCurrentSynchronizationContext());
        }

        void EndOperation()
        {
            busy = false;
            committed = false;
            cts?.Dispose();
            cts = null;
        }

        void PageAnalysis()
        {
            SetHeader("Проверка компьютера", "Установщик смотрит, что уже есть на компьютере");
            var summary = Para("Проверяю…", 0);
            var details = new TextBox
            {
                Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Both, WordWrap = false,
                BackColor = Color.White, Font = new Font("Consolas", 8.5f), Visible = false,
            };
            Place(details, 0, 0);
            details.Width = BodyWidth;
            details.Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
            var more = Place(new Button { Text = "Подробности", Visible = false, AutoSize = true }, 0, 0);
            more.Click += (o, e) =>
            {
                details.Visible = !details.Visible;
                more.Text = details.Visible ? "Скрыть подробности" : "Подробности";
            };
            Action fill = () =>
            {
                SetText(summary, Summary(s.Report));
                Below(more, summary, 10);
                Below(details, more, 8);
                details.Height = body.ClientSize.Height - body.Padding.Bottom - details.Top;
                details.Text = s.Report.Describe(s.IsLite).Replace("\n", "\r\n");
                more.Visible = true;
                next.Enabled = CanProceedAfterAnalysis(s.Report);
            };
            if (s.Report != null) { fill(); return; }
            next.Enabled = back.Enabled = false;
            busy = true;
            cts = new CancellationTokenSource();
            var token = cts.Token;
            Task.Run(() =>
            {
                s.Analyze(token);
                updateCompatError = s.Payload.IsUpdate && s.Report != null
                    ? IncrementalPlanner.CheckUpdateCompatibility(s.Payload, s.Report.Existing, token)
                    : null;
            }, token).ContinueWith(t =>
            {
                EndOperation();
                if (t.IsCanceled || t.Exception?.InnerException is OperationCanceledException)
                { ExitCode = ExitCodes.Cancelled; Close(); return; }
                back.Enabled = true;
                if (t.Exception != null)
                {
                    SetText(summary, "Не удалось проверить компьютер: " + t.Exception.InnerException.Message);
                    return;
                }
                fill();
            }, TaskScheduler.FromCurrentSynchronizationContext());
        }

        bool CanProceedAfterAnalysis(SystemReport r)
        {
            if (r == null) return false;
            if (!s.Payload.IsUpdate) return true;
            if (r.Existing == null) return false;
            if (!s.Payload.HasProfile(r.Existing.ComputeProfile)) return false;
            if (s.Payload.IsUpdateCuda && !r.CudaSupported) return false;
            if (!string.IsNullOrEmpty(updateCompatError)) return false;
            return true;
        }

        void PageAction()
        {
            bool found = s.Report != null && s.Report.Existing != null;
            bool isUpdate = s.Payload.IsUpdate;
            SetHeader("Действие", found
                ? "SpinalAtlas уже установлен"
                : "На этом компьютере SpinalAtlas ещё не установлен");
            int top = 0;
            rbActionInstall = AddActionOption(found ? "Обновить SpinalAtlas" : "Установить SpinalAtlas",
                found ? "Поставить эту версию вместо прежней с переиспользованием неизменных пакетов и весов. Если проверка не пройдёт, останется прежняя."
                    : "Поставить программу, курс и документацию.",
                top, !isUpdate || found, s.Options.Action == "install", out top);
            rbActionRepair = AddActionOption("Восстановить текущую установку",
                isUpdate ? "Доступно только в полном (Full) или сетевом (Lite) установщике."
                    : "Переустановить программу с теми же параметрами.",
                top, found && !isUpdate, s.Options.Action == "repair" && !isUpdate, out top);
            rbActionModify = AddActionOption("Изменить параметры установки",
                isUpdate ? "Доступно только в полном (Full) или сетевом (Lite) установщике."
                    : s.Payload.IsFullCpu ? "Перейти на процессор или изменить настройки Python и ярлыков."
                    : "Выбрать другой состав: клиент, вся система для процессора или для видеокарты.",
                top, found && !isUpdate, s.Options.Action == "modify" && !isUpdate, out top);
            rbActionUninstall = AddActionOption("Удалить SpinalAtlas",
                "Удалить программу и ярлыки. Срезы, разметка, результаты и успехи в курсе останутся.",
                top, found, s.Options.Action == "uninstall", out top);
            if (!found && !(s.Options.ActionSpecified && s.Options.Action != "install"))
                Para("Остальные действия появятся после установки.", top + 2, 0, Color.DimGray);
            next.Text = "Продолжить";
        }

        RadioButton AddActionOption(string title, string detail, int top, bool enabled, bool selected, out int nextTop)
        {
            var radio = Place(new RadioButton { Text = title, AutoSize = true, Enabled = enabled, Checked = selected }, 0, top);
            var note = Below(Place(new Label { ForeColor = Color.DimGray }, 20, 0), radio, 2);
            note.Width = BodyWidth - D(20);
            SetText(note, detail);
            nextTop = (int)Math.Ceiling((note.Bottom - body.Padding.Top) / scale) + 10;
            return radio;
        }

        /// <summary>Короткий понятный итог проверки (подробности — под кнопкой).</summary>
        string Summary(SystemReport r)
        {
            var lines = new List<string>();
            if (s.Payload.IsUpdate)
            {
                string baseLabel = s.Payload.UpdateBase != null ? s.Payload.UpdateBase.FromLabel : "предыдущей версии";
                if (r.Existing == null)
                {
                    lines.Add("• На этом компьютере не найдена установленная версия SpinalAtlas.");
                    lines.Add("• Этот пакет предназначен только для обновления с " + baseLabel + " до " + s.Payload.Version + ".");
                    lines.Add("• Для новой установки используйте полный (Full) или сетевой (Lite) установщик.");
                    return string.Join("\n", lines);
                }
                if (!s.Payload.HasProfile(r.Existing.ComputeProfile))
                {
                    lines.Add("• Найдена версия " + r.Existing.Version + " с профилем «" + r.Existing.ComputeProfile + "».");
                    lines.Add("• Этот пакет обновления собран только для профиля «" + (s.Payload.IsUpdateCuda ? "cuda" : "cpu") + "».");
                    return string.Join("\n", lines);
                }
                lines.Add("• Найдена версия SpinalAtlas " + r.Existing.Version + " (" + r.ExistingDir + ") — будет обновлена до " + s.Payload.Version + ", данные сохранятся.");
                if (!string.IsNullOrEmpty(updateCompatError))
                    lines.Add("• Несовместимая база обновления: " + updateCompatError);
                if (s.Payload.IsUpdateCuda) lines.Add("• Видеокарта: " + r.GpuSummary + ". " + r.CudaReason);
                lines.Add("");
                lines.Add(CanProceedAfterAnalysis(r) ? "Всё готово к обновлению." : "Обновление этим пакетом на данном компьютере невозможно.");
                return string.Join("\n", lines);
            }
            if (r.Existing != null)
                lines.Add("• Уже установлен SpinalAtlas " + r.Existing.Version + " — он будет обновлён, ваши данные сохранятся.");
            var good = r.SuitablePythons.ToList();
            if (good.Count == 0)
                lines.Add("• Python ставить не нужно: он входит в установку.");
            else
                lines.Add("• Найден Python " + good[0].Version + ". Лучше всё же оставить встроенный: он не зависит от того, что установлено в системе.");
            if (!s.IsClient && !s.Payload.IsFullCpu) lines.Add("• Видеокарта: " + r.GpuSummary + ". " + r.CudaReason);
            lines.Add("");
            lines.Add("Всё готово к установке.");
            return string.Join("\n", lines);
        }

        void PageMode()
        {
            SetHeader(s.Payload.IsUpdate ? "Параметры обновления" : "Что установить",
                s.Payload.IsUpdate ? "Пакет обновления сохраняет профиль и настройки Python существующей установки"
                : s.Payload.IsFullCpu ? "Автономная установка Full CPU"
                : "Состав можно будет изменить, запустив установщик ещё раз");
            var computeChoices = Place(new Panel { Name = "computeProfileChoices", BackColor = Color.Transparent, TabStop = false }, 0, 0);
            computeChoices.Width = BodyWidth;
            rbClient = AddProfile(computeChoices, "client", "Интерфейс и курс, расчёты на другом сервере", null);
            rbCpu = AddProfile(computeChoices, "cpu", "Вся система, расчёты на процессоре", rbClient);
            rbCuda = AddProfile(computeChoices, "cuda", "Вся система, нейросети на видеокарте NVIDIA", rbCpu);
            computeChoices.Height = computeChoices.Controls.Cast<Control>().Max(c => c.Bottom) + D(2);
            var computeInfo = Below(Para(s.IsClient ? "Вся система есть в установщиках lite и full." : s.Report.CudaReason, 0, 20, Color.DimGray), computeChoices, 2);
            string selectedCompute = s.ProfileFor(s.Report.Existing != null ? s.Report.Existing.ComputeProfile : null);
            if (selectedCompute == "cuda" && !s.Report.CudaSupported && s.Options.Action != "repair") selectedCompute = "cpu";
            if (!s.Payload.HasProfile(selectedCompute)) selectedCompute = s.Payload.IsFullCpu ? "cpu" : "client";
            rbClient.Checked = selectedCompute == "client";
            rbCpu.Checked = selectedCompute == "cpu";
            rbCuda.Checked = selectedCompute == "cuda";
            var pythonTitle = Below(Place(new Label { Text = "Python:", Font = new Font(BaseFont, FontStyle.Bold), AutoSize = true }, 0, 0), computeInfo, 14);
            var pythonChoices = Place(new Panel
            {
                Name = "pythonModeChoices", BackColor = Color.Transparent, TabStop = false,
            }, 0, 0);
            pythonChoices.Width = BodyWidth;
            pythonChoices.Top = pythonTitle.Bottom + D(6);
            rbOwn = PlaceIn(pythonChoices, new RadioButton
            {
                Text = "Встроенный " + s.Payload.PythonVersion + " (рекомендуется)", Checked = true, AutoSize = true,
            }, 20, 0);
            rbExisting = PlaceIn(pythonChoices,
                new RadioButton { Text = "Уже установленный Python 3.13 x64, пакеты в отдельном окружении", AutoSize = true }, 20, 24);
            pythonChoices.Height = rbExisting.Bottom + D(2);
            cbPython = Below(Place(new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList }, 38, 0), pythonChoices, 4);
            cbPython.Width = BodyWidth - D(38);
            var info = Below(Para("", 0, 38, Color.DimGray), cbPython, 4);
            var suitable = s.Report.SuitablePythons.ToList();
            foreach (var p in suitable) cbPython.Items.Add(p);
            if (suitable.Count == 0)
            {
                rbExisting.Enabled = cbPython.Enabled = false;
                SetText(info, "Подходящий CPython 3.13 x64 не найден.");
            }
            else
            {
                cbPython.SelectedIndex = 0;
                Action showNotes = () =>
                {
                    var p = cbPython.SelectedItem as PythonInfo;
                    SetText(info, p == null ? "" : string.Join("\n", p.Notes));
                };
                cbPython.SelectedIndexChanged += (o, e) => { showNotes(); rbExisting.Checked = true; };
                showNotes();
            }
            string selectedMode = s.Options.Mode ?? (s.Report.Existing != null ? s.Report.Existing.Mode : "own");
            if (selectedMode == "existing" && suitable.Count > 0)
            {
                rbExisting.Checked = true;
                if (s.Report.Existing != null && !string.IsNullOrWhiteSpace(s.Report.Existing.BasePython))
                {
                    int existingIndex = suitable.FindIndex(p => string.Equals(p.Exe, s.Report.Existing.BasePython, StringComparison.OrdinalIgnoreCase));
                    if (existingIndex >= 0) cbPython.SelectedIndex = existingIndex;
                }
            }

            if (s.Options.Action == "repair" || s.Payload.IsUpdate)
            {
                rbOwn.Enabled = rbExisting.Enabled = cbPython.Enabled = false;
                rbClient.Enabled = selectedCompute == "client";
                rbCpu.Enabled = selectedCompute == "cpu";
                rbCuda.Enabled = selectedCompute == "cuda" && s.Report.CudaSupported;
            }
        }

        RadioButton AddProfile(Panel panel, string profile, string title, Control above)
        {
            bool has = s.Payload.HasProfile(profile);
            string size = !has ? "" : "  (" + (s.IsLite && !s.IsClient
                ? "скачать " + SizeText(Json.Long(s.Payload.Profile(profile), "download_bytes")) + ", " : "")
                + "займёт " + SizeText(Json.Long(s.Payload.Profile(profile), "installed_bytes_estimate")) + ")";
            var radio = PlaceIn(panel, new RadioButton { Text = title + size, AutoSize = true, Enabled = has && (profile != "cuda" || s.Report.CudaSupported) }, 20, 0);
            if (above != null) radio.Top = above.Bottom + D(4);
            return radio;
        }

        static string SizeText(long bytes)
        {
            double mb = bytes / 1e6;
            return mb < 1000 ? mb.ToString("0") + " МБ" : (mb / 1000).ToString("0.0") + " ГБ";
        }

        /// <summary>Свободное место на диске выбранной папки. −1 — путь ещё не дописан или диск недоступен.</summary>
        static long FreeSpace(string dir)
        {
            try { return new DriveInfo(Path.GetPathRoot(Path.GetFullPath(dir.Trim()))).AvailableFreeSpace; }
            catch (Exception) { return -1; }
        }

        void PageFolders()
        {
            SetHeader("Папки и ярлыки", "Куда поставить программу и где хранить ваши данные");
            bool allUsers = s.Options.AllUsersSpecified ? s.Options.AllUsers :
                s.Report.Existing != null ? s.Report.Existing.AllUsers : s.Options.AllUsers;
            string defDir = s.Options.Dir ?? (s.Report.Existing != null ? s.Report.ExistingDir : InstallPlan.DefaultProgramDir(allUsers));
            int browseW = 96, gap = 8;
            int boxW = (int)Math.Round((BodyWidth - D(browseW + gap)) / scale);

            var l1 = Para("Папка программы:", 0);
            tbDir = Below(Place(new TextBox { Text = defDir }, 0, 0, boxW), l1, 4);
            var bDir = Place(new Button { Text = "Обзор…", AutoSize = true, MinimumSize = new Size(D(96), D(30)) }, boxW + gap, 0, browseW);
            bDir.Top = tbDir.Top;
            bDir.Click += (o, e) => Browse(tbDir);
            // Сколько займёт программа и сколько места есть — разные числа, поэтому и строка отдельная
            var room = Below(Para("Свободно", 0), bDir, 4);
            Action showRoom = () =>
            {
                string profile = rbCuda.Checked ? "cuda" : rbCpu.Checked ? "cpu" : "client";
                long need = s.Payload.IsUpdate
                    ? s.RequiredIncrementalBytes(s.Payload.ArtifactsFor(profile).Sum(a => a.Size))
                    : s.RequiredBytes(profile, s.Payload.ArtifactsFor(profile)
                        .Where(a => rbOwn.Checked || a.Kind != "python").Sum(a => a.Size));
                long free = FreeSpace(tbDir.Text);
                room.ForeColor = free >= 0 && free < need ? Color.Firebrick : Color.DimGray;
                SetText(room, "С временными файлами на этом диске потребуется около " + SizeText(need) + "."
                    + (free < 0 ? "" : " Свободно " + SizeText(free) + "."));
            };
            if (s.Payload.IsUpdate) { tbDir.ReadOnly = true; bDir.Enabled = false; }
            tbDir.TextChanged += (o, e) => showRoom();
            showRoom();
            var l2 = Below(Para("Папка с данными: срезы, результаты и курс. При удалении программы она сохраняется:", 0), room, 10);
            string defaultUserRoot = !string.IsNullOrWhiteSpace(s.Options.UserDir) ? s.Options.UserDir
                : s.Report.Existing != null && !string.IsNullOrWhiteSpace(s.Report.Existing.UserDir)
                    ? s.Report.Existing.UserDir : InstallRecord.DefaultUserDir();
            tbUser = Below(Place(new TextBox { Text = defaultUserRoot }, 0, 0, boxW), l2, 4);
            var bUser = Place(new Button { Text = "Обзор…", AutoSize = true, MinimumSize = new Size(D(96), D(30)) }, boxW + gap, 0, browseW);
            bUser.Top = tbUser.Top;
            bUser.Click += (o, e) => Browse(tbUser);

            chkAllUsers = Below(Place(new CheckBox { Text = "Для всех пользователей компьютера (нужны права администратора)", AutoSize = true, Checked = allUsers }, 0, 0), bUser, 16);
            bool desktopMain = s.Options.DesktopMainSpecified ? s.Options.DesktopMain : s.Report.Existing == null || s.Report.Existing.DesktopMain;
            bool desktopLearn = s.Options.DesktopLearnSpecified ? s.Options.DesktopLearn : s.Report.Existing != null && s.Report.Existing.DesktopLearn;
            chkDesktopMain = Below(Place(new CheckBox { Text = "Ярлык SpinalAtlas на рабочем столе", AutoSize = true, Checked = desktopMain }, 0, 0), chkAllUsers, 6);
            chkDesktopLearn = Below(Place(new CheckBox { Text = "Ярлык курса на рабочем столе", AutoSize = true, Checked = desktopLearn }, 0, 0), chkDesktopMain, 4);
            const string everyUser = "«Документы\\SpinalAtlas» каждого пользователя";
            chkAllUsers.CheckedChanged += (o, e) =>
            {
                tbDir.Text = InstallPlan.DefaultProgramDir(chkAllUsers.Checked);
                tbUser.Enabled = bUser.Enabled = !chkAllUsers.Checked;
                tbUser.Text = chkAllUsers.Checked ? everyUser : InstallRecord.DefaultUserDir();
            };
            if (allUsers) { tbUser.Enabled = bUser.Enabled = false; tbUser.Text = everyUser; }
            if (s.Payload.IsUpdate) { chkAllUsers.Enabled = false; }
            var menuText = Below(Para("В меню «Пуск» появятся ярлыки интерфейса, курса, консоли, документации и удаления.", 0, 0, Color.DimGray), chkDesktopLearn, 12);
            if (s.Report.Existing != null)
                Below(Para("Найдена версия " + s.Report.Existing.Version + ". Она будет заменена, только если оставить ту же папку программы; ваши работы останутся.",
                     0, 0, Color.DarkGreen), menuText, 8);
            next.Text = s.Payload.IsUpdate ? "Обновить"
                : s.Options.Action == "repair" ? "Восстановить"
                : s.Options.Action == "modify" ? "Изменить" : "Установить";
        }

        void Browse(TextBox tb)
        {
            using (var d = new FolderBrowserDialog { SelectedPath = Directory.Exists(tb.Text) ? tb.Text : "" })
                if (d.ShowDialog(this) == DialogResult.OK) tb.Text = d.SelectedPath;
        }

        bool BuildPlan()
        {
            string dir = tbDir.Text.Trim();
            if (dir.Length == 0 || !Path.IsPathRooted(dir))
            {
                MessageBox.Show(this, "Укажите полный путь к папке программы.", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }
            bool sameAsExisting = s.Report.Existing != null && Engine.SameDirectory(dir, s.Report.ExistingDir);
            try
            {
                dir = InstallAttempt.Target(dir);
                if (!sameAsExisting && Directory.Exists(dir) && Directory.EnumerateFileSystemEntries(dir).Any()
                    && !InstallAttempt.MarkedIds(dir).Any())
                {
                    MessageBox.Show(this, "Папка " + dir + " не пуста. Выберите пустую папку или вернитесь к очистке на первом экране.", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return false;
                }
            }
            catch (Exception e)
            {
                MessageBox.Show(this, e.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }
            plan = new InstallPlan
            {
                OwnPython = rbOwn.Checked,
                Existing = rbExisting.Checked ? cbPython.SelectedItem as PythonInfo : null,
                ProgramDir = dir,
                AllUsers = chkAllUsers.Checked,
                UserDir = chkAllUsers.Checked ? null : NullIfDefault(tbUser.Text.Trim()),
                WorkspaceDir = NullIfDefaultPath(s.Options.WorkspaceDir ?? (s.Report.Existing == null ? null : s.Report.Existing.WorkspacePath)),
                LearnDir = NullIfDefaultPath(s.Options.LearnDir ?? (s.Report.Existing == null ? null : s.Report.Existing.LearnPath)),
                ComputeProfile = rbCuda.Checked ? "cuda" : rbCpu.Checked ? "cpu" : "client",
                DesktopMain = chkDesktopMain.Checked,
                DesktopLearn = chkDesktopLearn.Checked,
                ArpKeyName = s.Options.ArpKeyName,
                StartMenuOverride = s.Options.StartMenu,
                RegisterArp = !s.Options.NoArp,
                Quiet = s.Options.Quiet,
            };
            string actionError = s.ValidateAction(plan);
            if (actionError != null)
            {
                MessageBox.Show(this, actionError, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }
            // те же решения — в параметры (для повторного запуска с правами или полного установщика)
            s.Options.Mode = plan.OwnPython ? "own" : "existing";
            s.Options.Python = plan.Existing != null ? plan.Existing.Exe : null;
            s.Options.Dir = plan.ProgramDir;
            s.Options.UserDir = plan.UserDir;
            s.Options.AllUsers = plan.AllUsers;
            s.Options.AllUsersSpecified = true;
            s.Options.DesktopMain = plan.DesktopMain;
            s.Options.DesktopLearn = plan.DesktopLearn;
            s.Options.Compute = plan.ComputeProfile;
            return true;
        }

        static string NullIfDefault(string dir)
        {
            return string.Equals(dir, InstallRecord.DefaultUserDir(), StringComparison.OrdinalIgnoreCase) ? null : dir;
        }

        static string NullIfDefaultPath(string path)
        {
            return string.IsNullOrWhiteSpace(path) ? null : Path.GetFullPath(path);
        }

        void Elevate()
        {
            try
            {
                Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, s.Options.ToArgs(false, true))
                { UseShellExecute = true, Verb = "runas" });
                ExitCode = ExitCodes.Ok;
                Close();
            }
            catch (System.ComponentModel.Win32Exception)
            {
                MessageBox.Show(this, "Без прав администратора можно поставить SpinalAtlas только для себя.",
                                Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
        }

        void BuildInstallView()
        {
            SetHeader("Установка", s.IsLite && !s.IsClient
                ? "При обрыве связи можно повторить загрузку или выбрать локальный комплект."
                : "Установка из локального комплекта. Интернет не нужен.");
            back.Enabled = next.Enabled = false;
            stage = Place(new Label { Text = "Подготовка…", AutoEllipsis = true }, 0, 0, -1, 40);
            stage.Width = BodyWidth;
            bar = Place(new ProgressBar(), 0, 44, -1, 20);
            bar.Width = BodyWidth;
            logBox = Place(new TextBox
            {
                Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
                BackColor = Color.White, Font = new Font("Consolas", 8.5f),
            }, 0, 74);
            logBox.Width = BodyWidth;
            logBox.Height = Math.Max(D(80), BodyHeight - D(74));
            logBox.Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
            bar.Anchor = stage.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
        }

        void PageInstall()
        {
            BuildInstallView();
            Action<string> onLine = text => { if (IsHandleCreated) BeginInvoke((Action)(() => logBox.AppendText(text + "\r\n"))); };
            s.Log.Line += onLine;
            busy = true;
            cts = new CancellationTokenSource();
            var token = cts.Token;
            Task.Run(() =>
            {
                if (s.Report == null) s.Analyze(token);
                if (plan == null)
                {
                    string err;
                    plan = s.PlanFromOptions(out err);
                    if (plan == null) throw new InvalidOperationException(err);
                }
                string actionError = s.ValidateAction(plan);
                if (actionError != null) throw new InvalidOperationException(actionError);
                return s.Install(plan, (pct, text) => BeginInvoke((Action)(() =>
                {
                    if (token.IsCancellationRequested) return;
                    if (pct >= 98) { committed = true; cancel.Enabled = false; }
                    bar.Value = Math.Min(100, pct);
                    stage.Text = text;
                })), token);
            }, token).ContinueWith(t =>
            {
                EndOperation();
                s.Log.Line -= onLine;
                if (t.IsCanceled || (t.Exception != null && t.Exception.InnerException is OperationCanceledException))
                {
                    ExitCode = ExitCodes.Cancelled;
                    Close();
                    return;
                }
                if (t.Exception != null)
                {
                    var e = t.Exception.InnerException;
                    if (e is DownloadFailedException) { OfferFull("Не удалось получить установочные файлы.\r\n" + e.Message); return; }
                    if (e is LongPathException) { ShowLongPathFailure(e.Message); return; }
                    if (e is RuntimeValidationException && ((RuntimeValidationException)e).Profile == "cuda")
                    { ShowCudaFailure(e.Message); return; }
                    ExitCode = e is InsufficientSpaceException ? ExitCodes.DiskFull : ExitCodes.Error;
                    ShowError(e.Message);
                    return;
                }
                ExitCode = ExitCodes.Ok;
                Show(PageDoneIndex);
            }, TaskScheduler.FromCurrentSynchronizationContext());
        }

        void ShowError(string message)
        {
            SetHeader(page == PageCleanupIndex ? "Ошибка очистки" : "Установка не удалась", "Сведения об ошибке");
            body.AutoScrollPosition = Point.Empty;
            body.Controls.Clear();
            var detail = Para(message + (s.Log.Path == null ? "" : "\n\nЖурнал: " + s.Log.Path), 0);
            var save = Below(Place(new Button { Text = "Сохранить журнал…", AutoSize = true }, 0, 0), detail, 12);
            save.Click += (sender, args) =>
            {
                using (var d = new SaveFileDialog { FileName = "SpinalAtlasSetup.log", Filter = "Журнал|*.log" })
                    if (d.ShowDialog(this) == DialogResult.OK && !s.Log.CopyTo(d.FileName))
                        MessageBox.Show(this, "Не удалось записать журнал. Выберите другую папку.", Text);
            };
            CleanupLink(save);
            cancel.Enabled = false;
            next.Text = "Закрыть";
            next.Enabled = true;
            back.Enabled = false;
            page = PageDoneIndex;
            chkLaunch = null;
        }

        void ShowCudaFailure(string detail)
        {
            SetHeader("Видеокарта не прошла проверку", "Прежняя установка, если она была, и ваши данные не изменились");
            body.AutoScrollPosition = Point.Empty;
            body.Controls.Clear();
            Para(detail + "\n\nМожно повторить, поставить версию для процессора или отменить установку.", 0);
            var retry = Place(new Button { Text = "Повторить" }, 0, 0, 142, 32);
            var cpu = Place(new Button { Text = "Для процессора" }, 150, 0, 150, 32);
            var close = Place(new Button { Text = "Отмена" }, 308, 0, 100, 32);
            int top = body.Controls.OfType<Label>().Last().Bottom + D(16);
            retry.Top = cpu.Top = close.Top = top;
            retry.Click += (sender, args) =>
            {
                s.Options.Compute = "cuda";
                plan = null;
                Show(PageInstallIndex);
            };
            cpu.Enabled = s.Payload.HasProfile("cpu");
            cpu.Click += (sender, args) =>
            {
                s.Options.Compute = "cpu";
                if (plan != null) plan.ComputeProfile = "cpu";
                Show(PageInstallIndex);
            };
            close.Click += (sender, args) => { ExitCode = ExitCodes.CudaFailed; Close(); };
            page = PageDoneIndex;
            next.Enabled = back.Enabled = false;
            cancel.Enabled = false;
        }

        void ShowLongPathFailure(string detail)
        {
            SetHeader("Слишком длинный путь", "Windows не сможет безопасно установить все файлы SpinalAtlas в выбранный каталог");
            body.AutoScrollPosition = Point.Empty;
            body.Controls.Clear();
            Para(detail + "\n\nМожно указать более короткий каталог или отдельно включить поддержку длинных путей Windows. Включение изменит системную настройку и потребует подтверждения UAC.", 0);
            int top = body.Controls.OfType<Label>().Last().Bottom + D(16);
            var shorter = Place(new Button { Text = "Выбрать короткий путь" }, 0, top, 180, 34);
            var enable = Place(new Button { Text = "Включить поддержку (UAC)" }, 190, top, 210, 34);
            var close = Place(new Button { Text = "Закрыть" }, 410, top, 100, 34);
            shorter.Click += (sender, args) => Show(PageFoldersIndex);
            enable.Click += (sender, args) =>
            {
                try
                {
                    LongPathPolicy.EnableWithElevation();
                    var restart = new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, s.Options.ToArgs(false, false))
                    { UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) };
                    Process.Start(restart);
                    ExitCode = ExitCodes.Ok;
                    Close();
                }
                catch (Exception e)
                {
                    MessageBox.Show(this, "Поддержка длинных путей не включена.\n\n" + e.Message, Text,
                        MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            };
            close.Click += (sender, args) => { ExitCode = ExitCodes.Error; Close(); };
            page = PageDoneIndex;
            next.Enabled = back.Enabled = false;
            cancel.Enabled = false;
        }

        void PageDone()
        {
            SetHeader(s.Payload.IsUpdate ? "SpinalAtlas обновлён" : "SpinalAtlas установлен", "Всё готово");
            string user = s.Installed != null ? s.Installed.ResolveUserDir() : "";
            string profile = s.Installed == null ? s.Options.Compute : s.Installed.ComputeProfile;
            var done = Para("SpinalAtlas " + BuildVersion.Text + " установлен.\n\n"
               + (profile == "client" ? "• Адрес сервера задаётся в интерфейсе, раздел «Подключения». Курс работает и без сервера.\n"
                                      : "• Вся система работает на этом компьютере. Она запускается вместе с интерфейсом и останавливается через значок возле часов.\n")
               + "• Ваши данные: " + user + "\n"
               + "• С чего начать: раздел «Курс» в интерфейсе.", 0);
            chkLaunch = Below(Place(new CheckBox { Text = "Открыть SpinalAtlas", AutoSize = true, Checked = true }, 0, 0), done, 16);
            next.Text = "Готово";
            back.Enabled = false;
            cancel.Enabled = false;
        }

        static void TryStart(string exe, string args)
        {
            try { Process.Start(new ProcessStartInfo(exe, args) { UseShellExecute = false }); } catch (Exception) { }
        }

        // --- переход на полный установщик ---------------------------------------------

        void OfferFull(string reason)
        {
            using (var d = new FallbackDialog(s, reason))
            {
                var r = d.ShowDialog(this);
                if (r == DialogResult.OK)
                {
                    s.Options.Source = d.SourceDirectory;
                    plan = null;
                    Show(PageInstallIndex);
                }
                else if (page == PageInstallIndex)
                {
                    ExitCode = ExitCodes.DownloadFailed;
                    ShowError(reason);
                }
            }
        }
    }
}
