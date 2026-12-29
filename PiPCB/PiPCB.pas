{ Pi PCB for Altium Designer: design review of the board that is open.

  File > Run Script..., Browse > From File, PiPCB.PrjScr, then one of

    ReviewBoard    reviews the board, lists the findings in the Messages panel and opens the report in the browser
    ShowFindings   lists them again, for example after "Review again" in the report
    OpenReport     opens the last report
    WriteRules     writes the limits as a file for Design > Rules, Import Rules

  A double click on a message shows its place on the board. The script changes nothing on the board; it saves it
  only when you say so.

  How it works: the script writes a request into its folder under Altium's application data, starts PiPCB.cmd
  beside this file, waits for done.txt and reads the answer. The procedures with a Dummy parameter are helpers;
  the parameter keeps them out of the list of scripts to run.

  Copyright (c) 2026 Mostafa Piran, MIT License. https://github.com/mostafapiran/pi-pcb-altium }

Const
    cIconError   = 165;
    cIconWarning = 163;
    cIconInfo    = 164;


{ ---- text ---------------------------------------------------------------------------------------- }

{ The part of a line up to the next tab, which is taken off the line. }
Function NextField(Var Line : String) : String;
Var
    Position : Integer;
Begin
    Position := Pos(#9, Line);
    If Position = 0 Then
    Begin
        Result := Line;
        Line := '';
    End
    Else
    Begin
        Result := Copy(Line, 1, Position - 1);
        Line := Copy(Line, Position + 1, Length(Line));
    End;
End;


{ A file name in plain ASCII: other letters become %number; so that they survive the way through a text file. }
Function SpelledOut(Text : String) : String;
Var
    I, Code : Integer;
Begin
    Result := '';
    For I := 1 To Length(Text) Do
    Begin
        Code := Ord(Text[I]);
        If (Code < 32) Or (Code > 126) Or (Code = 37) Then
            Result := Result + '%' + IntToStr(Code) + ';'
        Else
            Result := Result + Copy(Text, I, 1);
    End;
End;


{ ---- files and the program ----------------------------------------------------------------------- }

{ Where the request and the answer are kept; without a backslash at the end. }
Function WorkFolder(Dummy : Integer) : String;
Begin
    Result := ClientAPI_SpecialFolder_AltiumApplicationData + '\PiPCB';
    If Not DirectoryExists(Result) Then MkDir(Result);
End;


{ Has the program carry out an action for a board and waits until it is done. False when it failed; the user knows why. }
Function AskProgram(Action : String; BoardFile : String) : Boolean;
Var
    Folder, Answer    : String;
    Lines             : TStringList;
    I, Waited, Failed : Integer;
Begin
    Result := False;
    Folder := WorkFolder(0);
    DeleteFile(Folder + '\done.txt');

    Lines := TStringList.Create;
    Lines.Add('PiPCB 1');
    Lines.Add(Action);
    Lines.Add(SpelledOut(BoardFile));
    Lines.SaveToFile(Folder + '\request.txt');

    Failed := RunApplication('cmd.exe /c ""' + ExtractFilePath(GetRunningScriptProjectName) + 'PiPCB.cmd" "' + Folder + '""');
    If Failed <> 0 Then
    Begin
        Lines.Free;
        ShowError('PiPCB.cmd could not be started. It has to be in the folder of PiPCB.PrjScr.');
        Exit;
    End;

    Waited := 0;
    While Not FileExists(Folder + '\done.txt') Do
    Begin
        Sleep(200);
        Waited := Waited + 1;
        If Waited Mod 300 = 0 Then                       // every minute
            If Not ConfirmNoYes('Pi PCB is still working. Wait for it?') Then
            Begin
                Lines.Free;
                Exit;
            End;
    End;

    { The answer: 0 when all went well, then lines to show }
    Lines.LoadFromFile(Folder + '\done.txt');
    Answer := '';
    For I := 1 To Lines.Count - 1 Do
        Answer := Answer + Lines.Strings[I] + #13#10;
    If Lines.Count > 0 Then
        Result := (Trim(Lines.Strings[0]) = '0');
    Lines.Free;
    If Not Result Then
        ShowError('Pi PCB could not finish.' + #13#10 + Answer)
    Else If Answer <> '' Then
        ShowInfo(Answer);
End;


{ ---- Altium -------------------------------------------------------------------------------------- }

{ The file of the board in front, or '' when there is none. }
Function CurrentBoardFile(Dummy : Integer) : String;
Var
    Board : IPCB_Board;
Begin
    Result := '';
    If PCBServer = Nil Then Exit;
    Board := PCBServer.GetCurrentPCBBoard;
    If Board <> Nil Then
        Result := Board.FileName;
End;


{ The same, ready for a review: saved, if it had changes and the user agrees. }
Function BoardToReview(Dummy : Integer) : String;
Var
    Document : IServerDocument;
Begin
    Result := CurrentBoardFile(0);
    If Result = '' Then
    Begin
        ShowError('Open a board (.PcbDoc) and click into it first.');
        Exit;
    End;
    Document := Client.GetDocumentByPath(Result);
    If Document <> Nil Then
        If Document.Modified Then
            If ConfirmNoYes('The board has unsaved changes, and the review reads the saved file.' + #13#10 + 'Save the board now?') Then
                Document.DoFileSave('');
    If Not FileExists(Result) Then
    Begin
        ShowError('The board was never saved. Save it first.');
        Result := '';
    End;
End;


{ What a double click runs: bring the board to the front and zoom to the rectangle. }
Function ZoomText(BoardFile : String; X1 : String; Y1 : String; X2 : String; Y2 : String) : String;
Begin
    Result := 'Text=Begin'
            + ' Client.ShowDocument(Client.OpenDocument(''PCB'', ' + QuotedStr(BoardFile) + '));'
            + ' If PCBServer.GetPCBBoardByPath(' + QuotedStr(BoardFile) + ') <> Nil Then'
            + ' PCBServer.GetPCBBoardByPath(' + QuotedStr(BoardFile) + ').GraphicalView_ZoomOnRect(' + X1 + ', ' + Y1 + ', ' + X2 + ', ' + Y2 + ');'
            + ' End;';
End;


{ Fills the Messages panel from messages.txt; earlier messages of Pi PCB are removed, all others stay. }
Procedure ListFindings(BoardFile : String);
Var
    Messages                                    : IMessagesManager;
    Lines                                       : TStringList;
    Line, Kind, Check, X1, Y1, X2, Y2           : String;
    Verdict, Counts, Process, Parameters, Title : String;
    I, Icon                                     : Integer;
Begin
    Lines := TStringList.Create;
    If FileExists(WorkFolder(0) + '\messages.txt') Then
        Lines.LoadFromFile(WorkFolder(0) + '\messages.txt');
    Line := '';
    If Lines.Count > 0 Then
        Line := Lines.Strings[0];
    If (NextField(Line) <> 'PiPCB') Or (NextField(Line) <> '1') Then
    Begin
        Lines.Free;
        ShowError('There is no review to show yet. Run ReviewBoard first.');
        Exit;
    End;
    Verdict := NextField(Line);
    Counts := NextField(Line);
    NextField(Line);                                     // the page
    If NextField(Line) <> SpelledOut(BoardFile) Then
    Begin
        Lines.Free;
        ShowError('The last review was made for another board. Run ReviewBoard for this one.');
        Exit;
    End;

    Title := ExtractFileName(BoardFile);
    Messages := GetWorkspace.DM_MessagesManager;
    Messages.BeginUpdate;
    Messages.ClearMessagesOfClass('[Pi PCB]');
    Messages.ClearMessagesOfClass('[Pi PCB Safety]');
    Messages.ClearMessagesOfClass('[Pi PCB Error]');
    Messages.ClearMessagesOfClass('[Pi PCB Warning]');
    Messages.ClearMessagesOfClass('[Pi PCB Hint]');
    Messages.ClearMessagesOfClass('[Pi PCB Open]');
    Messages.AddMessage('[Pi PCB]', Verdict + ': ' + Counts, 'Pi PCB', Title, '', '', cIconInfo, False);
    For I := 1 To Lines.Count - 1 Do
    Begin
        Line := Lines.Strings[I];
        If Line <> '' Then
        Begin
            Kind := NextField(Line);
            Check := NextField(Line);
            X1 := NextField(Line);
            Y1 := NextField(Line);
            X2 := NextField(Line);
            Y2 := NextField(Line);
            Icon := cIconInfo;
            If Kind = 'Warning' Then Icon := cIconWarning;
            If (Kind = 'Error') Or (Kind = 'Safety') Then Icon := cIconError;
            Process := '';
            Parameters := '';
            If X1 <> X2 Then                             // zeros: the finding has no place
            Begin
                Process := 'ScriptingSystem:RunScriptText';
                Parameters := ZoomText(BoardFile, X1, Y1, X2, Y2);
            End;
            Messages.AddMessage('[Pi PCB ' + Kind + ']', Line, 'Pi PCB ' + Check, Title, Process, Parameters, Icon, False);
        End;
    End;
    Messages.EndUpdate;
    Lines.Free;
    GetWorkspace.DM_ShowMessageView;
End;


{ ---- the scripts to run -------------------------------------------------------------------------- }

Procedure ReviewBoard;
Var
    BoardFile : String;
Begin
    BoardFile := BoardToReview(0);
    If BoardFile <> '' Then
        If AskProgram('review', BoardFile) Then
            ListFindings(BoardFile);
End;


Procedure ShowFindings;
Var
    BoardFile : String;
Begin
    BoardFile := CurrentBoardFile(0);
    If BoardFile = '' Then
        ShowError('Open the board that was reviewed and click into it first.')
    Else
        ListFindings(BoardFile);
End;


Procedure OpenReport;
Begin
    If FileExists(WorkFolder(0) + '\review.html') Then
        RunApplication('cmd.exe /c start "" "' + WorkFolder(0) + '\review.html"')
    Else
        ShowError('There is no report yet. Run ReviewBoard first.');
End;


Procedure WriteRules;
Var
    BoardFile : String;
Begin
    BoardFile := BoardToReview(0);
    If BoardFile <> '' Then
        AskProgram('rules', BoardFile);
End;
