using System.IO;
using System.Windows;
using System.Windows.Controls;
using BotApp.Core;
using BotApp.Tests;
using BotApp.Win;
using static BotApp.Shots.Harness;

namespace BotApp.Shots;

/// <summary>Выдуманные данные «Погоды» и проверки её экранов.</summary>
internal static class Own
{
    private static readonly double Now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
    private static readonly Place Home = new("Бахмач", 51.18, 32.83), Point = new("Точка 48.76, 36.96", 48.76, 36.96), Long = new("Белгород-Днестровский, Одесская область, Украина", 46.19, 30.35), Kyiv = new("Киев, Украина", 50.45, 30.52), Lviv = new("Львов, Украина", 49.84, 24.03);
    private static readonly List<Place> Mine = [Home, new("Дача", 51.05, 31.89), Point, Long];

    public static readonly List<BotEvent> Notes =
    [
        new(1, Now - 90000, false, "🔔 Бахмач: погода на сегодня", "Днём +4°, ночью -1°, дождь после 15:00, ветер до 9 м/с", "sub", Open: Home.Pack()),
        new(2, Now - 9000, false, "🧳 Завтра поездка: Львов", "26.12.2026 – 28.12.2026\nДнём +2°, снег", "trip"),
        new(3, Now - 4500, false, "📱 Из приложения: место «Дача» добавлено", "", "action"),
        new(4, Now - 60, false, "⚠️ Бахмач: порывы ветра до 19 м/с", "Завтра с 14:00 до 20:00", "alert", Open: Home.Pack()),
    ];

