{ The parts of Altium's scripting interface that PiPCB.pas uses, for the tests: every call is written to a log.

  Names and parameters follow Altium's documentation:
    https://www.altium.com/documentation/altium-designer/scripting/delphiscript/functions
    https://docs.developer.altium.com/ad-sdk-docs/  (IClient, IServerDocument, IPCB_Board, IDXPMessagesManager)

  The board, its state and the answers to questions come from environment variables; see test_script.py. }
unit altium_api;

{$mode delphiunicode}
{$codepage utf8}

interface

uses
    Classes, SysUtils;

type
    IPCB_Board = class
        FileName : String;
        Procedure GraphicalView_ZoomOnRect(X1, Y1, X2, Y2 : Integer);
    end;

    TPCBServer = class
        Function GetCurrentPCBBoard : IPCB_Board;
        Function GetPCBBoardByPath(Path : String) : IPCB_Board;
    end;

    IServerDocument = class
        FileName : String;
        Modified : Boolean;
        Function DoFileSave(Kind : String) : Boolean;
    end;

    TClient = class
        Function GetDocumentByPath(Path : String) : IServerDocument;
        Function OpenDocument(Kind : String; Path : String) : IServerDocument;
        Procedure ShowDocument(Document : IServerDocument);
    end;

    IMessagesManager = class
        Procedure BeginUpdate;
        Procedure EndUpdate;
        Procedure ClearMessagesOfClass(MessageClass : String);
        Procedure AddMessage(MessageClass, MessageText, MessageSource, MessageDocument, CallBackProcess, CallBackParameters : String; ImageIndex : Integer; ReplaceLast : Boolean);
    end;

    IWorkspace = class
        Function DM_MessagesManager : IMessagesManager;
        Procedure DM_ShowMessageView;
    end;

var
    PCBServer : TPCBServer;
    Client    : TClient;

Function GetWorkspace : IWorkspace;
Function ClientAPI_SpecialFolder_AltiumApplicationData : String;
Function GetRunningScriptProjectName : String;
Function RunApplication(CommandLine : String) : Integer;
Procedure ShowError(Text : String);
Procedure ShowInfo(Text : String);
Function ConfirmNoYes(Text : String) : Boolean;
Procedure Note(Kind : String; Text : String);

implementation

{$ifdef windows}
uses
    Windows;
{$endif}

var
    Board     : IPCB_Board;
    Document  : IServerDocument;
    Messages  : IMessagesManager;
    Workspace : IWorkspace;
    Answers   : String;

Function Setting(Name : String) : String;
Begin
    Result := SysUtils.GetEnvironmentVariable(Name);
End;

{ One line per call, fields separated by tabs, line ends written as \n. }
Procedure Note(Kind : String; Text : String);
Var
    Log  : TFileStream;
    Line : UTF8String;
    Name : String;
