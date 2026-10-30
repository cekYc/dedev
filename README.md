# Dedev

Geliştiricilerin aynı proje üzerinde **canlı** çalışabilmesi için, Windows sistem
tepsisinde duran **eşler arası (P2P)** paylaşım uygulaması ve onun VS Code eklentisi.
Sunucu yok: paylaşan kişinin bilgisayarı oturumu yönetir, diğerleri tek seferlik kodla
doğrudan ona bağlanır. Bütün bir proje klasörü (ya da tek bir dosya) paylaşılabilir.

- **Tek seferlik kod.** Uygulamayı açınca kodun hazırdır (ör. `K7QM-2XPA`). Kodu
  paylaşabilmek için birlikte çalışacağınız proje klasörünü seçersin. Kod yalnızca o
  oturum için geçerlidir; her paylaşımda yeni kod üretilir.
- **Kodla katılma.** Arkadaşının kodunu girersin, klasörün bilgisayarında nereye
  aktarılacağını seçersin. Önce bütün klasör sıkıştırılmış tek bir paket (tar.gz) olarak
  hızlıca iner, ardından canlı izlemeye geçilir.
- **Kaydettiğin anda herkese gider.** Biri bir dosyayı kaydettiğinde diğer herkesin
  dosyası güncellenir. Yeni dosya ve klasörler, yeniden adlandırmalar ve silmeler de
  aktarılır. Aynı oturuma istediğin kadar kişi katılabilir.
- **Gereksiz dosyalar gitmez.** `.gitignore` kuralları okunur; `node_modules/`, `venv/`,
  `__pycache__/`, `.git/`, `target/`, `dist/` gibi klasörler hiç paylaşılmaz. Ek kurallar
  için `.dedevignore` (aynı söz dizimi; `!dist/` gibi geri alma da yapılabilir).
- **Kaydedilmemiş çalışman korunur.** Sen `hesap.py` üzerinde çalışıp henüz kaydetmemişken
  Melih kaydederse, senin dosyana dokunulmaz. Onun sürümü bir **yan dosyaya**
  (`hesap_melih.py`) yazılır. Sen çalışmaya devam edersin; **kaydettiğinde ikisi
  birleştirilir** (3 yönlü birleştirme), yan dosya silinir ve birleşmiş sürüm herkese
  gönderilir. Yan dosyalar varsayılan olarak proje dışında, `.dedev/gelen/` altında tutulur;
  böylece derleyici, linter ve test araçları aynı kodun iki kopyasını görmez.
- **Çakışmalar.** İkiniz aynı satırı farklı değiştirdiyseniz dosyana git tarzı işaretler
  yazılır ve VS Code eklentisi yüklüyse VS Code'un üç bölmeli **birleştirme ekranı**
  kendiliğinden açılır. Çözüp kaydedene kadar çakışmalı içerik kimseye gönderilmez.
- **Tek tıkla geri alma.** Her otomatik birleştirmeden önce dosyanın senin hâli
  `.dedev/history/` altına kopyalanır. *Birleştirmeyi geri al* ile önceki hâline dönülür.
- **Güvenli silme.** Biri bir dosyayı sildiğinde, o dosyada sende kaydedilmemiş değişiklik
  varsa dosya silinmez; *"Melih bu dosyayı sildi, kendi kopyanı korumak istiyor musun?"*
  diye sorulur.
