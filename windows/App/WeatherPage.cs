using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Места слева, погода выбранного справа: сегодня, неделя или таблица на 3 дня.</summary>
public class WeatherPage : UserControl, IPage, ILive
{
    private static readonly TimeSpan Fresh = TimeSpan.FromMinutes(10);   // чаще прогноз не меняется

    private readonly Shell _shell;
    private readonly BotApi _api;
    private readonly Loader<PlacesResp> _places;
    private readonly ContentControl _right = new() { Focusable = false };
    private Place? _at;
    private int _days = 1;
    private bool _saved;
    private DateTime _read;

    private StackPanel _list = new();   // места слева

    /// <param name="open">Место из сообщения бота; null — то, что смотрели в прошлый раз.</param>
    public WeatherPage(Shell shell, BotApi api, Place? open)
    {
        (_shell, _api) = (shell, api);
        _at = open ?? Place.Unpack(shell.Settings.Choice("place"));
        _places = new Loader<PlacesResp>(api, (a, ct) => a.Places(ct), List);
        var g = new Grid();
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(230) });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        Grid.SetColumn(_right, 1);
        g.Children.Add(_places);
        g.Children.Add(_right);
        Content = g;
        if (_at != null) Show();
    }

    public void Reload()
    {
        _places.Reload();
        _read = DateTime.UtcNow;
        MainWindow.FindPage(_right)?.Reload();
    }

    public void Auto() { if (DateTime.UtcNow - _read > Fresh) Reload(); }

    // ---------- места ----------

    private UIElement List(PlacesResp r)
    {
        var saved = r.Places ?? [];
        var recent = (r.Recent ?? []).Where(p => !saved.Any(p.Same)).ToList();
        var all = saved.Concat(recent).ToList();
        if (_at == null && (all.FirstOrDefault() ?? r.Last) is { } first) (_at, _saved) = (first, saved.Count > 0);
        if (_at == null) _right.Content = Ui.Text("Мест пока нет: найдите город кнопкой слева.");
        else
        {
            // имя и «моё ли место» знает бот: место могли переименовать или удалить
            var now = all.FirstOrDefault(p => p.Id == _at.Id) ?? all.FirstOrDefault(_at.Same) ?? _at;
            var mine = saved.Contains(now);
            if (now != _at || mine != _saved || _right.Content == null) { (_at, _saved) = (now, mine); Show(); }
        }
        var col = _list = new StackPanel();
        void Group(string title, List<Place> items)
        {
            if (items.Count == 0) return;
            var head = Ui.Text(title, 13, bold: true);
            head.Margin = new Thickness(0, col.Children.Count == 0 ? 0 : 14, 0, 6);
            col.Children.Add(head);
            var list = new ListBox { BorderThickness = new Thickness(0), Background = null, Margin = new Thickness(-6, 0, 0, 0) };
            // длинное имя сокращается, а не прокручивается вбок: полоса прокрутки закрывала бы строку
            ScrollViewer.SetHorizontalScrollBarVisibility(list, ScrollBarVisibility.Disabled);
            ScrollViewer.SetVerticalScrollBarVisibility(list, ScrollBarVisibility.Disabled);
            Ui.PassWheel(list);
            foreach (var p in items)
            {
                var (town, region) = p.Split();
                var small = region == "" ? null : Ui.Small(region);
                if (small != null) (small.TextWrapping, small.TextTrimming) = (TextWrapping.NoWrap, TextTrimming.CharacterEllipsis);
                var item = new ListBoxItem { Content = Ui.Column(0, Ui.Text(town, wrap: false), small), ToolTip = p.Name, HorizontalContentAlignment = HorizontalAlignment.Stretch, Tag = p, IsSelected = p.Id == _at?.Id, Padding = new Thickness(10, 7, 10, 7) };
                System.Windows.Automation.AutomationProperties.SetName(item, p.Name);
                list.Items.Add(item);
            }
            list.SelectionChanged += (_, _) =>
            {
                if (list.SelectedItem is not ListBoxItem { Tag: Place p }) return;
                foreach (var other in col.Children.OfType<ListBox>()) if (other != list) other.SelectedItem = null;
                Pick(p, items == saved);
            };
            col.Children.Add(list);
        }
        Group("Мои места", saved);
        Group("Недавние", recent);
        var find = Ui.Button("🔎 Найти город", Find);
        find.Margin = new Thickness(0, 14, 0, 0);
        col.Children.Add(find);
        return col;
    }

    private void Find()
    {
        var d = new SearchDialog(_api);
        if (!d.Ask() || d.Found is not { } p) return;
        Pick(p, saved: false);
        // выделить найденное, а если его в списке нет — никакое
        foreach (var item in _list.Children.OfType<ListBox>().SelectMany(l => l.Items.OfType<ListBoxItem>()).ToList())
            item.IsSelected = item.Tag is Place t && t.Same(p);
    }

    private void Pick(Place p, bool saved)
    {
        if (p == _at && saved == _saved && _right.Content is Panel) return;
        (_at, _saved) = (p, saved);
        _shell.Settings.Choose("place", p.Pack());
        Show();
    }

    // ---------- погода ----------

    private void Show()
    {
        var p = _at!;
        _read = DateTime.UtcNow;
        var body = new ContentControl { Focusable = false };
        void Load() => body.Content = new Loader<WeatherResp>(_api, (a, ct) => a.Weather(p, _days, ct), Render);
        Load();
        var top = Ui.Column(8, Ui.Title(p.Name),
            Ui.Chips([(1, "Сегодня"), (7, "Неделя"), (3, "Таблица на 3 дня")], _days, d => { _days = d; Load(); }),
            !_shell.Settings.CanEdit ? null : Ui.Buttons(
                _saved ? null : Ui.Button("⭐ В «Мои места»", () => Change($"Добавить «{p.Name}» в «Мои места»?", () => _api.AddPlace(p))),
                _saved ? Ui.Button("✏️ Переименовать", Rename) : null,
                Ui.Button("⚠️ Предупреждать", () => Change($"Включить предупреждения для «{p.Name}»? Виды можно выбрать в разделе «Предупреждения».", () => _api.AddAlerts(p))),
                Ui.Button("🔔 Рассылка…", () => SubsPage.New(_api, p)),
                _saved ? Ui.Button("🗑 Удалить", () => Change($"Удалить «{p.Name}» из «Моих мест»?", () => _api.DeletePlace(p), danger: true)) : null));
        var d = new DockPanel();
        DockPanel.SetDock(top, Dock.Top);
        d.Children.Add(top);
        d.Children.Add(body);
        _right.Content = d;
    }

    private void Change(string question, Func<Task<string>> action, bool danger = false)
    {
        if (AskDialog.Run(question, action, danger)) _places.Reload();
    }

    private void Rename()
    {
        var p = _at!;
        var name = Ui.Input(p.Name, 40);
        name.Loaded += (_, _) => { name.Focus(); name.SelectAll(); };
        if (!new FormDialog("Переименовать", Ui.Field("Новое название", name), "Дальше", () => name.Text.Trim() is var t && t != "" && t != p.Name).Ask()) return;
        Change($"Переименовать «{p.Name}» в «{name.Text.Trim()}»? Имя поменяется и в рассылках, и в предупреждениях.", () => _api.RenamePlace(p, name.Text.Trim()));
    }

    private UIElement Render(WeatherResp r)
    {
        // текст бота, рядом (или ниже, если окно узкое) — графики
        var text = Ui.Card(Ui.BotText(r.Text, wide: r.Text.Contains("<pre>")));
        var charts = (r.Charts ?? []).Select(Chart).ToList();
        if (charts.Count == 0) return Ui.Narrow(text, 1000);
        var side = Ui.Column(12, [.. charts]);
        var g = new Grid();
        g.ColumnDefinitions.Add(new ColumnDefinition());
        g.ColumnDefinitions.Add(new ColumnDefinition());
        g.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        g.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        text.VerticalAlignment = VerticalAlignment.Top;
        g.Children.Add(text);
        g.Children.Add(side);
        void Place(double width)
        {
            var wide = width >= 900;
            Grid.SetColumnSpan(text, wide ? 1 : 2);
            Grid.SetColumnSpan(side, wide ? 1 : 2);
            Grid.SetColumn(side, wide ? 1 : 0);
            Grid.SetRow(side, wide ? 0 : 1);
            side.Margin = wide ? new Thickness(12, 0, 0, 0) : new Thickness(0, 12, 0, 0);
        }
        Place(1000);
        g.SizeChanged += (_, e) => { if (e.WidthChanged) Place(e.NewSize.Width); };
        return g;
    }

    /// <summary>График бота; нажатие открывает его в отдельном окне крупно.</summary>
    private static UIElement Chart(byte[] png)
    {
        var bmp = new BitmapImage();
        bmp.BeginInit();
        bmp.CacheOption = BitmapCacheOption.OnLoad;
        bmp.StreamSource = new MemoryStream(png);
        bmp.EndInit();
        bmp.Freeze();
        Image Img() { var i = new Image { Source = bmp, Stretch = Stretch.Uniform }; RenderOptions.SetBitmapScalingMode(i, BitmapScalingMode.HighQuality); return i; }
        var small = Img();
        (small.MaxHeight, small.Cursor, small.ToolTip, small.HorizontalAlignment) = (460, Cursors.Hand, "Нажмите, чтобы увеличить", HorizontalAlignment.Left);
        System.Windows.Automation.AutomationProperties.SetName(small, "График");
        small.MouseLeftButtonUp += (_, _) =>
        {
            var w = new Window
            {
                Title = "График", Content = Img(), Width = 1100, Height = 760, WindowStartupLocation = WindowStartupLocation.CenterOwner,
                Owner = Application.Current.Windows.OfType<MainWindow>().FirstOrDefault(),
            };
            w.KeyDown += (_, e) => { if (e.Key == Key.Escape) w.Close(); };
            w.Show();
        };
        return small;
    }
}

