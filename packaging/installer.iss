; Inno Setup 6.4+ or 7. Built by build.py. Installs for the current user: no administrator rights.
#define AppName "Adatech AI Gen"
#define AppExe "Adatech AI Gen.exe"
#ifndef AppVersion
  #define AppVersion "dev"
#endif

[Setup]
AppId={{7C1D3E52-9A4B-4F0E-8D66-3B1F0A7C5E91}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Adatech
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2/max
SolidCompression=yes
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
CloseApplications=yes
ShowLanguageDialog=no

[Messages]
WelcomeLabel2=This installs {#AppName} {#AppVersion}.%n%nWrite a paragraph and the app writes the script, draws the pictures, makes the clips and puts the film together.

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "{code:Options}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent
; the Update button installs silently and wants the app back
Filename: "{app}\{#AppExe}"; Parameters: "{param:ARGS|}"; Flags: nowait; Check: Relaunch

[Code]
function OpenProcess(Access: Cardinal; Inherit: BOOL; Id: Cardinal): THandle; external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(H: THandle; Ms: Cardinal): Cardinal; external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(H: THandle): BOOL; external 'CloseHandle@kernel32.dll stdcall';

function Relaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

{ An update: wait until the running app has closed }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Id: Integer;
  H: THandle;
begin
  Result := '';
  Id := StrToIntDef(ExpandConstant('{param:WAITPID|0}'), 0);
  if Id > 0 then begin
    H := OpenProcess($100000, False, Id);
    if H <> 0 then begin
      WaitForSingleObject(H, 60000);
      CloseHandle(H);
    end;
  end;
end;

var
  Page: TWizardPage;
  Engines, Accept: TNewCheckBox;

procedure OpenLink(Sender: TObject);
var
  Code: Integer;
begin
  ShellExec('open', TNewStaticText(Sender).Hint, '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

function Text(Top: Integer; Caption, Link: String): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.Top := ScaleY(Top);
  Result.Width := Page.SurfaceWidth;
  Result.WordWrap := True;
  Result.AutoSize := True;
  Result.Caption := Caption;
  if Link <> '' then begin
    Result.Hint := Link;
    Result.Cursor := crHand;
    Result.Font.Style := [fsUnderline];
    Result.OnClick := @OpenLink;
  end;
end;

function Box(Top: Integer; Caption: String; On: Boolean): TNewCheckBox;
begin
  Result := TNewCheckBox.Create(Page);
  Result.Parent := Page.Surface;
  Result.Top := ScaleY(Top);
  Result.Width := Page.SurfaceWidth;
  Result.Height := ScaleY(20);
  Result.Caption := Caption;
  Result.Checked := On;
end;

procedure InitializeWizard;
begin
  Page := CreateCustomPage(wpSelectTasks, 'AI engines', 'The app downloads these when it opens. You don''t need to install anything else.');
  Engines := Box(0, 'Install the AI engines', True);
  Text(26, 'AI director, Kokoro voices, ComfyUI and a video engine that suits your NVIDIA, AMD or Intel card. Parts that this computer can''t run or already has are left out. This is up to 87 GB to download and needs about 110 GB of disk space.', '');
  Accept := Box(92, 'I have read and accept the two licences below', False);
  Text(118, 'The video engine is installed only if you tick this. The MiniMax licence limits use in some countries.', '');
  Text(152, 'MiniMax H3 community licence', 'https://huggingface.co/OpenVDN/vdn-minimax-h3/blob/751739ee5b9e3ac802dca5d5111075fdaeb47885/LICENSE');
  Text(174, 'NVIDIA CUDA licence', 'https://docs.nvidia.com/cuda/eula/index.html');
end;

function Options(Param: String): String;
begin
  Result := '';
  if Engines.Checked then begin
    Result := '--install';
    if Accept.Checked then Result := Result + ' --accept-model-license';
  end;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Data: String;
begin
  Data := ExpandConstant('{localappdata}\{#AppName}');
  if (Step = usPostUninstall) and DirExists(Data) and not UninstallSilent then
    if MsgBox('Also delete the downloaded AI engines and settings?' + #13#10 + Data + #13#10#13#10 + 'Your movies are kept.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Data, True, True, True);
end;
