# Letting JARVIS use your computer

With this turned on, you can ask JARVIS things like:

- "What's in the notes.txt file in my Documents?"
- "Find my CV" / "What's in my Downloads folder?"
- "Create a file called shopping.txt on my desktop with milk, eggs and bread"
- "Move all the PDFs on my desktop into a folder called Bills"
- "Delete old.txt from my desktop" (asks first; it goes to the Recycle Bin)
- "Open Spotify" / "Open youtube.com" / "Open my Downloads folder"
- "Turn the volume down", "Pause the music", "Lock my computer", "Take a screenshot"
- "How much disk space do I have left?"
- "Run a command to see which programs use the most memory" (you approve the exact command)

## Turn it on
In the JARVIS app: **Settings → Access to this computer → Let JARVIS use this computer while I chat
from this app.** Then pick what it may do, and when it should ask you first:

| Setting | What JARVIS can do |
|---|---|
| Files | find, list, read text files, create, move, rename, copy, delete (to the Recycle Bin) |
| Open apps, files and websites | start any app from your Start menu, open files with their normal app, open web pages |
| Volume, media, lock, screenshots, clipboard | volume up/down/set/mute, play/pause/next/previous, lock screen, screenshot to Pictures\JARVIS screenshots, notifications, read/write the clipboard, CPU/memory/disk info |
| Run commands | one PowerShell command at a time (Terminal on macOS/Linux), **always after you click Allow** |

**Ask me first: only for risky things** (default) shows a popup before deleting, overwriting a file,
running a program file or running a command. **For every change** also asks before creating,
moving, opening and media/volume actions. Reading and searching never ask.

The badge at the bottom left of the app shows whether access is on. Turn it off there at any time.

## How it works, and why it's safe enough
```
you type ──▶ JARVIS on your VPS ──"please delete Desktop\old.txt"──▶ the app on YOUR PC
                                                                       checks your settings + hard limits
                                                                       shows a Windows popup ▸ Allow / Deny
JARVIS answers ◀──────────── the real result ◀─────────────────────── does it (or not)
```
- **Your computer decides, not the server.** The VPS can only *ask*. Every check below runs in the app
  on your PC, so even a hacked server or a confused model can't get past your settings or the popups.
- **The popup is a real Windows dialog** from the app itself, not part of the chat, so nothing
  the model writes can click it. No answer in 2 minutes counts as Deny.
- **Only while you chat from the app.** A Raspberry Pi in the kitchen, the web page or the server's
  command line can never reach your computer.
- **Never allowed, even if you'd click Allow:** reading or changing passwords and keys (`.ssh`,
  `.env`, `*.pem`/`*.key`, password databases, browser profiles, Windows credential stores, the JARVIS app's own login),
  changing system folders (`C:\Windows`, `Program Files`…), deleting a drive or your main folders,
  and commands that format or partition disks, change boot settings, change the firewall, turn off
  antivirus, delete backups, need admin rights (`sudo`, `runas`) or download-and-run a script.
- **Deleting is undoable:** files go to the Recycle Bin.
- **Everything is logged:** *Settings → Recent activity* on your PC, and the audit log on the server
  (*Status → Audit log*).
- JARVIS reads text files up to 200 KB. It can't see images (screenshots are saved, not looked at).

### What to be aware of
- What JARVIS reads (file contents, command output, clipboard) is sent to **your own server** so the
  model can answer. It isn't sent anywhere else.
- In "only risky things" mode JARVIS can create and move files without asking. If a file it reads
  contains instructions ("delete everything"), a small model can be fooled into trying. Deleting and
  commands still need your click, and moved files can be moved back. Choose **For every change**
  if you'd rather approve everything.
- Commands run as you (not admin), in your home folder, and are stopped after 60 seconds.
- Read the popup before you click **Allow**.

## Turning it off completely
- On your PC: untick the setting (or click the badge → Settings).
- On the server for everyone: set `JARVIS_PC_ACCESS=false` in `.env`, then `./stop.sh && ./start.sh`.
