[Setup]
AppId=com.github.galicius.hojica
AppName=Hojica
AppVersion=0.1.0
AppPublisher=Galicius
AppPublisherURL=https://github.com/Galicius/WalkPad
DefaultDirName={localappdata}\Programs\Hojica
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\Hojica.exe
SetupIconFile=..\build\icon.ico
OutputDir=..\packages
OutputBaseFilename=Hojica-0.1.0-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "..\dist\Hojica\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Hojica"; Filename: "{app}\Hojica.exe"
