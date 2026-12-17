Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = rootDir

pywVenv = rootDir & "\.venv\Scripts\pythonw.exe"
q = Chr(34)
runScript = q & rootDir & "\run_atlauncher.py" & q

If fso.FileExists(pywVenv) Then
    shell.Run q & pywVenv & q & " " & runScript, 0, False
Else
    shell.Run q & rootDir & "\ATLauncher.bat" & q, 1, False
End If