- **VS Code içinde görünür.** Kim hangi dosyada, hangi satırlarda çalışıyor; değişen satırlar
  parlar, dosyanın üstünde bekleyen sürüm için bir çubuk çıkar (bkz. [VS Code eklentisi](#vs-code-eklentisi)).
- **Şifreli bağlantı.** Kodun kendisi ağda hiç dolaşmaz. İki taraf da kodu bildiğini
  kanıtlar (HMAC), ardından tüm trafik AES-256-GCM ile şifrelenir.

## Kurulum

### Hazır `Dedev.exe` ve VS Code eklentisi

GitHub Actions her push'ta Windows için tek dosyalık `Dedev.exe` ve VS Code eklentisini
derler: depoda **Actions → CI → son çalıştırma → Artifacts → `Dedev-windows`** ve
**`Dedev-vscode`**. `Dedev.exe`'yi indirip çalıştırman yeterli. İmzasız olduğu için ilk
açılışta SmartScreen uyarısı çıkabilir: *Ek bilgi → Yine de çalıştır*. Bazı antivirüsler
PyInstaller ile paketlenmiş programları yanlışlıkla işaretleyebilir; bu durumda kaynak koddan
çalıştırabilirsin. Eklentiyi VS Code'da *Extensions → … → Install from VSIX…* ile kur.

Kendin derlemek için (Python 3.9+ kurulu olmalı):

```bat
build_windows.bat
```

Çıktı: `dist\Dedev.exe` ve `dist\dedev-vscode-<sürüm>.vsix`.

### Kaynak koddan çalıştırma

```bat
python -m pip install -r requirements.txt
pythonw run_dedev.py
python tools\build_vsix.py --kur
```

Son komut VS Code eklentisini paketleyip `code --install-extension` ile kurar (Node.js
gerekmez). Cursor gibi türevler için `--code cursor`.

## Kullanım

1. **Paylaşan:** Tepsideki simgeye tıkla → *Klasör seç ve paylaş…* → proje klasörünü seç
   (tek bir dosya için *Tek dosya paylaş…*). Kod panoya kopyalanır; arkadaşlarına gönder.
   VS Code'da: durum çubuğundaki **Dedev**'e tıkla → *Bu klasörü paylaş* (ya da gezginde
   klasöre sağ tık → *Dedev: Bu klasörü paylaş*).
2. **Katılan:** *Koda katıl* alanına kodu yaz → *Katıl* → klasörün bilgisayarında nereye
   aktarılacağını seç. VS Code'da: *Dedev: Koda katıl…*
3. Herkes projeyi kendi düzenleyicisinde (VS Code, PyCharm, Notepad++…) açıp çalışır. Her
   kayıt diğerlerine gider.

Pencereyi kapatınca uygulama tepside çalışmaya devam eder. Sağ tık menüsünde
paylaşım, katılım, ayarlar, *Windows ile başlat* ve *Çıkış* bulunur. Simgenin rengi
durumu gösterir: yeşil senkron, turuncu bekleyen yan dosya, kırmızı çakışma.

### Gelen değişiklikler nasıl uygulanır?

Bir dosya senkronizasyon aracı, düzenleyicideki kaydedilmemiş metni kendiliğinden göremez.
VS Code eklentisi yüklüyse bunu VS Code'un kendisinden **kesin olarak** öğrenir. Diğer
düzenleyiciler için üç seçenek var (pencerede ve tepsi menüsünde):

| Seçenek | Davranış |
|---|---|
| **Otomatik** (varsayılan) | Dosya kaydedilmemiş değişiklik içeriyorsa gelen sürüm yan dosyaya yazılır, kaydedince birleştirilir. Aksi halde dosya doğrudan güncellenir ve düzenleyici dosyayı yeniden yükler. VS Code eklentisi yoksa düzenleyicinin pencere başlığına bakılır. |
| **Her zaman yan dosya** | Gelen sürüm her zaman yan dosyaya yazılır. Dosyan sen kaydedene kadar (değişiklik yapmadan Ctrl+S yapsan bile) değişmez. |
| **Her zaman doğrudan** | Gelen sürüm hemen dosyana yazılır. |

Pencere başlığından tahmin şu düzenleyicilerde çalışır: VS Code ve türevleri (Cursor,
VSCodium, Windsurf), Notepad++, Sublime Text ve gVim. JetBrains IDE'leri (PyCharm vb.) ve
Not Defteri başlıkta bunu göstermediği için, dosya bu programlarda açıksa güvenli tarafta
kalınır ve yan dosya kullanılır.

Bir güvenlik ağı daha var: Dosyan doğrudan güncellendiği sırada düzenleyicide
kaydedilmemiş değişikliğin varsa ve düzenleyici sorduğunda kendi sürümünü yazarsan
("Overwrite"), Dedev bunu fark eder. Senin değişikliklerini diğerlerininkiyle
birleştirir, böylece kimsenin kaydı kaybolmaz.

### Yan dosyalar

| Mod | Nereye yazılır |
|---|---|
| **Gölge** (varsayılan) | `.dedev/gelen/hesap_melih.py`: proje ağacının dışında. VS Code eklentisi bunu tek tıkla yan yana fark ekranında açar. |
| **Görünür** | Dosyanın yanına: `hesap_melih.py` (Dedev 1.x davranışı). |

Yan dosyalar yalnızca bilgi amaçlıdır: Üzerlerinde yapılan değişiklikler gönderilmez,
birleştirmeden sonra silinirler. Ayar pencerede ve tepsi menüsündedir.

### `.dedev` klasörü

Paylaşılan klasörün içinde Dedev'in yerel verileri durur ve hiçbir zaman paylaşılmaz
(içindeki `.gitignore` sayesinde git de görmez):

- `.dedev/gelen/`: gölge yan dosyalar
- `.dedev/history/<dosya>/`: birleştirmeden, katılırken üzerine yazmadan ve yok saymadan önce
  alınan kopyalar (her dosya için son 20 kopya)
- `.dedev/merge/`: çakışma sırasında birleştirme ekranının üç girdisi (ortak, senin, gelen)

## VS Code eklentisi

Dedev uygulaması VS Code için yerel bir köprü açar (yalnızca bu bilgisayardan, rastgele bir
belirteçle). `vscode/` klasöründeki eklenti buna bağlanır ve şunları gösterir:

- **Durum çubuğu:** `Dedev: SRAY-R9YB (2 Kişi)`; biri kaydederken dönen simgeyle
  *"Melih hesap.py dosyasını kaydetti…"*.
- **Dosya ağacı:** Melih'in açık tuttuğu dosyada **M** rozeti, bekleyen sürümde turuncu **⇄**,
  çakışmada kırmızı **!**.
- **Editör:** Değişen satırlar 1,5 saniye parlar, sağlarında silik
  `// melih az önce güncelledi (11:58)` notu kalır; diğerlerinin çalıştığı satırlar kenar
  çubuğunda renkli şeritle işaretlenir.
- **Dosya üstü çubuk:** `⚡ Melih yeni bir sürüm kaydetti (hesap_melih.py hazır). Kaydettiğinde
  otomatik birleştirilecek.` ve altında *Farkları Yan Yana Gör*, *Kaydetmeden Şimdi Birleştir*,
  *Melih'in Sürümünü Yoksay*.
- Çakışmada **birleştirme ekranı**, birleştirmeden sonra **Birleştirmeyi Geri Al**, silinen
  dosyalarda **Kopyamı Koru / Sil**.

Ayrıntılar ve ayarlar: [vscode/README.md](vscode/README.md).

## Ağ

- **Aynı yerel ağ:** Sadece kod yeterli. Katılan taraf oturumu UDP yayınıyla
  (port 47777) bulur, ardından TCP ile bağlanır (47800 ve sonrası).
- **Farklı ağlar:** Paylaşınca (ve *Kodu kopyala*'ya basınca) etkinlik kaydında
  `KOD@ip:port` biçiminde bir davet görünür, ör. `K7QM-2XPA@192.168.1.20:47800`.
  Katılan kişi bunu kod alanına yazar. İnternet üzerinden çalışmak için iki bilgisayarın
  birbirine ulaşabilmesi gerekir. En kolayı Tailscale, ZeroTier veya Radmin VPN gibi bir
  sanal ağdır; ya da paylaşanın modeminde port yönlendirmesi yapılır.
- **Güvenlik duvarı:** İlk paylaşımda Windows "erişime izin ver" diye sorar.
  *Özel ağlar* için izin verin. Ağınız *Ortak* olarak işaretliyse ya onu da işaretleyin
  ya da ağı *Özel* yapın.
- **VS Code köprüsü:** Yalnızca `127.0.0.1` üzerinde dinler (47870 ve dolu ise rastgele
  port). Port ve belirteç `%APPDATA%\Dedev\bridge.json` dosyasındadır.
- Hatalı kodla art arda bağlanmaya çalışan adresler bir dakika engellenir.

## Konsol modu

Tepsi arayüzü olmadan (Linux/macOS'ta da) kullanılabilir:

```bash
python -m dedev paylas proje/ --ad eray                     # bütün klasör
python -m dedev paylas a.py --ad eray                       # tek dosya
python -m dedev katil K7QM-2XPA --ad melih                  # bu klasöre, aynı adla
python -m dedev katil K7QM-2XPA@192.168.1.20:47800 ~/kod/proje --politika side --yan gorunur
```

Konsol modunda biri, sende kaydedilmemiş olabilecek bir dosyayı silerse kopyan korunur.
Aynı bilgisayarda iki kopya denemek için `--profil` ile ayrı ayar klasörü verilebilir:
`python run_dedev.py --profil ikinci` (VS Code'da da `dedev.profile` ayarı).

Ayarlar, günlük dosyası ve köprü bilgisi `%APPDATA%\Dedev\` klasöründedir (`config.json`,
`dedev.log`, `bridge.json`).

## Sınırlamalar

- Oturum, paylaşan kişinin uygulaması açık olduğu sürece yaşar. Paylaşan çıkarsa oturum
  herkes için biter; dosyalar herkesin bilgisayarında kalır.
- Bir klasörde en fazla 20.000 dosya ve toplam 256 MB; tek dosya en fazla 10 MB (daha büyükleri
  atlanır ve kayıtta belirtilir). Tek dosya paylaşımında yalnızca metin dosyaları; klasörde ikili
  dosyalar (resim vb.) da aktarılır ama birleştirilemez: ikiniz de değiştirdiyseniz kaydeden
  kişinin sürümü geçer, diğeri `.dedev/history` içinde kalır.
- Birleştirme satır bazlıdır: Aynı satırın farklı değiştirilmesi çakışma sayılır.
  Farklı (komşu olsalar bile) satırlardaki değişiklikler otomatik birleştirilir.
- Her işletim sisteminde geçerli olmayan adlar (`aux.c`, `a:b.txt`, sonu nokta ile bitenler)
  paylaşılmaz; sembolik bağlantıların içine girilmez.
- Farklı ağlar arasında NAT delme (STUN / UDP hole punching) henüz yok; davetle
  (`KOD@ip:port`) ve sanal ağ ya da port yönlendirmeyle bağlanılır.
- Dedev 2 ile 1.x sürümleri birbirine bağlanamaz (protokol sürümü 2).

## Geliştirme

```bash
python -m pip install -r requirements.txt pytest
python -m pytest
node --test vscode/test/unit.test.js
DEDEV_PYTHON=python node vscode/test/integration/run.js   # gerçek VS Code içinde uçtan uca
```

| Dosya | Görev |
|---|---|
| `dedev/merge.py` | 3 yönlü satır birleştirme, çakışma işaretleri, değişen satırlar |
| `dedev/sync.py` | Dosyaların oturumla senkronu: yan dosyalar, kaydedince birleştirme, klasör tarama, silme ve yeniden adlandırma |
| `dedev/host.py` | Paylaşan taraf: her yolun kayıtlarını sürüm sırasına koyar, herkese dağıtır, başlangıç paketini gönderir |
| `dedev/workspace.py` | Klasör tarama, taşınabilir yol denetimi, başlangıç paketi (tar.gz) |
| `dedev/ignore.py` | `.gitignore` / `.dedevignore` kuralları |
| `dedev/history.py` | `.dedev/history` yerel zaman makinesi |
| `dedev/bridge.py` | VS Code eklentisi için yerel köprü (127.0.0.1, belirteçli) |
| `dedev/protocol.py` | Kodla karşılıklı doğrulama, AES-GCM şifreli mesajlaşma |
| `dedev/discovery.py` | Yerel ağda kodla oturum bulma (UDP yayını) |
| `dedev/editors.py` | Pencere başlığından kaydedilmemiş değişiklik tahmini (eklenti yoksa) |
| `dedev/engine.py` | Oturumları arka planda (asyncio) çalıştıran motor |
| `dedev/app.py`, `dedev/tray.py` | Tkinter penceresi ve sistem tepsisi simgesi |
| `dedev/cli.py` | Konsol modu |
| `vscode/` | VS Code eklentisi (durum çubuğu, rozetler, satır efektleri, CodeLens, birleştirme ekranı) |
| `tools/build_vsix.py` | Eklentiyi Node.js olmadan `.vsix` olarak paketler |
