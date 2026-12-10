[Setup]
AppId={{1A8A203B-012A-46FC-8712-2751A58C2D91}
AppName=Gemini + Codex
AppVersion=0.6.1
AppPublisher=Gemini Codex Bridge contributors
AppPublisherURL=https://github.com/ivan1223-ww/gemini-codex-bridge
DefaultDirName={localappdata}\Programs\GeminiCodex
DefaultGroupName=Gemini + Codex
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=GeminiCodex-Windows-x64-Setup
UninstallDisplayIcon={app}\GeminiCodex.exe

[Files]
Source: "..\dist\GeminiCodex\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Gemini + Codex"; Filename: "{app}\GeminiCodex.exe"

[Run]
Filename: "{app}\GeminiCodex.exe"; Description: "Open Gemini + Codex"; Flags: postinstall nowait skipifsilent
