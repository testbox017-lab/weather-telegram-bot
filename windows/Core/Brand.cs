namespace BotApp.Core;

/// <summary>Своё у приложения «Погода»: имена, бот, виды сообщений. Всё, что в папках Shared, одинаково во всех
/// приложениях ботов и берёт отличия отсюда.</summary>
public static class Brand
{
    public const string Title = "Погода";

    /// <summary>Имя .exe (AssemblyName в App.csproj).</summary>
    public const string Exe = "Weather";

    /// <summary>packId установщика. После первого выпуска не менять: иначе встанет вторая копия.</summary>
    public const string PackId = "Lab.Weather";

    /// <summary>Папка настроек в %APPDATA%, имя автозапуска и единственного экземпляра.</summary>
    public const string DataName = "LabWeather";

    /// <summary>Протокол приложения: нажатие на уведомление открывает его экран.</summary>
    public const string Scheme = "weatherpc";

    public const string Repo = "https://github.com/testbox017-lab/weather-telegram-bot";

    /// <summary>Схема ссылки подключения из бота: weatherbot://link?t=…</summary>
    public const string LinkScheme = "weatherbot";

    /// <summary>Команда боту, которая даёт ссылку, и что она разрешает.</summary>
    public const string AddCommand = "/app add ПК";
    public const string AddNote = "Чтобы менять с ПК места, предупреждения и рассылки, отправьте потом /app full ПК. Команды — в личном чате с ботом.";

    /// <summary>В ссылке есть и адрес Tailscale, а не только Funnel.</summary>
    public static readonly bool HasTailscale = true;

    /// <summary>У бота два уровня доступа: только просмотр (/app add) и изменения (/app full).</summary>
    public static readonly bool HasLevels = true;

    /// <summary>Сколько секунд /events ждёт новое сообщение; 0 — спрашивать раз в 30 с.</summary>
    public static readonly int LongPoll = 0;

    /// <summary>Добавка ко всем запросам (язык ответов), например "lang=ru".</summary>
    public static readonly string Query = "";

    public static readonly Cat[] Cats =
    [
        new("alert", "⚠️", "Предупреждения", Alarm: true),
        new("sub", "🔔", "Рассылки"),
        new("trip", "🧳", "Поездки"),
        new("report", "📊", "Отчёты"),
        new("backup", "💾", "Бэкап"),
        new("action", "📱", "Изменения из приложений"),
        new("test", "🧪", "Проверка"),
    ];

    public const string AlarmNote = "Это предупреждения о погоде: заморозок, гроза, порывы ветра и другие. С 23 до 7 они приходят без звука и гаснут сами.";
}
