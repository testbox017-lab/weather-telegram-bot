using System.Globalization;

namespace BotApp.Core;

// Ответы API бота «Погода» (api.py, /api/v1/…)

public record Place(string Name = "", double Lat = 0, double Lon = 0)
{
    /// <summary>Одно и то же место: имя у него могли поменять.</summary>
    public string Id => string.Create(CultureInfo.InvariantCulture, $"{Lat:0.####};{Lon:0.####}");

    /// <summary>То же место, найденное ещё раз: имя совпало, координаты разошлись меньше чем на 0,1°.</summary>
    public bool Same(Place p) => Id == p.Id || Name == p.Name && Math.Abs(Lat - p.Lat) < 0.1 && Math.Abs(Lon - p.Lon) < 0.1;

    /// <summary>«Бахмач, Черниговская область, Украина» → «Бахмач» и остальное; «Точка 48.76, 36.96» не делится.</summary>
    public (string Town, string Region) Split()
    {
        var i = Name.IndexOf(", ", StringComparison.Ordinal);
        return i > 0 && i + 2 < Name.Length && char.IsLetter(Name[i + 2]) ? (Name[..i], Name[(i + 2)..]) : (Name, "");
    }

    /// <summary>Записать и прочитать одной строкой: «51.18;32.83;Бахмач» (так место приходит и в сообщении бота).</summary>
    public string Pack() => $"{Id};{Name}";

    public static Place? Unpack(string? s)
    {
        var p = (s ?? "").Split(';', 3);
        return p.Length == 3 && double.TryParse(p[0], CultureInfo.InvariantCulture, out var lat) && double.TryParse(p[1], CultureInfo.InvariantCulture, out var lon)
            ? new(p[2], lat, lon) : null;
    }
}

public record PlacesResp(List<Place>? Places = null, List<Place>? Recent = null, Place? Last = null);

/// <summary>Погода как в Telegram: текст и графики. Charts — картинки .png.</summary>
public record WeatherResp(string Text = "", List<byte[]>? Charts = null);

public record AlertKind(string Code = "", string Label = "", bool On = false);

/// <summary>Предупреждения одного места.</summary>
public record PlaceAlerts(long Id = 0, string Name = "", double Lat = 0, double Lon = 0, List<AlertKind>? Kinds = null);

public record AlertsResp(List<PlaceAlerts>? Alerts = null);

public record Sub(long Id = 0, string Name = "", string Schedule = "", bool Short = false, string? Condition = null, string? Next = null);

public record SubsResp(List<Sub>? Subs = null);

public record Trip(long Id = 0, string Title = "", string Start = "", string End = "");

public record TripsResp(List<Trip>? Trips = null, string Today = "");

/// <summary>Ответ на изменение: что сделано — словами бота.</summary>
public record Done(string Message = "");

public partial class BotApi
{
    private static string At(Place p) => string.Create(CultureInfo.InvariantCulture, $"lat={p.Lat}&lon={p.Lon}");

    private static Dictionary<string, object?> Body(Place p, params (string Key, object? Value)[] more)
    {
        var b = new Dictionary<string, object?> { ["name"] = p.Name, ["lat"] = p.Lat, ["lon"] = p.Lon };
        foreach (var (k, v) in more) b[k] = v;
        return b;
    }

    public Task<PlacesResp> Places(CancellationToken ct = default) => Get<PlacesResp>("/places", ct: ct);

    /// <param name="days">1 — сегодня, 7 — неделя, 3 — таблица.</param>
    public Task<WeatherResp> Weather(Place p, int days, CancellationToken ct = default) =>
        Get<WeatherResp>(days == 3 ? "/table?" + At(p) : $"/weather?{At(p)}&days={days}", wait: WaitLong, ct: ct);

    public Task<PlacesResp> Search(string q, CancellationToken ct = default) => Get<PlacesResp>("/search?q=" + E(q), keep: false, ct: ct);
    public Task<AlertsResp> Alerts(CancellationToken ct = default) => Get<AlertsResp>("/alerts", ct: ct);
    public Task<SubsResp> Subs(CancellationToken ct = default) => Get<SubsResp>("/subs", ct: ct);
    public Task<TripsResp> Trips(CancellationToken ct = default) => Get<TripsResp>("/trips", ct: ct);

    private async Task<string> Change(string path, object body) => (await Post<Done>(path, body).ConfigureAwait(false)).Message;

    public Task<string> AddPlace(Place p) => Change("/places", Body(p));
    public Task<string> RenamePlace(Place p, string name) => Change("/places/rename", Body(p, ("new_name", name)));
    public Task<string> DeletePlace(Place p) => Change("/places/delete", Body(p));
    public Task<string> AddAlerts(Place p) => Change("/alerts", Body(p));
    public Task<string> ToggleAlert(long id, string kind) => Change("/alerts/toggle", new { id, kind });
    public Task<string> DeleteAlerts(long id) => Change("/alerts/delete", new { id });
    public Task<string> AddSub(Place p, string schedule, bool brief, string condition) =>
        Change("/subs", Body(p, ("schedule", schedule), ("short", brief), ("condition", condition)));
    public Task<string> ToggleShort(long id) => Change("/subs/short", new { id });
    public Task<string> DeleteSub(long id) => Change("/subs/delete", new { id });

    private static partial string? ExplainOwn(int code, string err) => err switch
    {
        "read only" => "Этому ПК разрешён только просмотр. Чтобы менять, отправьте боту /app full ПК (имя — то, под которым ПК подключён).",
        "funnel disabled" => "Доступ через интернет (Funnel) в боте выключен: на сервере не задан API_FUNNEL_URL.",
        "limit" => "Достигнут предел: сначала удалите лишнее.",
        "name taken" => "Так уже называется другое место.",
        "bad name" => "Название пустое или длиннее 40 знаков.",
        "bad schedule" => "Не понял расписание. Примеры: 08:00, 7:30 и 19:00, по будням 07:30, каждые 3 ч.",
        "bad condition" => "Не понял условие. Примеры: дождь, снег, мороз, ниже -5, выше 25.",
        "not found" when code == 404 => "Этого уже нет: обновите экран (F5).",
        "timezone unavailable" => "Не удалось узнать часовой пояс места, попробуйте чуть позже.",
        "internal error" => "Бот не смог получить данные: возможно, сервис погоды сейчас не отвечает. Попробуйте через минуту.",
        _ => null,
    };
}