    private static byte[] File(string name) => System.IO.File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "pics", name));

    public static byte[]? Image(string request) => null;   // графики приходят внутри JSON

    private const string TodayText = "<b>📍 Бахмач</b>\n\n🌧 <b>Сейчас +3°</b>, ощущается как -1°\nВетер 6 м/с, порывы до 13 м/с, СЗ\nВлажность 87 %\n\n<b>Сегодня</b>\n🌅 Утро: +1°, облачно\n🌤 День: +4°, дождь 1,2 мм\n🌙 Ночь: -1°, ясно\n\n<i>Источник: Open-Meteo</i>";
    private const string WeekText = "<b>📍 Бахмач, 7 дней</b>\n\nЧт 24.12: +6° / +2°, 🌧 1,2 мм\nПт 25.12: +6° / 0°, ☁️\nСб 26.12: +4° / -1°, 🌤\nВс 27.12: +4° / +1°, 🌧 3,4 мм\nПн 28.12: +7° / +4°, 🌧 2,1 мм\nВт 29.12: +8° / +6°, 🌧 5 мм\nСр 30.12: +9° / +5°, ☁️";
    private const string TableText = "<b>📍 Бахмач, 3 дня</b>\n<pre>Время   t°  Осадки  Ветер\n24.12\n 06:00  +1      0 %   4 м/с\n 09:00  +2     10 %   5 м/с\n 12:00  +4     45 %   6 м/с\n 15:00  +4     80 %   8 м/с\n 18:00  +2     60 %   7 м/с\n 21:00   0     20 %   5 м/с</pre>";

    private static AlertKind[] Kinds(params int[] on) =>
        new[] { ("frost", "🥶 Заморозок"), ("storm", "⛈ Гроза"), ("wind", "💨 Порывы ветра"), ("snow", "❄️ Снегопад"), ("heat", "🥵 Жара"), ("rain", "🌧 Сильный дождь") }
            .Select((k, i) => new AlertKind(k.Item1, k.Item2, on.Contains(i))).ToArray();

    public static object? Answer(string request, string path) => path switch
    {
        _ when request.StartsWith("POST") => new Done("Готово: изменение сохранено."),
        "/places" => new PlacesResp(Mine, [Home, Kyiv, Long with { Lat = 46.2 }], Home),
        "/weather" => new WeatherResp(request.Contains("days=7") ? WeekText : TodayText, [File(request.Contains("days=7") ? "daily.png" : "hourly.png")]),
        "/table" => new WeatherResp(TableText),
        "/search" => new PlacesResp([Lviv, new("Львов, Одесская область, Украина", 46.9, 30.1)]),
        "/alerts" => new AlertsResp([new(1, "Бахмач", 51.18, 32.83, [.. Kinds(0, 1, 2)]), new(2, "Дача", 51.05, 31.89, [.. Kinds()])]),
        "/subs" => new SubsResp([new(1, "Бахмач", "ежедневно в 08:00", false, null, DateTimeOffset.UtcNow.AddHours(9).ToString("o")),
            new(2, "Дача", "по пятницам в 18:00", true, "ниже -5°", DateTimeOffset.UtcNow.AddDays(1).ToString("o"))]),
        "/trips" => new TripsResp([new(1, "Львов", "2026-12-26", "2026-12-28"), new(2, "Одесса", "2026-12-23", "2026-12-25")], "2026-12-24"),
        _ => null,
    };

    public static void Light(Shell shell, FakeBot bot, MainWindow w)
    {
        w.Go("weather");
        Wait(w);
        if (!Shows(w, "Мои места") || !Shows(w, "Недавние")) Failed.Add("Нет списка мест");
        if (All<ListBoxItem>(w).Count(i => i.Tag is Place p && p.Name == Long.Name) != 1) Failed.Add("Место повторяется в «Недавних»");
        ShotTall(w, "weather-tall");
        var was = w.Width;
        w.Width = 1500;
        Shot(w, "weather-wide");
        w.Width = was;
        Click(w, "Неделя");
        Shot(w, "weather-week");
        Click(w, "Таблица на 3 дня");
        Shot(w, "weather-table");
        Click(w, "Сегодня");
        Wait(w);
        Modal(w, "✏️ Переименовать",
            [d => { Find<TextBox>(d)!.Text = "Дом"; Shot(d, "rename", wait: false); Click(d, "Дальше"); }, .. Yes("rename-ask")]);
        Sent(bot, "POST /places/rename");
        if (!bot.LastBody.Contains("\"new_name\":\"Дом\"")) Failed.Add("Переименование: " + bot.LastBody);
        Modal(w, "🔔 Рассылка…",
            [d => { Shot(d, "sub-new", wait: false); Click(d, "Дальше"); }, .. Yes("sub-ask")]);
        Sent(bot, "POST /subs");
        Modal(w, "🔎 Найти город",
            d => { Find<TextBox>(d)!.Text = "Львов"; Click(d, "Найти"); },
            d => { Shot(d, "search", wait: false); Click(d, "Львов, Украина"); });
        Wait(w);
        if (Button(w, "⭐ В «Мои места»") == null) Failed.Add("Найденный город не открылся");
        Shot(w, "weather-found");
        if (All<ListBoxItem>(w).Any(i => i is { IsSelected: true, Tag: Place })) Failed.Add("После поиска выделено другое место");

        w.Go("alerts");
        Wait(w);
        Modal(w, "❄️ Снегопад", Yes("alert-ask"));
        Sent(bot, "POST /alerts/toggle");
        if (!bot.LastBody.Contains("\"kind\":\"snow\"")) Failed.Add("Вид предупреждения: " + bot.LastBody);

        w.Go("subs");
        Wait(w);
        Modal(w, "🗑 Отключить", Yes(danger: true));
        Sent(bot, "POST /subs/delete");
    }

    public static void Dark(Shell shell, FakeBot bot, MainWindow w) { }

    public static void ReadOnly(Shell shell, FakeBot bot, MainWindow w)
    {
        w.Go("weather");
        Shot(w, "weather-readonly");
        if (Button(w, "🔔 Рассылка…") != null) Failed.Add("Рассылку можно создать без права");
        w.Go("alerts");
        Shot(w, "alerts-readonly");
        w.Go("subs");
        Wait(w);
        if (Button(w, "🗑 Отключить") != null) Failed.Add("Рассылку можно отключить без права");
    }
}
