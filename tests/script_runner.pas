{ Runs one procedure of PiPCB.pas with the interface of altium_api.pas in place of Altium: script_runner ReviewBoard }
program script_runner;

{$mode delphiunicode}
{$codepage utf8}

uses
    Classes, SysUtils, altium_api;

{$I ../PiPCB/PiPCB.pas}

Begin
    If ParamStr(1) = 'ReviewBoard' Then ReviewBoard
    Else If ParamStr(1) = 'ShowFindings' Then ShowFindings
    Else If ParamStr(1) = 'OpenReport' Then OpenReport
    Else If ParamStr(1) = 'WriteRules' Then WriteRules
    Else Halt(2);
End.
