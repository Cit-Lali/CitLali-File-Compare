#ifndef AppVersion
  #define AppVersion "v1.0.0"
#endif
#define AppName "CitLali File Compare"
#define AppExe AppName + ".exe"

[Setup]
AppId={{A986D98A-C45E-4D67-AA34-4174ED5A1F37}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
UsePreviousTasks=no
WizardStyle=modern
SetupIconFile=assets\citlali-file-compare.ico
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=dist
OutputBaseFilename={#AppName} {#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesetraditional"; MessagesFile: "compiler:Languages\ChineseTraditional.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "CitLali.FileCompare"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "CitLali.FileCompare"; Tasks: desktopicon

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\My_FileCompare\comparison-cache"
Type: dirifempty; Name: "{localappdata}\My_FileCompare"
