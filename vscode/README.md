# Dedev for VS Code

Dedev ile paylaşılan bir proje klasöründe çalışırken neler olduğunu doğrudan
editörün içinde gösterir. Eşitlemeyi Dedev uygulaması (sistem tepsisi) yapar; eklenti ona yerel
bir köprü üzerinden bağlanır, hangi dosyanın açık olduğunu, kaydedilmemiş değişiklik olup
olmadığını ve imlecin hangi satırda olduğunu **kesin olarak** bildirir. Böylece Dedev pencere
başlığından tahmin yürütmek zorunda kalmaz.

## Neler gösterir?

- **Durum çubuğu:** `$(broadcast) Dedev: SRAY-R9YB (2 Kişi)`. Biri kaydettiği anda
  `$(sync~spin) Melih hesap.py dosyasını kaydetti…`; bekleyen sürüm varken turuncu, çakışmada
  kırmızı. Tıklayınca menü açılır: paylaş, koda katıl, kodu kopyala, ayrıl…
- **Dosya ağacı rozetleri:** Melih'in açık tuttuğu dosyanın yanında **M**, sen kaydetmeden önce
  gelen bir sürüm bekliyorsa turuncu **⇄**, çakışmada kırmızı **!**.
- **Satır parlaması ve hayalet metin:** Dosyan karşıdan güncellendiğinde değişen satırlar
  1,5 saniye yumuşakça parlar; sağlarında silik bir not kalır:
  `# melih az önce güncelledi (11:58)` (yorum biçimi dile göre seçilir).
- **Kenar çubuğu şeritleri:** Diğerlerinin o an çalıştığı satırlar satır numaralarının yanında
  kişiye özel renkle işaretlenir.
- **Dosya üstü çubuk (CodeLens):** Sen kaydetmeden Melih kaydettiyse işini bölen bir pencere
  açılmaz; dosyanın en üstünde şu satır belirir:
  `⚡ Melih yeni bir sürüm kaydetti (hesap_melih.py hazır). Kaydettiğinde otomatik birleştirilecek.`
  `[Farkları Yan Yana Gör] [Kaydetmeden Şimdi Birleştir] [Melih'in Sürümünü Yoksay]`
- **Birleştirme ekranı:** Aynı satır iki kişi tarafından farklı değiştirildiyse VS Code'un üç
  bölmeli birleştirme ekranı kendiliğinden açılır.
- **Geri alma:** Otomatik birleştirmeden sonra bildirimde ve dosyanın üstünde
  **Birleştirmeyi Geri Al** çıkar; önceki hâl `.dedev/history` içinden geri yüklenir.
- **Güvenli silme:** Biri, sende kaydedilmemiş değişiklikleri olan bir dosyayı silerse sorulur:
  *Kopyamı Koru* ya da *Sil*.

## Kurulum

1. Dedev uygulamasını (2.0 veya sonrası) çalıştır. VS Code köprüsü ayarlarda varsayılan olarak açıktır.
2. Eklentiyi kur. Depo kökünde:

   ```bash
   python tools/build_vsix.py --kur
   ```

   Bu komut `dist/dedev-vscode-<sürüm>.vsix` dosyasını üretir ve `code --install-extension` ile
   kurar. GitHub Actions'ın ürettiği `Dedev-vscode` yapıtındaki `.vsix` dosyasını da
   *Extensions → … → Install from VSIX…* ile kurabilirsin.
3. VS Code'u yeniden başlat. Durum çubuğunda **Dedev** görünür.

Dedev'i `--profil ikinci` ile çalıştırıyorsan VS Code'da `dedev.profile` ayarını aynı ada getir.

## Ayarlar

| Ayar | Varsayılan | Açıklama |
|---|---|---|
| `dedev.profile` | `""` | Dedev'in `--profil` adı |
| `dedev.notifications` | `true` | Birleştirme, geri alma gibi olaylarda bildirim |
| `dedev.autoOpenMergeEditor` | `true` | Çakışmada birleştirme ekranını kendiliğinden aç |
| `dedev.highlightChanges` | `true` | Değişen satırları parlat |
| `dedev.ghostText` | `true` | Değişen satırın sağına kimin güncellediğini yaz |
| `dedev.showPresence` | `true` | Diğerlerinin çalıştığı satırları kenar çubuğunda göster |
| `dedev.engineCommand` | `""` | *Dedev: Motoru başlat* komutunun çalıştıracağı komut |

## Geliştirme

```bash
node --test test/unit.test.js          # VS Code gerektirmeyen birim testleri
DEDEV_PYTHON=python node test/integration/run.js   # gerçek VS Code + gerçek Dedev motorları
```

Entegrasyon testi ayrı kullanıcı verisi ve eklenti klasörüyle yalıtılmış bir VS Code penceresi
açar, iki Dedev motoru çalıştırır ve yukarıdaki her özelliği uçtan uca dener.
