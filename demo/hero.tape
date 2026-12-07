# Hero GIF for the README: daily, then causes, then prs --stats, on the synthetic demo data.
# Rebuild: python3 scripts/build_assets.py --all   (runs VHS in Docker, no network)
Output assets/hero.gif

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 14
Set LineHeight 1.4
Set Width 1240
Set Height 1040
Set Padding 28
Set Margin 0
Set WindowBar Colorful
Set BorderRadius 10
Set Framerate 20
Set TypingSpeed 45ms
Set Theme { "name": "usagectl dark", "background": "#0C0E10", "foreground": "#ECEEF0", "selection": "#2A2F34", "cursor": "#4FA6E5", "black": "#15181B", "red": "#F87171", "green": "#4ADE80", "yellow": "#FBBF24", "blue": "#4FA6E5", "magenta": "#9AA6B2", "cyan": "#7FBFEC", "white": "#ECEEF0", "brightBlack": "#6B757E", "brightRed": "#F87171", "brightGreen": "#4ADE80", "brightYellow": "#FBBF24", "brightBlue": "#4FA6E5", "brightMagenta": "#CDD3DC", "brightCyan": "#7FBFEC", "brightWhite": "#FFFDFA" }

Hide
Type "source /w/demo/vhs-setup.sh" Enter
Sleep 2s
Show

Type "usagectl daily" Sleep 300ms Enter
Sleep 4.5s
Hide Type "clear" Enter Show
Type "usagectl causes" Sleep 300ms Enter
Sleep 6s
Hide Type "clear" Enter Show
Type "usagectl prs --stats" Sleep 300ms Enter
Sleep 4.5s
