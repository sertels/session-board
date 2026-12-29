# Session Board

Windows Copilot CLI sessions için yerel durum panosu, oturumlar arası inbox ve
Windows Terminal yan paneli.

## Kurulum

PowerShell'de depo klasöründen:

```powershell
pip install rich pywinpty pywin32
.\install.ps1
```

`install.ps1`, board CLI, statusline, PTY bridge ve panel dosyalarını kullanıcı
profiline kurar. Copilot'u açmak ve oturumun panelini başlatmak için yeni bir
PowerShell sekmesinde `copilot` çalıştırın. Açık PowerShell oturumlarında profil
değişikliklerini yüklemek için `. $PROFILE` kullanın.

Durum ve inbox verileri `%USERPROFILE%\.copilot\dashboard-state.json` içinde
tutulur. Python sanal ortamı ve kullanıcıya özel canlı oturum durumu depoya
eklenmez.
