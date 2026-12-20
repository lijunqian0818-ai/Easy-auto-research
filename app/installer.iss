; Inno Setup 6 script for the Windows installer. app/build.py runs it as:
;   ISCC /DAppVersion=v0.4.0 /DSourceDir=<dist folder> /DOutputDir=<out> /DIconFile=<icon.ico> app/installer.iss
; It installs for the current user only (no administrator rights), adds a Start menu entry and, if
; ticked, a desktop shortcut, and registers an uninstaller. Chinese setup screens are used when
; ChineseSimplified.isl is in Inno Setup's Languages folder (CI puts it there).

#define AppName "Easy Auto Research"
#define AppExe "Easy Auto Research.exe"
#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif

[Setup]
AppId={{5E0C7B3A-6E7B-4F7A-9C2B-EA5D0A4E1F21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Easy Auto Research
AppPublisherURL=https://github.com/lijunqian0818-ai/Easy-auto-research
AppSupportURL=https://github.com/lijunqian0818-ai/Easy-auto-research/issues
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=EasyAutoResearch-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
; English first: a computer whose language matches neither gets English. Chinese Windows still gets Chinese.
Name: "en"; MessagesFile: "compiler:Default.isl"
#if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; anything written into the app's folder after installing (such as Python's caches)
Type: filesandordirs; Name: "{app}\_internal"

[InstallDelete]
; files of an older version that a newer one no longer has
Type: filesandordirs; Name: "{app}\_internal"
