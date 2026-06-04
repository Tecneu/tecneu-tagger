; Inno Setup script — Tecneu Tagger
; Compilar por CLI (sin abrir la UI):  ISCC.exe InnoSetup.iss
; (recomendado) usar el script de un paso:  build-prod.ps1
;
; IMPORTANTE: las rutas son RELATIVAS al directorio de este .iss → portable
; entre máquinas (antes estaban fijas a C:\Users\Jonathan\... y rompían en otra PC).

#define MyAppName "Tecneu Tagger"
#define MyAppVersion "1.2"
#define MyAppPublisher "Tecneu Technology, SA de CV"
#define MyAppURL "https://www.tecneu.com/"
#define MyAppExeName "main.exe"

; Contraseña del instalador (protege el instalable). Se puede sobreescribir al
; compilar sin tocar este archivo:  ISCC.exe /DInstallPassword="otra-clave" InnoSetup.iss
#ifndef InstallPassword
  #define InstallPassword "bI5alComo0Te"
#endif

[Setup]
; AppId identifica de forma única esta app (no reutilizar en otros instaladores).
AppId={{44A5599F-6107-457B-BE6A-9807AA673F3B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=TTaggerSetup
SetupIconFile=assets\logos\tecneu-logo.ico
Password={#InstallPassword}
Encryption=yes
Compression=lzma
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; main.exe es onefile (PyInstaller empaqueta todo, incl. env/.env.production.enc).
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