Begin
    Name := Setting('MOCK_LOG');
    If FileExists(Name) Then
        Log := TFileStream.Create(Name, fmOpenReadWrite)
    Else
        Log := TFileStream.Create(Name, fmCreate);
    Log.Seek(0, soEnd);
    Line := UTF8Encode(Kind + #9 + UnicodeStringReplace(Text, #13#10, '\n', [rfReplaceAll]) + #10);
    Log.Write(Line[1], Length(Line));
    Log.Free;
End;

Procedure IPCB_Board.GraphicalView_ZoomOnRect(X1, Y1, X2, Y2 : Integer);
Begin
    Note('zoom', FileName + #9 + IntToStr(X1) + #9 + IntToStr(Y1) + #9 + IntToStr(X2) + #9 + IntToStr(Y2));
End;

Function TPCBServer.GetCurrentPCBBoard : IPCB_Board;
Begin
    Result := Board;
End;

Function TPCBServer.GetPCBBoardByPath(Path : String) : IPCB_Board;
Begin
    Result := Nil;
    If (Board <> Nil) And (UnicodeCompareText(Path, Board.FileName) = 0) Then Result := Board;
End;

Function IServerDocument.DoFileSave(Kind : String) : Boolean;
Begin
    Note('save', FileName + #9 + Kind);
    Modified := False;
    Result := True;
End;

Function TClient.GetDocumentByPath(Path : String) : IServerDocument;
Begin
    Result := Nil;
    If (Document <> Nil) And (UnicodeCompareText(Path, Document.FileName) = 0) Then Result := Document;
End;

Function TClient.OpenDocument(Kind : String; Path : String) : IServerDocument;
Begin
    Note('open', Kind + #9 + Path);
    Result := GetDocumentByPath(Path);
End;

Procedure TClient.ShowDocument(Document : IServerDocument);
Begin
    Note('show', Document.FileName);
End;

Procedure IMessagesManager.BeginUpdate;
Begin
    Note('begin', '');
End;

Procedure IMessagesManager.EndUpdate;
Begin
    Note('end', '');
End;

Procedure IMessagesManager.ClearMessagesOfClass(MessageClass : String);
Begin
    Note('clear', MessageClass);
End;

Procedure IMessagesManager.AddMessage(MessageClass, MessageText, MessageSource, MessageDocument, CallBackProcess, CallBackParameters : String; ImageIndex : Integer; ReplaceLast : Boolean);
Begin
    Note('message', MessageClass + #9 + MessageText + #9 + MessageSource + #9 + MessageDocument + #9 + CallBackProcess + #9 + CallBackParameters + #9 + IntToStr(ImageIndex));
End;

Function IWorkspace.DM_MessagesManager : IMessagesManager;
Begin
    Result := Messages;
End;

Procedure IWorkspace.DM_ShowMessageView;
Begin
    Note('panel', '');
End;

Function GetWorkspace : IWorkspace;
Begin
    Result := Workspace;
End;

Function ClientAPI_SpecialFolder_AltiumApplicationData : String;
Begin
    Result := Setting('MOCK_APPDATA');
End;

Function GetRunningScriptProjectName : String;
Begin
    Result := Setting('MOCK_PROJECT');
End;

{ Starts a program and returns at once, as Altium's own does. MOCK_RUN=no only writes it down. }
Function RunApplication(CommandLine : String) : Integer;
{$ifdef windows}
Var
    Start   : STARTUPINFOW;
    Process : PROCESS_INFORMATION;
{$endif}
Begin
    Note('run', CommandLine);
    Result := 0;
    If Setting('MOCK_RUN') = 'no' Then Exit;
    Result := 2;
{$ifdef windows}
    FillChar(Start, SizeOf(Start), 0);
    Start.cb := SizeOf(Start);
    UniqueString(CommandLine);
    If CreateProcessW(Nil, PWideChar(CommandLine), Nil, Nil, False, CREATE_NO_WINDOW, Nil, Nil, @Start, @Process) Then
    Begin
        CloseHandle(Process.hThread);
        CloseHandle(Process.hProcess);
        Result := 0;
    End;
{$endif}
End;

Procedure ShowError(Text : String);
Begin
    Note('error', Text);
End;

Procedure ShowInfo(Text : String);
Begin
    Note('info', Text);
End;

{ The answers stand in MOCK_ANSWERS, one letter for each question: y or n. }
Function ConfirmNoYes(Text : String) : Boolean;
Begin
    Result := Copy(Answers, 1, 1) = 'y';
    Answers := Copy(Answers, 2, Length(Answers));
    Note('question', Text);
End;

initialization
    SetMultiByteConversionCodePage(CP_UTF8);
    SetMultiByteRTLFileSystemCodePage(CP_UTF8);
    Answers := Setting('MOCK_ANSWERS');
    Client := TClient.Create;
    Messages := IMessagesManager.Create;
    Workspace := IWorkspace.Create;
    If Setting('MOCK_BOARD') <> '-' Then
    Begin
        PCBServer := TPCBServer.Create;
        If Setting('MOCK_BOARD') <> '' Then
        Begin
            Board := IPCB_Board.Create;
            Board.FileName := Setting('MOCK_BOARD');
            Document := IServerDocument.Create;
            Document.FileName := Board.FileName;
            Document.Modified := Setting('MOCK_MODIFIED') = 'yes';
        End;
    End;
end.
