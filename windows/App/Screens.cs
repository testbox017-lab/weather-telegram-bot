using System.Windows;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Разделы «Погоды». MainWindow сам добавляет «Сообщения» и «Настройки».</summary>
public static class Screens
{
    public static readonly Section[] Sections =
    [
        new("weather", "🌤 Погода"),
        new("alerts", "⚠️ Предупреждения"),
        new("subs", "🔔 Рассылки"),
        new("trips", "🧳 Поездки"),
    ];

    /// <param name="arg">Место, погоду которого открыть (Place.Pack).</param>
    public static UIElement Open(string section, Shell shell, BotApi api, string arg) => section switch
    {
        "alerts" => new AlertsPage(shell, api),
        "subs" => new SubsPage(shell, api),
        "trips" => new TripsPage(api),
        _ => new WeatherPage(shell, api, Place.Unpack(arg)),
    };

    /// <summary>Куда ведёт сообщение бота: к погоде места, о котором оно.</summary>
    public static (string Section, string Arg) For(Note n) =>
        Place.Unpack(n.Open) != null ? ("weather", n.Open) : n.Cat == "trip" ? ("trips", "") : ("notes", "");

    /// <summary>Для значка в трее: у погоды того, что «идёт прямо сейчас», нет.</summary>
    public static Task<string?> Alarm(BotApi api) => Task.FromResult<string?>(null);
}
