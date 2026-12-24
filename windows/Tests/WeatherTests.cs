using BotApp.Core;
using Xunit;

namespace BotApp.Tests;

public class WeatherApiTests
{
    private static readonly Place Bakhmach = new("Бахмач; центр", 51.18, -32.83);

    [Fact]
    public void PlaceNameSplitsAndRepeatsAreFound()
    {
        Assert.Equal(("Бахмач", "Черниговская область, Украина"), new Place("Бахмач, Черниговская область, Украина").Split());
        Assert.Equal(("Точка 48.76, 36.96", ""), new Place("Точка 48.76, 36.96").Split());
        Assert.Equal(("Дача", ""), new Place("Дача").Split());
        var home = new Place("Бахмач", 51.18, 32.83);
        Assert.True(home.Same(new("Бахмач", 51.1833, 32.8299)));
        Assert.True(home.Same(new("Дом", 51.18, 32.83)));
        Assert.False(home.Same(new("Бахмач", 49, 32.83)));
        Assert.False(home.Same(new("Конотоп", 51.2, 32.83)));
    }

    [Fact]
    public void PlacePacksAsInBotMessage()
    {
        Assert.Equal("51.18;-32.83;Бахмач; центр", Bakhmach.Pack());
        Assert.Equal(Bakhmach, Place.Unpack(Bakhmach.Pack()));
        foreach (var bad in new[] { null, "", "51;32", "x;y;z" }) Assert.Null(Place.Unpack(bad));
    }

    [Fact]
    public async Task ReadsWeatherWithCharts()
    {
        using var bot = new FakeBot { Answer = p => p == "GET /weather?lat=51.18&lon=-32.83&days=7" ? (200, """{"text":"<b>x</b>","charts":["iVBORw=="],"updated":"…"}""") : (404, "{}") };
        var r = await bot.Api().Weather(Bakhmach, 7);
        Assert.Equal([0x89, 0x50, 0x4E, 0x47], r.Charts!.Single());
        bot.Answer = p => p.StartsWith("GET /table?") ? (200, """{"text":"<pre>t</pre>"}""") : (404, "{}");
        Assert.Null((await bot.Api().Weather(Bakhmach, 3)).Charts);
    }

    [Fact]
    public async Task SendsChanges()
    {
        using var bot = new FakeBot { Answer = _ => (200, """{"ok":true,"message":"готово"}""") };
        Assert.Equal("готово", await bot.Api().AddSub(Bakhmach, "по будням 07:30", true, "дождь"));
        Assert.Equal("""{"name":"Бахмач; центр","lat":51.18,"lon":-32.83,"schedule":"по будням 07:30","short":true,"condition":"дождь"}""", bot.LastBody);
        await bot.Api().ToggleAlert(5, "frost");
        Assert.Equal("""{"id":5,"kind":"frost"}""", bot.LastBody);
    }

    [Fact]
    public async Task ExplainsErrors()
    {
        using var bot = new FakeBot { Answer = _ => (400, """{"error":"bad schedule"}""") };
        Assert.StartsWith("Не понял расписание", (await Assert.ThrowsAsync<ApiError>(() => bot.Api().ToggleShort(1))).Message);
    }
}