/// <summary>Поиск города тем же геокодером, что у бота.</summary>
public class SearchDialog : FormDialog
{
    /// <summary>Что выбрали.</summary>
    public Place? Found { get; private set; }

    public SearchDialog(BotApi api) : this(api, Ui.Input(max: 80), new ContentControl { Focusable = false }) { }

    private SearchDialog(BotApi api, TextBox text, ContentControl list) : base("Найти город", Ui.Column(12, Ui.Field("Город или посёлок", text), list))
    {
        var asked = 0;
        async void Search()
        {
            var q = text.Text.Trim();
            if (q.Length < 2) return;
            var mine = ++asked;
            list.Content = Ui.Small("Ищу…");
            UIElement found;
            try
            {
                var r = (await api.Search(q)).Places ?? [];
                found = r.Count == 0 ? Ui.Text("Ничего не нашлось.")
                    : Ui.Column(6, [.. r.Select(p => Ui.CardButton(Ui.Text(p.Name), p.Name, () => { Found = p; DialogResult = true; }))]);
            }
            catch (ApiError e) { found = Ui.Error(e.Message); }
            if (mine == asked) list.Content = found;   // ответ на прежний запрос не нужен
        }
        text.Loaded += (_, _) => text.Focus();
        text.KeyDown += (_, e) => { if (e.Key == Key.Enter) { e.Handled = true; Search(); } };
        ((Panel)((Panel)list.Parent).Children[0]).Children.Add(new ContentControl { Content = Ui.Button("Найти", Search, accent: true), Margin = new Thickness(0, 8, 0, 0), Focusable = false });
    }
}
