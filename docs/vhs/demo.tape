Output docs/assets/demo.gif

Require python3

Set Shell "bash"
Set FontSize 15
Set Width 1200
Set Height 680
Set Padding 20
Set TypingSpeed 35ms

Type "docker compose ps --format 'table {{.Name}}\t{{.Status}}'"
Enter
Sleep 2s

Type "backend/.venv/bin/python docs/vhs/run_demo.py"
Enter
Sleep 8s
