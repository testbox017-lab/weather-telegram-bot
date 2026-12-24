using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Предупреждения: по карточке на место, виды — кнопками.</summary>
public class AlertsPage : UserControl
{
    private readonly Shell _shell;
    private readonly BotApi _api;
    private readonly Loader<AlertsResp> _loader;

    public AlertsPage(Shell shell, BotApi api)
    {
        (_shell, _api) = (shell, api);
        Content = _loader = new Loader<AlertsResp>(api, (a, ct) => a.Alerts(ct), Render);
    }

    private UIElement Render(AlertsResp r)
    {
        var edit = _shell.Settings.CanEdit;
        if (r.Alerts is not { Count: > 0 } all)
            return Ui.Text(edit ? "Предупреждений нет. Включить: «Погода» → место → «⚠️ Предупреждать»." : "Предупреждений нет. Они включаются в боте: /alerts.");
        return Ui.Narrow(Ui.Column(12, [.. all.Select(a => Ui.Card(Ui.Column(8, Ui.Title(a.Name),
            edit ? Ui.Toggles((a.Kinds ?? []).Select(k => (k, k.Label, k.On)), (k, on) =>
                    Ask($"{(on ? "Включить" : "Выключить")} «{k.Label}» для «{a.Name}»?", () => _api.ToggleAlert(a.Id, k.Code)))
                : Ui.Text(string.Join(", ", (a.Kinds ?? []).Where(k => k.On).Select(k => k.Label)) is var on && on != "" ? on : "Все виды выключены"),
            !edit ? null : (a.Kinds ?? []).Any(k => k.On)
                ? Ui.Buttons(Ui.Button("🗑 Выключить все", () => Ask($"Выключить все предупреждения для «{a.Name}»?", () => _api.DeleteAlerts(a.Id), danger: true)))
                : Ui.Buttons(Ui.Button("🗑 Убрать из списка", () => Ask($"Убрать «{a.Name}» из предупреждений?", () => _api.DeleteAlerts(a.Id)))))))]));
    }

    /// <summary>true — бот изменение принял.</summary>
    private bool Ask(string question, Func<Task<string>> action, bool danger = false)
    {
        var done = false;
        if (AskDialog.Run(question, async () => { var text = await action(); done = true; return text; }, danger)) _loader.Reload();
        return done;
    }
}

/// <summary>Рассылки по расписанию.</summary>
public class SubsPage : UserControl
{
    private readonly Shell _shell;
    private readonly BotApi _api;
    private readonly Loader<SubsResp> _loader;

    public SubsPage(Shell shell, BotApi api)
    {
        (_shell, _api) = (shell, api);
        Content = _loader = new Loader<SubsResp>(api, (a, ct) => a.Subs(ct), Render);
    }

    private UIElement Render(SubsResp r)
    {
        var edit = _shell.Settings.CanEdit;
        if (r.Subs is not { Count: > 0 } all)
            return Ui.Text(edit ? "Рассылок нет. Создать: «Погода» → место → «🔔 Рассылка…»." : "Рассылок нет. Они создаются в боте: /subs.");
        return Ui.Narrow(Ui.Column(12, [.. all.Select(s => Ui.Card(Ui.Column(6, Ui.Title(s.Name),
            Ui.Text(s.Schedule + (s.Short ? " · краткая сводка" : "")),
            s.Condition == null ? null : Ui.Text("Условие: " + s.Condition),
            DateTimeOffset.TryParse(s.Next, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var next) ? Ui.Small("Следующая: " + Fmt.Time(next)) : null,
            !edit ? null : Ui.Buttons(
                Ui.Button(s.Short ? "Сделать полной" : "Сделать краткой", () => Ask($"Присылать «{s.Name}» {(s.Short ? "полностью" : "кратко")}?", () => _api.ToggleShort(s.Id))),
                Ui.Button("🗑 Отключить", () => Ask($"Отключить рассылку «{s.Name}»?", () => _api.DeleteSub(s.Id), danger: true))))))]));
    }

    private void Ask(string question, Func<Task<string>> action, bool danger = false)
    {
        if (AskDialog.Run(question, action, danger)) _loader.Reload();
    }

    /// <summary>Новая рассылка для места.</summary>
    public static void New(BotApi api, Place p)
    {
        var when = Ui.Input("08:00");
        var cond = Ui.Input();
        var brief = Ui.Check("Краткая сводка, без графиков", false, _ => { });
        when.Loaded += (_, _) => { when.Focus(); when.SelectAll(); };
        if (!new FormDialog($"Рассылка: {p.Name}", Ui.Column(14,
                Ui.Field("Когда присылать", when, "08:00 · 7:30 и 19:00 · по будням 07:30 · каждые 3 ч"),
                Ui.Field("Только если (необязательно)", cond, "дождь, снег, мороз, ниже -5, выше 25"), brief), "Дальше", () => when.Text.Trim() != "").Ask()) return;
        var (schedule, condition, isBrief) = (when.Text.Trim(), cond.Text.Trim(), brief.IsChecked == true);
        AskDialog.Run($"Рассылка для «{p.Name}»: {schedule}{(condition == "" ? "" : ", только если " + condition)}{(isBrief ? ", кратко" : "")}?",
            () => api.AddSub(p, schedule, isBrief, condition));
    }
}

/// <summary>Поездки: только просмотр, как и на телефоне.</summary>
public class TripsPage : UserControl
{
    public TripsPage(BotApi api) => Content = new Loader<TripsResp>(api, (a, ct) => a.Trips(ct), Render);

    private static UIElement Render(TripsResp r)
    {
        var note = Ui.Small("Добавить или изменить поездку можно в боте: /trip.");
        if (r.Trips is not { Count: > 0 } all) return Ui.Column(6, Ui.Text("Поездок нет."), note);
        return Ui.Narrow(Ui.Column(12, [.. all.Select(t => Ui.Card(Ui.Column(4, Ui.Title(t.Title), Ui.Text(Dates(t)),
            string.CompareOrdinal(t.Start, r.Today) <= 0 && string.CompareOrdinal(r.Today, t.End) <= 0 ? Ui.Text("🧳 Сейчас в поездке") : null))), note]));
    }

    private static string Dates(Trip t)
    {
        static string D(string iso) => DateOnly.TryParse(iso, CultureInfo.InvariantCulture, out var d) ? d.ToString("dd.MM.yyyy", CultureInfo.InvariantCulture) : iso;
        return t.Start == t.End ? D(t.Start) : $"{D(t.Start)} – {D(t.End)}";
    }
}
