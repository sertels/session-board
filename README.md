# Session Board

Windows Copilot CLI ve Claude Code oturumları için yerel durum panosu,
oturumlar arası inbox ve Windows Terminal yan paneli.

## Kurulum

PowerShell'de depo klasöründen:

```powershell
python -m pip install -r requirements.txt
.\install.ps1
```

Installer Python bağımlılıklarını, board CLI'yi, statusline'ı, PTY bridge'ini ve
paneli kullanıcı profiline kurar. Mevcut Copilot ve Claude ayarları,
talimatlar ve PowerShell profili korunur; eksik Session Board hook'ları eklenir.
Copilot veya Claude oturumları panelde CLI simgesiyle gösterilir.
`config.json` değiştirilmez. Mevcut başka bir custom statusline varsa installer
onu korur.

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

Claude Code kuruluysa installer, `%USERPROFILE%\.claude\settings.json` içindeki
mevcut hook'ları koruyarak Session Board için `SessionStart`, `UserPromptSubmit`,
`PostToolUse` ve `SessionEnd` hook'larını da ekler. Claude oturumları panelde Copilot oturumlarından ayrı alias ve simgeyle
görünür (`✳ Claude`, `● Copilot`). Panel arayüzü İngilizcedir.
Kurulum sırasında zaten açık olan Claude Code oturumları yeni hook'ları yüklemek
için yeniden başlatılmalıdır.

## Başka bilgisayara kurulum

1. `sertels/session-board` deposunu klonlayın.
2. PowerShell'de depo klasöründen `python -m pip install -r requirements.txt` çalıştırın.
3. `.\install.ps1` çalıştırın. Mevcut profili koruyarak hook ve wrapper
   kurulumunu yapar; ayarlar yerel kullanıcıya göre oluşturulur.
4. Yeni PowerShell penceresi açıp kendi workspace klasörünüzde `copilot` çalıştırın.

## Testler

Bağımlılıklar kurulduktan sonra PowerShell'de `python -m unittest discover -s tests`
çalıştırın.

## Copilot CLI skill

Copilot CLI, depodaki `.github/skills/session-board/SKILL.md` yönergelerini
proje içinde otomatik keşfeder. Skill; kurulum, güncelleme ve sorun giderme
işlerini Session Board deposunun bağlamında yürütmek içindir.

## Lisans

MIT lisansı için `LICENSE` dosyasına bakın.
