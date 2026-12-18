Focalize for Windows (fully local)

The app never leaves this PC. FastAPI binds 127.0.0.1:4321 only.
IMAP, SQLite, and mailbox App Passwords stay on your computer
(Windows Credential Manager, or an encrypted file under %LOCALAPPDATA%\Focalize).

Install
1. Unzip Focalize-windows.zip anywhere (Downloads or Desktop is fine).
2. Open the Focalize folder.
3. Double-click Install_Focalize.bat to install into %LOCALAPPDATA%\Programs\Focalize,
   create a Desktop shortcut, and automatically set up the offline local AI model.
   (Or double-click Focalize.exe directly; first launch also auto-downloads the AI model.)

Windows Defender / SmartScreen
This build is unsigned. SmartScreen may say "Windows protected your PC".
Choose More info → Run anyway. If Defender quarantines the exe, restore it
from Virus & threat protection → Protection history. The file is your local
mail triage app, not a cloud service.

Open
The console window is the server. Keep it open. Your browser should open
http://127.0.0.1:4321/  If it does not, visit that address yourself.
Close the console to stop Focalize.

Sign up / Sign in
First open: create a local username and password (stored in SQLite on this PC).
Returning: Sign in with that same local account. This is not Google login.

Folders
After you sign in you get Dashboard (first), then Priority, Favourite,
All mail, and Completed. Connect Gmail, Outlook, or Yahoo from the account
menu using a provider App Password. There is no Custom IMAP host field.

Search is exact-word match plus date / date-range only.

Summaries
On first setup or launch, Focalize automatically downloads its built-in offline AI model
(Qwen2.5-3B-Instruct Q4_K_M GGUF via llama-cpp-python) into %LOCALAPPDATA%\Focalize\storage\models\gguf\,
or uses local Ollama at 127.0.0.1:11434 if already running. After setup, all parsing, OCR,
privacy redaction, and AI summarization run 100% offline without internet access.

Data on this PC
%LOCALAPPDATA%\Focalize\storage\
  (SQLite, attachments, optional models)

Do not
Do not port-forward or host this app on a public URL.
Do not bind 0.0.0.0.

Classmates
Preferred: GitHub Releases — upload this zip, link “Download for Windows”.
If git is not set up: Google Drive / OneDrive / USB of this zip.
The download can live on the internet. The running app must not.
