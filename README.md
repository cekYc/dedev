# Dedev

[![GitHub Release](https://img.shields.io/github/v/release/cekYc/dedev-indir?color=blue&label=Son%20S%C3%BCr%C3%BCm)](https://github.com/cekYc/dedev-indir/releases/latest)
[![Windows İndir](https://img.shields.io/badge/%C4%B0ndir-Dedev.exe-brightgreen?logo=windows)](https://github.com/cekYc/dedev-indir/releases/latest/download/Dedev.exe)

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

## Kurulum ve İndirme

### 📥 Hazır İndir (GitHub Releases)

Herhangi bir derleme veya Python kurulumuna gerek yoktur. En son kararlı sürümü doğrudan **[GitHub Releases](https://github.com/cekYc/dedev-indir/releases/latest)** sayfasından indirebilirsiniz:

| Dosya | Açıklama | Doğrudan İndir |
|---|---|---|
| **Dedev.exe** | Windows masaüstü uygulaması (Tek dosya, taşınabilir) | [⬇️ Dedev.exe İndir](https://github.com/cekYc/dedev-indir/releases/latest/download/Dedev.exe) |
| **Dedev-windows-x64.zip** | Windows arşivi (.zip olarak paketlenmiş) | [⬇️ Dedev-windows-x64.zip İndir](https://github.com/cekYc/dedev-indir/releases/latest/download/Dedev-windows-x64.zip) |
| **dedev-vscode-*.vsix** | VS Code eklenti paketi | [⬇️ Releases Sayfasından İndir](https://github.com/cekYc/dedev-indir/releases/latest) |

> **İpucu (Windows SmartScreen):** Uygulama imzasız olduğu için ilk açılışta SmartScreen uyarısı çıkarsa: *Ek bilgi → Yine de çalıştır* seçeneğine tıklayın.
> 
> **VS Code Eklentisi:** `Dedev.exe` eklentiyi içinde taşır: ilk açılışta VS Code bulunursa kurmayı önerir, pencerenin sağ üstündeki **VS Code eklentisini kur** düğmesi (ya da `Dedev.exe --eklenti-kur`) ile istediğin zaman kurulur. İstersen .vsix dosyasını *Extensions (Ctrl+Shift+X) → sağ üst ... menüsü → Install from VSIX...* ile elle de kurabilirsin.
>
> **Arkadaşlarla Radmin VPN üzerinden adım adım kullanım: [KULLANIM.md](KULLANIM.md)**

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
- **Farklı ağlar:** Paylaşınca (ve *Daveti kopyala*'ya basınca) `KOD@ip:port` biçiminde bir
  davet panoya kopyalanır ve etkinlik kaydında görünür, ör. `K7QM-2XPA@192.168.1.20:47800`.
  Katılan kişi bunu kod alanına yazar. Uzaktaki arkadaşlarla en kolay yol bir sanal ağdır
  (Tailscale, ZeroTier, Radmin VPN, Hamachi): herkes aynı sanal ağa girer, davet bilgisayarın
  sanal ağ adreslerini de kendiliğinden içerir, ör.
  `K7QM-2XPA@192.168.1.20:47800,100.101.102.103:47800`. Katılan taraf hepsini aynı anda
  dener ve ulaşabildiğine bağlanır; adresi elle değiştirmek gerekmez. Sanal ağ adresi
  pencerenin alt satırında görünür. Radmin VPN ve Hamachi yerel ağ gibi davrandığı için
  orada çoğunlukla yalnızca kod da yeter (Dedev oturumu o ağın yayın adresinde de arar).
- **İnternetten katılım (isteğe bağlı):** Pencerede ya da tepsi menüsünde *İnternetten
  katılıma izin ver* açıksa (konsolda `--internet`), paylaşım sürerken Dedev yönlendiriciden
  oturum portunu açmasını ister: önce UPnP-IGD, olmazsa NAT-PMP. Genel adresini STUN ile
  öğrenir (`stun.l.google.com`, `stun.cloudflare.com`). Davet o zaman iki adres taşır:
  `K7QM-2XPA@192.168.1.20:47800,88.12.34.56:47800`. Katılan taraf adresleri sırayla ama
  birbirini beklemeden dener; aynı ağdaki yerel adrese, uzaktaki genel adrese bağlanır.
  Port eşlemesi saatlik kiralanır, paylaşım sürdükçe yenilenir ve paylaşım bitince ya da
  ayar kapatılınca kaldırılır. Pencerenin altındaki satır durumu gösterir.
  - **IPv6:** IPv6'da NAT yoktur, CGNAT da IPv6'yı etkilemez. Bu ayar açıkken Dedev IPv6'da
    da dinler ve bilgisayarın genel IPv6 adreslerini davete ekler
    (`…,[2a00:1d34::17b6]:47800`). Arkadaşının bağlantısında da IPv6 olmalı. Ev modemleri
    dışarıdan gelen IPv6 bağlantılarını çoğunlukla engeller: modem UPnP ile izin vermeyi
    destekliyorsa (IGD v2) Dedev bunu ister ve paylaşım bitince geri alır; desteklemiyorsa
    çalışıp çalışmaması modemin güvenlik duvarı ayarına bağlıdır (alt satırda "modem izin
    veriyorsa çalışır" yazar). İlk seferde bir arkadaşınla deneyin.
  - Yönlendirici UPnP/NAT-PMP'ye izin vermiyorsa elle port yönlendirmesi yap (47800/TCP).
  - İnternet sağlayıcın ikinci bir NAT kullanıyorsa (CGNAT: yönlendiricinin dış adresi bile
    özel bir adres) evde port açmak işe yaramaz; Dedev bunu fark edip söyler. Bu durumda ve
    şirket ağlarında en kolayı Tailscale, ZeroTier veya Radmin VPN gibi bir sanal ağdır.
  - Ayar kapalıyken yönlendiriciye ve STUN sunucularına hiçbir şey gönderilmez.
- **Güvenlik duvarı:** İlk paylaşımda Windows "erişime izin ver" diye sorar.
  *Özel ağlar* için izin verin. Ağınız *Ortak* olarak işaretliyse ya onu da işaretleyin
  ya da ağı *Özel* yapın.
- **VS Code köprüsü:** Yalnızca `127.0.0.1` üzerinde dinler (47870 ve dolu ise rastgele
  port). Port ve belirteç `%APPDATA%\Dedev\bridge.json` dosyasındadır.
- Hatalı kodla art arda bağlanmaya çalışan adresler bir dakika engellenir (IPv6'da adresin
  bütün /64 bloğu, çünkü orada adres değiştirmek kolaydır).

### Uzaktaki arkadaşlarla Radmin VPN üzerinden

Herkes Windows kullanıyorsa en kolay yol budur; hesap açmak gerekmez.

1. **Sen:** radmin-vpn.com adresinden Radmin VPN'i indir, kur ve aç → *Ağ → Yeni ağ oluştur*
   → bir ağ adı (ör. `dedev-eray`) ve şifre yaz.
2. **Her arkadaşın:** Radmin VPN'i kurar → *Ağ → Mevcut ağa katıl* → aynı ağ adı ve şifre.
3. Dedev penceresinin alt satırında `Radmin VPN: 26.x.x.x` görünür.
4. Klasörü paylaş, panoya kopyalanan daveti gönder; arkadaşların *Koda katıl*
   alanına yapıştırır. Windows güvenlik duvarı sorarsa izin verin.

## Konsol modu

Tepsi arayüzü olmadan (Linux/macOS'ta da) kullanılabilir:

```bash
python -m dedev paylas proje/ --ad eray                     # bütün klasör
python -m dedev paylas a.py --ad eray                       # tek dosya
python -m dedev katil K7QM-2XPA --ad melih                  # bu klasöre, aynı adla
python -m dedev katil K7QM-2XPA@192.168.1.20:47800 ~/kod/proje --politika side --yan gorunur
python -m dedev paylas proje/ --internet                    # yönlendiricide portu da aç
```

Konsol modunda biri, sende kaydedilmemiş olabilecek bir dosyayı silerse kopyan korunur.
Aynı bilgisayarda iki kopya denemek için `--profil` ile ayrı ayar klasörü verilebilir:
`python run_dedev.py --profil ikinci` (VS Code'da da `dedev.profile` ayarı).

Ayarlar, günlük dosyası ve köprü bilgisi `%APPDATA%\Dedev\` klasöründedir (`config.json`,
`dedev.log`, `bridge.json`).

## Sınırlamalar

- **Gizli dosyalar:** `.env`, anahtar ve parola dosyaları kendiliğinden dışarıda bırakılmaz.
  `.gitignore` ya da `.dedevignore` içinde değillerse klasörle birlikte paylaşılırlar.
- **Kodu gizli tut:** Şifreleme anahtarları oturum kodundan türetilir. Ağ trafiğini kaydeden biri
  kodu sonradan öğrenirse o kaydı çözebilir; kodu herkese açık yerlerde paylaşma.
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
- Sunucu olmadığı için gerçek NAT delme (iki tarafın da arkasında NAT olduğu UDP hole
  punching) yapılamaz: buluşturacak üçüncü bir taraf yok. Uzaktan katılım için paylaşanın
  portu açılabilmeli (UPnP/NAT-PMP ya da elle), iki tarafta da IPv6 olmalı ya da sanal ağ
  kullanılmalı.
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
| `dedev/nat.py` | İnternetten katılım: UPnP-IGD / NAT-PMP port eşleme, STUN ile genel adres, CGNAT tespiti |
| `dedev/editors.py` | Pencere başlığından kaydedilmemiş değişiklik tahmini (eklenti yoksa) |
| `dedev/engine.py` | Oturumları arka planda (asyncio) çalıştıran motor |
| `dedev/app.py`, `dedev/tray.py` | Tkinter penceresi ve sistem tepsisi simgesi |
| `dedev/cli.py` | Konsol modu |
| `vscode/` | VS Code eklentisi (durum çubuğu, rozetler, satır efektleri, CodeLens, birleştirme ekranı) |
| `tools/build_vsix.py` | Eklentiyi Node.js olmadan `.vsix` olarak paketler |

## Lisans

Dedev [MIT lisansıyla](LICENSE) dağıtılır. `Dedev.exe` içindeki diğer yazılımlar (LGPLv3 lisanslı
pystray dahil) için: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
