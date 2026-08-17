; Inno Setup script for PrintReady.
;
; Builds PrintReadySetup.exe from the PyInstaller output in dist\PrintReady.
; Run AFTER PyInstaller:
;
;   iscc /DAppVersion=1.0.0 build_tools\installer.iss
;
; Why an installer rather than "unzip this folder": PyInstaller produces a
; one-directory bundle where PrintReady.exe cannot run without the ~170 MB of
; files beside it. Handing a non-technical user a zip invites them to drag the
; .exe out on its own, which breaks it in a way that is hard to diagnose. The
; installer removes that whole class of problem, and adds Start Menu and desktop
; shortcuts plus a clean uninstall.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "PrintReady"
#define AppPublisher "PrintReady"
#define AppExeName "PrintReady.exe"
#define CliExeName "printready-cli.exe"

[Setup]
AppId={{9F3C1A54-6E2B-4D7A-9C18-2B7E5A0D4C31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=PrintReadySetup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

; 'lowest' installs into the user's own AppData, so Windows never shows a UAC
; prompt. One less scary dialog for a non-technical user, and it does not need
; an administrator account.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

UninstallDisplayName={#AppName} {#AppVersion}
UninstallDisplayIcon={app}\{#AppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
; The entire PyInstaller bundle. recursesubdirs pulls in vendor\realesrgan
; (the AI upscaler and its models) and the Qt runtime.
Source: "..\dist\PrintReady\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{#AppName} Handbook"; Filename: "{app}\docs\PrintReady-Handbook.pdf"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent

[Code]
// Ghostscript is optional -- PrintReady writes EPS without it -- but it enables
// CMYK conversion and the after-export preview. Mention it once, at the end,
// rather than blocking the install on something that is not required.
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    if not (FileExists(ExpandConstant('{pf}\gs\gs10.07.1\bin\gswin64c.exe'))
         or FileExists(ExpandConstant('{pf}\gs\gs10.06.0\bin\gswin64c.exe'))) then
    begin
      MsgBox(
        'PrintReady is installed and ready to use.' + #13#10 + #13#10 +
        'Optional: installing Ghostscript adds CMYK colour conversion and an ' +
        'after-export preview. PrintReady works fine without it.' + #13#10 + #13#10 +
        'You can add it later from ghostscript.com/releases/gsdnld.html',
        mbInformation, MB_OK);
    end;
  end;
end;
