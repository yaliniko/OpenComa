using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

// Host'taki geçici aracı. Adım 3'te yerini Rust servisi alacak.
// VM yalnızca messages ve tools gönderir; adres, model, anahtar ve limitler buradadır.
public class Gecit
{
    public string Adres, Model, Anahtar, Gorev, AjanKodu, LogYolu;
    public double GirisUsd1m, CikisUsd1m, HarcamaLimiti;
    public int CevapToken, AdimLimiti, SureLimitiSn;
    public int[] BeklemeSn = { 5, 15, 30 };

    public int Adim;
    public double Harcama;
    public string Sonuc = "";

    const int EnFazlaBayt = 4 * 1024 * 1024;
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 2 * EnFazlaBayt, RecursionLimit = 64 };
    readonly Stopwatch saat = new Stopwatch();
    HttpClient http;
    bool limitDoldu;

    int KalanMs { get { return (int)Math.Max(0, SureLimitiSn * 1000L - saat.ElapsedMilliseconds); } }

    // Görevin çıkış kodunu döndürür.
    public int Calistir(Guid vm, Guid servis)
    {
        var uri = new Uri(Adres.TrimEnd('/') + "/chat/completions");
        if (uri.Scheme != "https" && !uri.IsLoopback) throw new ArgumentException("Model adresi https olmalı.");

        // Yönlendirme kapalı: anahtar başka bir adrese taşınamaz.
        http = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false }) { Timeout = Timeout.InfiniteTimeSpan };
        saat.Start();
        var dinleyici = HvSoket.Dinle(vm, servis);
        try
        {
            while (KalanMs > 0)
            {
                var baglanti = HvSoket.Kabul(dinleyici, Math.Min(1000, KalanMs));
                if (baglanti == null) continue;
                try
                {
                    if (((HvUcNokta)baglanti.RemoteEndPoint).Vm != vm) throw new IOException("Beklenmeyen VM.");
                    int kod = Isle(uri, baglanti);
                    if (kod >= 0) return limitDoldu ? 7 : kod;
                }
                catch (Exception e) { Yaz("! Mesaj reddedildi: " + e.Message); }
                finally { baglanti.Close(); }
            }
            Yaz("! Süre limiti doldu.");
            return 7;
        }
        finally { dinleyici.Close(); http.Dispose(); }
    }

    // Görev bittiyse çıkış kodunu, sürüyorsa -1 döndürür.
    int Isle(Uri uri, Socket baglanti)
    {
        var mesaj = json.DeserializeObject(HvSoket.SatirOku(baglanti, 15000, EnFazlaBayt)) as Dictionary<string, object>;
        if (mesaj == null) throw new IOException("JSON nesnesi bekleniyordu.");
        switch (Al(mesaj, "tur") as string)
        {
            case "gorev_al":
                Cevapla(baglanti, new { gorev = Gorev, ajan = AjanKodu });
                return -1;
            case "gunluk":
                Yaz(Kisalt(Al(mesaj, "metin") as string, 2000));
                Cevapla(baglanti, new { alindi = true });
                return -1;
            case "model":
                Cevapla(baglanti, ModelCagir(uri, Al(mesaj, "messages") as object[], Al(mesaj, "tools") as object[]));
                return -1;
            case "bitti":
                object kod = Al(mesaj, "kod");
                if (!(kod is int) || Array.IndexOf(new[] { 0, 5, 6, 8 }, (int)kod) < 0) throw new IOException("Geçersiz kod.");
                Sonuc = Temizle(Al(mesaj, "sonuc") as string);
                Cevapla(baglanti, new { alindi = true });
                return (int)kod;
            default:
                throw new IOException("Bilinmeyen mesaj türü.");
        }
    }

    object ModelCagir(Uri uri, object[] mesajlar, object[] araclar)
    {
        if (mesajlar == null || araclar == null) throw new IOException("messages ve tools dizi olmalı.");
        string govde = json.Serialize(new Dictionary<string, object> {
            { "model", Model }, { "messages", mesajlar }, { "tools", araclar },
            { "max_tokens", CevapToken }, { "stream", false }
        });

        // Çağrıdan önce en kötü durumu hesapla ki limit aşılmasın (3 bayt ~ 1 token, bol pay).
        int tahminiGiris = Encoding.UTF8.GetByteCount(govde) / 3;
        if (Adim >= AdimLimiti) return LimitCevabi("adım");
        if (Harcama + Ucret(tahminiGiris, CevapToken) > HarcamaLimiti) return LimitCevabi("harcama");
        Adim++;

        for (int deneme = 0; ; deneme++)
        {
            string hata;
            try
            {
                using (var sure = new CancellationTokenSource(Math.Max(1, KalanMs)))
                using (var istek = new HttpRequestMessage(HttpMethod.Post, uri))
                {
                    istek.Headers.Authorization = new AuthenticationHeaderValue("Bearer", Anahtar);
                    istek.Content = new StringContent(govde, Encoding.UTF8, "application/json");
                    using (var cevap = http.SendAsync(istek, sure.Token).GetAwaiter().GetResult())
                    {
                        string metin = Encoding.UTF8.GetString(cevap.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult());
                        if (cevap.StatusCode == HttpStatusCode.OK) return CevabiIsle(metin, tahminiGiris);
                        int durum = (int)cevap.StatusCode;
                        hata = "Model API hatası " + durum;
                        Yaz("! " + hata + ": " + Kisalt(metin, 300));
                        if (durum != 408 && durum != 429 && durum < 500) return new { tamam = false, kod = 5, hata = hata };
                    }
                }
            }
            catch (OperationCanceledException) { return LimitCevabi("süre"); }
            catch (HttpRequestException e)
            {
                hata = "Model API'sine ulaşılamadı";
                Yaz("! " + hata + ": " + e.GetBaseException().Message);
            }
            if (deneme >= BeklemeSn.Length) return new { tamam = false, kod = 5, hata = hata };
            if (BeklemeSn[deneme] * 1000 >= KalanMs) return LimitCevabi("süre");
            Thread.Sleep(BeklemeSn[deneme] * 1000);
        }
    }

    object CevabiIsle(string metin, int tahminiGiris)
    {
        Dictionary<string, object> secim = null, mesaj = null, kullanim = null;
        try
        {
            var cevap = json.DeserializeObject(metin) as Dictionary<string, object>;
            kullanim = Al(cevap, "usage") as Dictionary<string, object>;
            var secimler = Al(cevap, "choices") as object[];
            if (secimler != null && secimler.Length > 0) secim = secimler[0] as Dictionary<string, object>;
            mesaj = Al(secim, "message") as Dictionary<string, object>;
        }
        catch (ArgumentException) { }

        object giris = Al(kullanim, "prompt_tokens"), cikis = Al(kullanim, "completion_tokens");
        Harcama += Ucret(giris is int ? (int)giris : tahminiGiris, cikis is int ? (int)cikis : CevapToken);
        if (mesaj == null) return new { tamam = false, kod = 5, hata = "Model cevabı anlaşılamadı" };
        return new { tamam = true, icerik = Al(mesaj, "content") as string, araclar = Al(mesaj, "tool_calls") as object[], bitis = Al(secim, "finish_reason") as string };
    }

    object LimitCevabi(string ad)
    {
        limitDoldu = true;
        Yaz("! " + ad + " limiti doldu.");
        return new { tamam = false, kod = 7, hata = ad + " limiti doldu" };
    }

    double Ucret(int giris, int cikis) { return (giris * GirisUsd1m + cikis * CikisUsd1m) / 1e6; }

    static object Al(Dictionary<string, object> sozluk, string ad)
    {
        object deger;
        return sozluk != null && sozluk.TryGetValue(ad, out deger) ? deger : null;
    }

    void Cevapla(Socket baglanti, object cevap) { HvSoket.SatirYaz(baglanti, json.Serialize(cevap)); }

    // VM'den gelen metin terminali yönetemesin diye kontrol karakterleri atılır.
    static string Temizle(string metin)
    {
        var temiz = new StringBuilder();
        foreach (char c in metin ?? "") if (c == '\n' || c == '\t' || !char.IsControl(c)) temiz.Append(c);
        return temiz.ToString();
    }

    static string Kisalt(string metin, int uzunluk)
    {
        metin = Temizle(metin);
        return metin.Length <= uzunluk ? metin : metin.Substring(0, uzunluk) + " ...";
    }

    void Yaz(string satir)
    {
        Console.WriteLine(satir);
        if (LogYolu != null) File.AppendAllText(LogYolu, DateTime.Now.ToString("HH:mm:ss ") + satir + Environment.NewLine, Encoding.UTF8);
    }
}
