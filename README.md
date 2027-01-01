# Session Board

Windows Copilot CLI sessions için yerel durum panosu, oturumlar arası inbox ve
Windows Terminal yan paneli.

## Kurulum

PowerShell'de depo klasöründen:

```powershell
python -m pip install -r requirements.txt
.\install.ps1
```

Installer Python bağımlılıklarını, board CLI'yi, statusline'ı, PTY bridge'ini ve
paneli kullanıcı profiline kurar. Mevcut `settings.json`, Copilot talimatları ve
PowerShell profili korunur; gerekli hook'lar ve Session Board wrapper'ı
eksikse eklenir. `config.json` değiştirilmez. Mevcut başka bir custom statusline
varsa installer onu korur.

Yeni bir PowerShell penceresi açın (veya mevcut pencerede bir kez `. $PROFILE`
çalıştırın), çalışma klasörünüze gidin ve `copilot` yazın. Wrapper klasöre ait
en güncel oturumu devam ettirir ve Windows Terminal'de oturuma özel yan paneli
açar. `copilot` normal şekilde çıkınca panel de kapanır.

## Oturumlar arası mesajlaşma ve wake

`python "$HOME\.copilot\board_cli.py" send --target "<alias>" --msg "<mesaj>"`
mesajı alıcının yerel inbox kuyruğuna ekler. Alıcı bridge'i çalışıyorsa named
pipe `\\.\pipe\copilot-<alias>` üzerinden bridge'e wake isteği iletilir. Bridge,
Copilot PTY'si boşaldığında kısa bir prompt'u **Enter ile gönderir**; Copilot'un
`userPromptSubmitted` hook'u okunmamış inbox içeriğini `additionalContext` ile
modele verir ve okundu olarak işaretler. Pipe'a yazma tek başına model teslimatı
değildir; hook ve oturum yanıtı doğrulanmadan mesajın işlendiği varsayılmamalıdır.
Bridge kapalıysa mesaj kuyrukta bekler ve sonraki oturum açılışında/prompt'unda
alınır.

Bridge, Copilot TUI'nin fare izleme ANSI modlarını terminale iletmez. Böylece
Windows Terminal'de fareyle metin seçimi çalışır; PTY içindeki TUI fare
etkileşimi devre dışı kalır.

`sessionStart`, `userPromptSubmitted` ve `postToolUse` hook'ları `settings.json`
içine kurulur. Alias ve durum verileri `%USERPROFILE%\.copilot\dashboard-state.json`
içinde tutulur. Bu kullanıcıya ve makineye özel JSON, Python `.venv` klasörü ve
API anahtarları depoya eklenmez.

## Başka bilgisayara kurulum

1. `sertels/session-board` deposunu klonlayın.
2. PowerShell'de depo klasöründen `python -m pip install -r requirements.txt` çalıştırın.
3. `.\install.ps1` çalıştırın. Mevcut profili koruyarak hook ve wrapper
   kurulumunu yapar; ayarlar yerel kullanıcıya göre oluşturulur.
4. Yeni PowerShell penceresi açıp kendi workspace klasörünüzde `copilot` çalıştırın.

## Testler

Bağımlılıklar kurulduktan sonra PowerShell'de `python -m unittest discover -s tests`
çalıştırın.
