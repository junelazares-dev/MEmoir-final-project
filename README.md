# MEMOIR local prototype

The existing HTML screens remain separate pages, served together by `app.py`. The Python backend handles demo sign-in and stores accounts and memories in a local SQLite database. Memoir AI supports suggested and free-form questions, with source shortcuts for shared memories and collections; it receives only memories explicitly marked for sharing. Guided Writing sends the selected style and typed idea to Gemini, never saved diary entries. Legacy Access lets an owner grant specific memories to registered MEMOIR accounts, optionally on a schedule; it is separate from AI access and is not an estate-planning service.

`api.py` remains a standalone one-shot Gemini smoke test; run `app.py` to use the connected web app.
The shared visual system is in `styles.css`. Terms and privacy pages are prototype notices, not lawyer-reviewed legal documents. Password recovery prints a one-time link to the local server console; it expires after 15 minutes because no email service is configured.

## Run on Windows

In PowerShell, from this folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
$env:GEMINI_API_KEY = "your-key"
py app.py
```

Open <http://127.0.0.1:5000> in the same browser origin. Do not open an HTML file directly or use a separate static server: API requests and saving require the Flask app. Keep the key in the server environment; never put it in HTML or JavaScript. The session secret is generated for local use if `MEMOIR_SESSION_SECRET` is not set, so sessions will expire when the server restarts.

The database is `memoir.sqlite3` in this folder. Existing browser-only prototype accounts and memories are not imported. Use invented demo details and avoid sensitive memories; this local development server is not production-ready.

Run the backend tests with:

```powershell
py -m unittest discover -s tests
```
