Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
cmd = "pythonw.exe """ & appDir & "\app.py"" --minimized"
shell.Run cmd, 0, False
