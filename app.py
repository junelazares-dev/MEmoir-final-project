import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from functools import wraps
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from flask import Flask, abort, jsonify, request, send_from_directory, session
from google import genai
from google.genai import errors
from werkzeug.security import check_password_hash, generate_password_hash


ROOT = Path(__file__).resolve().parent
PASSWORD_MIN_LENGTH = 6
MAX_MEMORY_LENGTH = 20000
MAX_GUIDED_IDEA_LENGTH = 2000
MAX_GUIDED_RESPONSE_LENGTH = 4000
ALLOWED_CONTENT_TAGS = {"a", "b", "br", "em", "h3", "i", "li", "ol", "p", "strong", "u", "ul"}
PAGES = {
    "client.js",
    "dashboard.html",
    "dashboard.js",
    "editor.html",
    "forgot-password.html",
    "index.html",
    "manifest.webmanifest",
    "memoir-icon.svg",
    "privacy.html",
    "registration.html",
    "reset-password.html",
    "signin.html",
    "styles.css",
    "sw.js",
    "terms.html",
}
REFLECTION_PROMPTS = {
    "joy": "What moments of joy or gratitude appear in these memories?",
    "recent": "What themes or reflections appear in these memories?",
}
RESET_TOKEN_TTL = 15 * 60


class SafeContentParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED_CONTENT_TAGS:
            return
        if tag == "br":
            self.parts.append("<br>")
        elif tag == "a":
            href = next((value for name, value in attrs if name == "href"), None)
            if href and re.match(r"^https?://", href, re.IGNORECASE):
                self.parts.append(f'<a href="{escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">')
            else:
                self.parts.append("<a>")
        else:
            self.parts.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in ALLOWED_CONTENT_TAGS and tag != "br":
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(escape(data))

    def handle_entityref(self, name):
        self.parts.append(f"&amp;{escape(name)};")

    def handle_charref(self, name):
        self.parts.append(f"&amp;#{escape(name)};")


def sanitize_content(value):
    parser = SafeContentParser()
    parser.feed(value if isinstance(value, str) else "")
    parser.close()
    return "".join(parser.parts)


def create_app(test_config=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=os.environ.get("MEMOIR_SESSION_SECRET") or secrets.token_hex(32),
        DATABASE=os.environ.get("MEMOIR_DATABASE", str(ROOT / "memoir.sqlite3")),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("MEMOIR_COOKIE_SECURE", "").lower() == "true",
        MAX_CONTENT_LENGTH=256 * 1024,
        GEMINI_MODEL="gemini-3.5-flash-lite",
    )
    if test_config:
        app.config.update(test_config)

    @contextmanager
    def database():
        connection = sqlite3.connect(app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize_database():
        Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
        with database() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    ai_terms_accepted_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS collections (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    UNIQUE(user_id, name)
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    entry_date TEXT NOT NULL,
                    body TEXT NOT NULL,
                    content TEXT NOT NULL,
                    collection TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    ai_allowed INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS password_resets (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_askers (
                    id INTEGER PRIMARY KEY,
                    owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    asker_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    release_enabled INTEGER NOT NULL DEFAULT 0,
                    release_date TEXT,
                    created_at INTEGER NOT NULL,
                    UNIQUE(owner_user_id, asker_user_id),
                    CHECK(owner_user_id != asker_user_id)
                );
                CREATE TABLE IF NOT EXISTS legacy_memory_access (
                    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    asker_id INTEGER NOT NULL REFERENCES legacy_askers(id) ON DELETE CASCADE,
                    PRIMARY KEY(memory_id, asker_id)
                );
                """
            )
            user_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(users)")
            }
            if "ai_terms_accepted_at" not in user_columns:
                connection.execute("ALTER TABLE users ADD COLUMN ai_terms_accepted_at INTEGER")

    def current_user():
        user_id = session.get("user_id")
        if user_id is None:
            return None
        with database() as connection:
            return connection.execute(
                "SELECT id, name, email, ai_terms_accepted_at FROM users WHERE id = ?", (user_id,)
            ).fetchone()

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if current_user() is None:
                session.clear()
                return jsonify(error="Please sign in to continue."), 401
            return view(*args, **kwargs)

        return wrapped

    def json_body():
        body = request.get_json(silent=True)
        return body if isinstance(body, dict) else None

    def valid_password(password):
        return (
            isinstance(password, str)
            and len(password) >= PASSWORD_MIN_LENGTH
        )

    def user_profile(user):
        return {
            "name": user["name"],
            "email": user["email"],
            "aiTermsAccepted": bool(user["ai_terms_accepted_at"]),
        }

    def memory_record(row):
        return {
            "id": row["id"],
            "title": row["title"],
            "date": row["entry_date"],
            "text": row["body"],
            "content": row["content"],
            "collection": row["collection"],
            "tags": json.loads(row["tags"]),
            "aiAllowed": bool(row["ai_allowed"]),
        }

    def legacy_askers_for_owner(connection, owner_user_id):
        rows = connection.execute(
            """SELECT a.id, u.name, u.email, a.release_enabled, a.release_date,
                m.id AS memory_id
            FROM legacy_askers a
            JOIN users u ON u.id = a.asker_user_id
            LEFT JOIN legacy_memory_access x ON x.asker_id = a.id
            LEFT JOIN memories m ON m.id = x.memory_id AND m.user_id = a.owner_user_id
            WHERE a.owner_user_id = ?
            ORDER BY u.name COLLATE NOCASE, a.id, m.entry_date DESC, m.rowid DESC""",
            (owner_user_id,),
        ).fetchall()
        askers = {}
        for row in rows:
            asker = askers.setdefault(row["id"], {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"],
                "releaseEnabled": bool(row["release_enabled"]),
                "releaseDate": row["release_date"],
                "memoryIds": [],
            })
            if row["memory_id"] is not None:
                asker["memoryIds"].append(row["memory_id"])
        return list(askers.values())

    def validate_memory(body):
        if not isinstance(body, dict):
            return None, "A memory object is required."
        title = body.get("title")
        entry_date = body.get("date")
        text = body.get("text")
        collection = body.get("collection", "")
        tags = body.get("tags", [])
        legacy_asker_ids = body.get("legacyAskerIds")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            return None, "Add a title of 1 to 120 characters."
        if not isinstance(entry_date, str):
            return None, "Choose a valid memory date."
        try:
            date.fromisoformat(entry_date)
        except ValueError:
            return None, "Choose a valid memory date."
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_MEMORY_LENGTH:
            return None, f"Memory text must contain 1 to {MAX_MEMORY_LENGTH} characters."
        if not isinstance(collection, str) or len(collection) > 40:
            return None, "Collection names must be 40 characters or fewer."
        if not isinstance(tags, list) or len(tags) > 30 or any(
            not isinstance(tag, str) or len(tag) > 40 for tag in tags
        ):
            return None, "Tags must be a list of up to 30 names, each 40 characters or fewer."
        if legacy_asker_ids is not None and (
            not isinstance(legacy_asker_ids, list)
            or len(legacy_asker_ids) > 500
            or any(type(asker_id) is not int or asker_id < 1 for asker_id in legacy_asker_ids)
        ):
            return None, "Choose valid registered askers for this memory."
        return {
            "title": title.strip(),
            "date": entry_date,
            "text": text.strip(),
            "content": sanitize_content(body.get("content", "")),
            "collection": collection.strip(),
            "tags": json.dumps([tag.strip() for tag in tags if tag.strip()]),
            "ai_allowed": int(body.get("aiAllowed") is True),
            "legacy_asker_ids": (
                list(dict.fromkeys(legacy_asker_ids))
                if legacy_asker_ids is not None
                else None
            ),
        }, None

    def valid_legacy_askers(connection, owner_user_id, asker_ids):
        if asker_ids is None or not asker_ids:
            return True
        placeholders = ",".join("?" for _ in asker_ids)
        row = connection.execute(
            f"SELECT COUNT(*) AS count FROM legacy_askers WHERE owner_user_id = ? AND id IN ({placeholders})",
            (owner_user_id, *asker_ids),
        ).fetchone()
        return row["count"] == len(asker_ids)

    initialize_database()

    @app.get("/")
    def index_page():
        return send_from_directory(ROOT, "index.html")

    @app.get("/<path:page>")
    def page(page):
        if page not in PAGES:
            abort(404)
        return send_from_directory(ROOT, page)

    @app.get("/api/session")
    def get_session():
        user = current_user()
        if user is None:
            return jsonify(authenticated=False)
        return jsonify(authenticated=True, user=user_profile(user))

    @app.post("/api/signup")
    def signup():
        body = json_body()
        if body is None:
            return jsonify(error="Send signup details as JSON."), 400
        name = body.get("name")
        email = body.get("email")
        password = body.get("password")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            return jsonify(error="Enter a name of 1 to 80 characters."), 400
        if not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
            return jsonify(error="Enter a valid email address."), 400
        if not valid_password(password):
            return jsonify(error="Use at least 6 characters."), 400
        normalized_email = email.strip().lower()
        try:
            with database() as connection:
                cursor = connection.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name.strip(), normalized_email, generate_password_hash(password)),
                )
                user_id = cursor.lastrowid
                connection.execute(
                    "INSERT INTO collections (user_id, name) VALUES (?, ?)",
                    (user_id, "Little things"),
                )
        except sqlite3.IntegrityError:
            return jsonify(error="An account with this email already exists. Please sign in."), 409
        session.clear()
        session["user_id"] = user_id
        return jsonify(user={
            "name": name.strip(),
            "email": normalized_email,
            "aiTermsAccepted": False,
        }), 201

    @app.post("/api/signin")
    def signin():
        body = json_body()
        if body is None:
            return jsonify(error="Send sign-in details as JSON."), 400
        email = body.get("email")
        password = body.get("password")
        if not isinstance(email, str) or not isinstance(password, str):
            return jsonify(error="Enter your email and password."), 400
        with database() as connection:
            user = connection.execute(
                "SELECT id, name, email, password_hash, ai_terms_accepted_at FROM users WHERE email = ?",
                (email.strip().lower(),),
            ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            return jsonify(error="Email or password is incorrect."), 401
        session.clear()
        session["user_id"] = user["id"]
        session.permanent = body.get("remember") is True
        return jsonify(user=user_profile(user))

    @app.post("/api/password-reset")
    def request_password_reset():
        body = json_body()
        email = body.get("email") if body else None
        if isinstance(email, str):
            with database() as connection:
                user = connection.execute(
                    "SELECT id FROM users WHERE email = ?", (email.strip().lower(),)
                ).fetchone()
            if user is not None:
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                expires_at = int(time.time()) + RESET_TOKEN_TTL
                with database() as connection:
                    connection.execute("DELETE FROM password_resets WHERE user_id = ?", (user["id"],))
                    connection.execute(
                        "INSERT INTO password_resets (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                        (token_hash, user["id"], expires_at),
                    )
                reset_url = request.host_url.rstrip("/") + "/reset-password.html?token=" + quote(token, safe="")
                app.logger.info("Local password reset link (expires in 15 minutes): %s", reset_url)
        return jsonify(
            message="If an account exists for that email, a reset link was written to the local server console."
        )

    @app.post("/api/password-reset/confirm")
    def confirm_password_reset():
        body = json_body()
        token = body.get("token") if body else None
        password = body.get("password") if body else None
        if not isinstance(token, str) or not token or len(token) > 256:
            return jsonify(error="This reset link is invalid or expired. Request a new one."), 400
        if not valid_password(password):
            return jsonify(error="Use at least 6 characters."), 400
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with database() as connection:
            reset = connection.execute(
                "SELECT user_id FROM password_resets WHERE token_hash = ? AND expires_at > ?",
                (token_hash, int(time.time())),
            ).fetchone()
            if reset is None:
                return jsonify(error="This reset link is invalid or expired. Request a new one."), 400
            connection.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(password), reset["user_id"]),
            )
            connection.execute("DELETE FROM password_resets WHERE user_id = ?", (reset["user_id"],))
        session.clear()
        return jsonify(message="Password updated. You can now sign in.")

    @app.post("/api/signout")
    def signout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/state")
    @login_required
    def get_state():
        user = current_user()
        with database() as connection:
            memories = connection.execute(
                "SELECT * FROM memories WHERE user_id = ? ORDER BY entry_date DESC, rowid DESC",
                (user["id"],),
            ).fetchall()
            collections = connection.execute(
                "SELECT name FROM collections WHERE user_id = ? ORDER BY name COLLATE NOCASE",
                (user["id"],),
            ).fetchall()
        return jsonify(
            user=user_profile(user),
            memories=[memory_record(row) for row in memories],
            collections=[row["name"] for row in collections],
        )

    @app.put("/api/profile")
    @login_required
    def update_profile():
        body = json_body()
        name = body.get("name") if body else None
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            return jsonify(error="Enter a name of 1 to 80 characters."), 400
        user_id = session["user_id"]
        with database() as connection:
            connection.execute("UPDATE users SET name = ? WHERE id = ?", (name.strip(), user_id))
            user = connection.execute(
                "SELECT id, name, email, ai_terms_accepted_at FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        return jsonify(user=user_profile(user))

    @app.get("/api/legacy/askers")
    @login_required
    def get_legacy_askers():
        with database() as connection:
            askers = legacy_askers_for_owner(connection, session["user_id"])
        return jsonify(askers=askers)

    @app.get("/api/legacy/policy")
    @login_required
    def get_legacy_policy():
        user_id = session["user_id"]
        with database() as connection:
            memories = connection.execute(
                """SELECT id, title, entry_date FROM memories
                WHERE user_id = ? ORDER BY entry_date DESC, rowid DESC""",
                (user_id,),
            ).fetchall()
            askers = legacy_askers_for_owner(connection, user_id)
        return jsonify(
            askers=askers,
            memories=[
                {"id": row["id"], "title": row["title"], "date": row["entry_date"]}
                for row in memories
            ],
        )

    @app.post("/api/legacy/askers")
    @login_required
    def add_legacy_asker():
        body = json_body()
        email = body.get("email") if body else None
        if not isinstance(email, str) or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()
        ):
            return jsonify(error="Enter the email address of a registered MEMOIR user."), 400
        owner_user_id = session["user_id"]
        with database() as connection:
            asker = connection.execute(
                "SELECT id, name, email FROM users WHERE email = ?",
                (email.strip().lower(),),
            ).fetchone()
            if asker is None:
                return jsonify(error="No registered MEMOIR account matches that email."), 404
            if asker["id"] == owner_user_id:
                return jsonify(error="You cannot add your own account as an asker."), 400
            try:
                cursor = connection.execute(
                    """INSERT INTO legacy_askers
                    (owner_user_id, asker_user_id, created_at) VALUES (?, ?, ?)""",
                    (owner_user_id, asker["id"], int(time.time())),
                )
            except sqlite3.IntegrityError:
                return jsonify(error="This asker is already registered."), 409
        return jsonify(asker={
            "id": cursor.lastrowid,
            "name": asker["name"],
            "email": asker["email"],
            "releaseEnabled": False,
            "releaseDate": None,
            "memoryIds": [],
        }), 201

    @app.delete("/api/legacy/askers/<int:asker_id>")
    @login_required
    def revoke_legacy_asker(asker_id):
        with database() as connection:
            result = connection.execute(
                "DELETE FROM legacy_askers WHERE id = ? AND owner_user_id = ?",
                (asker_id, session["user_id"]),
            )
            if result.rowcount == 0:
                return jsonify(error="Registered asker not found."), 404
        return jsonify(ok=True)

    @app.put("/api/legacy/askers/<int:asker_id>/schedule")
    @login_required
    def update_legacy_schedule(asker_id):
        body = json_body()
        enabled = body.get("enabled") if body else None
        release_date = body.get("releaseDate") if body else None
        if not isinstance(enabled, bool):
            return jsonify(error="Choose whether scheduled release is enabled."), 400
        if release_date is not None:
            if not isinstance(release_date, str):
                return jsonify(error="Choose a valid release date."), 400
            try:
                if date.fromisoformat(release_date).isoformat() != release_date:
                    raise ValueError
            except ValueError:
                return jsonify(error="Choose a valid release date."), 400
        if enabled and release_date is None:
            return jsonify(error="Choose a release date before enabling scheduled release."), 400
        with database() as connection:
            result = connection.execute(
                """UPDATE legacy_askers SET release_enabled = ?, release_date = ?
                WHERE id = ? AND owner_user_id = ?""",
                (int(enabled), release_date, asker_id, session["user_id"]),
            )
            if result.rowcount == 0:
                return jsonify(error="Registered asker not found."), 404
        return jsonify(ok=True, releaseEnabled=enabled, releaseDate=release_date)

    @app.put("/api/legacy/askers/<int:asker_id>/access")
    @login_required
    def update_legacy_memory_access(asker_id):
        body = json_body()
        memory_ids = body.get("memoryIds") if body else None
        if (
            not isinstance(memory_ids, list)
            or len(memory_ids) > 5000
            or any(not isinstance(memory_id, str) or not memory_id.strip() for memory_id in memory_ids)
        ):
            return jsonify(error="Choose a valid list of memories to share."), 400
        memory_ids = list(dict.fromkeys(memory_ids))
        owner_user_id = session["user_id"]
        with database() as connection:
            asker = connection.execute(
                "SELECT id FROM legacy_askers WHERE id = ? AND owner_user_id = ?",
                (asker_id, owner_user_id),
            ).fetchone()
            if asker is None:
                return jsonify(error="Registered asker not found."), 404
            if memory_ids:
                placeholders = ",".join("?" for _ in memory_ids)
                owned_memories = connection.execute(
                    f"SELECT COUNT(*) AS count FROM memories WHERE user_id = ? AND id IN ({placeholders})",
                    (owner_user_id, *memory_ids),
                ).fetchone()
                if owned_memories["count"] != len(memory_ids):
                    return jsonify(error="One or more selected memories are unavailable."), 400
            connection.execute(
                "DELETE FROM legacy_memory_access WHERE asker_id = ?", (asker_id,)
            )
            connection.executemany(
                "INSERT INTO legacy_memory_access (memory_id, asker_id) VALUES (?, ?)",
                [(memory_id, asker_id) for memory_id in memory_ids],
            )
        return jsonify(ok=True, memoryIds=memory_ids)

    @app.get("/api/legacy/shared")
    @login_required
    def get_legacy_shared_memories():
        with database() as connection:
            memories = connection.execute(
                """SELECT m.id, m.title, m.entry_date, m.body, u.name AS owner_name
                FROM legacy_askers a
                JOIN legacy_memory_access x ON x.asker_id = a.id
                JOIN memories m ON m.id = x.memory_id AND m.user_id = a.owner_user_id
                JOIN users u ON u.id = a.owner_user_id
                WHERE a.asker_user_id = ?
                    AND (a.release_enabled = 0 OR a.release_date <= ?)
                ORDER BY m.entry_date DESC, m.rowid DESC""",
                (session["user_id"], date.today().isoformat()),
            ).fetchall()
        return jsonify(memories=[
            {
                "id": row["id"],
                "title": row["title"],
                "date": row["entry_date"],
                "text": row["body"],
                "ownerName": row["owner_name"],
            }
            for row in memories
        ])

    @app.post("/api/ai/terms-consent")
    @login_required
    def accept_ai_terms():
        body = json_body()
        if body is None or body.get("accepted") is not True:
            return jsonify(error="Confirm that you understand the Memoir AI limitations."), 400
        with database() as connection:
            connection.execute(
                "UPDATE users SET ai_terms_accepted_at = ? WHERE id = ?",
                (int(time.time()), session["user_id"]),
            )
        return jsonify(accepted=True)

    @app.post("/api/collections")
    @login_required
    def create_collection():
        body = json_body()
        name = body.get("name") if body else None
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            return jsonify(error="Enter a collection name of 1 to 40 characters."), 400
        user_id = session["user_id"]
        with database() as connection:
            existing = connection.execute(
                "SELECT 1 FROM collections WHERE user_id = ? AND name = ? COLLATE NOCASE",
                (user_id, name.strip()),
            ).fetchone()
            if existing:
                return jsonify(error="This collection already exists."), 409
            connection.execute(
                "INSERT INTO collections (user_id, name) VALUES (?, ?)",
                (user_id, name.strip()),
            )
        return jsonify(name=name.strip()), 201

    @app.post("/api/memories")
    @login_required
    def create_memory():
        memory, error_message = validate_memory(json_body())
        if error_message:
            return jsonify(error=error_message), 400
        memory_id = str(uuid.uuid4())
        user_id = session["user_id"]
        with database() as connection:
            if not valid_legacy_askers(connection, user_id, memory["legacy_asker_ids"]):
                return jsonify(error="One or more selected askers are no longer available."), 400
            if memory["collection"]:
                connection.execute(
                    "INSERT OR IGNORE INTO collections (user_id, name) VALUES (?, ?)",
                    (user_id, memory["collection"]),
                )
            connection.execute(
                """INSERT INTO memories
                (id, user_id, title, entry_date, body, content, collection, tags, ai_allowed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    memory_id,
                    user_id,
                    memory["title"],
                    memory["date"],
                    memory["text"],
                    memory["content"],
                    memory["collection"],
                    memory["tags"],
                    memory["ai_allowed"],
                ),
            )
            connection.executemany(
                "INSERT INTO legacy_memory_access (memory_id, asker_id) VALUES (?, ?)",
                [(memory_id, asker_id) for asker_id in memory["legacy_asker_ids"] or []],
            )
        return jsonify(id=memory_id), 201

    @app.put("/api/memories/<memory_id>")
    @login_required
    def update_memory(memory_id):
        memory, error_message = validate_memory(json_body())
        if error_message:
            return jsonify(error=error_message), 400
        user_id = session["user_id"]
        with database() as connection:
            existing = connection.execute(
                "SELECT id FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id)
            ).fetchone()
            if existing is None:
                return jsonify(error="Memory not found."), 404
            if not valid_legacy_askers(connection, user_id, memory["legacy_asker_ids"]):
                return jsonify(error="One or more selected askers are no longer available."), 400
            if memory["collection"]:
                connection.execute(
                    "INSERT OR IGNORE INTO collections (user_id, name) VALUES (?, ?)",
                    (user_id, memory["collection"]),
                )
            connection.execute(
                """UPDATE memories SET title = ?, entry_date = ?, body = ?, content = ?,
                collection = ?, tags = ?, ai_allowed = ? WHERE id = ? AND user_id = ?""",
                (
                    memory["title"],
                    memory["date"],
                    memory["text"],
                    memory["content"],
                    memory["collection"],
                    memory["tags"],
                    memory["ai_allowed"],
                    memory_id,
                    user_id,
                ),
            )
            if memory["legacy_asker_ids"] is not None:
                connection.execute(
                    "DELETE FROM legacy_memory_access WHERE memory_id = ?", (memory_id,)
                )
                connection.executemany(
                    "INSERT INTO legacy_memory_access (memory_id, asker_id) VALUES (?, ?)",
                    [(memory_id, asker_id) for asker_id in memory["legacy_asker_ids"]],
                )
        return jsonify(ok=True)

    @app.delete("/api/memories/<memory_id>")
    @login_required
    def delete_memory(memory_id):
        with database() as connection:
            cursor = connection.execute(
                "DELETE FROM memories WHERE id = ? AND user_id = ?",
                (memory_id, session["user_id"]),
            )
            if cursor.rowcount == 0:
                return jsonify(error="Memory not found."), 404
        return jsonify(ok=True)

    @app.post("/api/ai/guided-writing")
    @login_required
    def ai_guided_writing():
        body = json_body()
        if body is None:
            return jsonify(error="Send the idea as JSON, or leave it blank."), 400
        idea = body.get("idea", "")
        mode = body.get("mode", "feelings")
        if not isinstance(idea, str):
            return jsonify(error="Your idea must be text."), 400
        if len(idea) > MAX_GUIDED_IDEA_LENGTH:
            return jsonify(error=f"Ideas must be {MAX_GUIDED_IDEA_LENGTH} characters or fewer."), 400
        if not isinstance(mode, str) or mode not in {"feelings", "advice"}:
            return jsonify(error="Choose feelings or advice for Guided Writing."), 400
        idea = idea.strip()
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            return jsonify(error="Gemini is not configured. Set GEMINI_API_KEY in the server environment."), 503
        mode_instruction = (
            "For writing_prompt, ask one gentle open-ended question that helps the user notice or name "
            "what they feel. Do not give advice or tell them what they should do."
            if mode == "feelings"
            else "For writing_prompt, offer brief, supportive, practical advice directly to the user, "
            "based only on the supplied idea. If no idea was supplied, ask what situation they want "
            "advice about instead of inventing one."
        )
        prompt = (
            "You are a gentle memoir writing guide. Return one JSON object with exactly two string "
            "properties: writing_prompt and expanded_idea. Do not claim to know the user's life or "
            "invent autobiographical facts. "
            f"{mode_instruction} "
            "For expanded_idea, expand only the supplied idea in 2-4 editable sentences and write in "
            "the user's first-person voice (I/me/my), not as an outside narrator or by addressing "
            "the user as 'you'. Express feelings only when the idea supports them; otherwise use "
            "open phrasing or placeholders instead of inventing a specific emotion. If no idea was "
            "supplied, use a short optional first-person starter with placeholders for personal details. "
            "Keep both fields concise.\n\n"
            f"Selected mode: {mode}\n"
            f"User's idea (the only user-specific material for this request):\n{idea or '(No idea supplied)'}"
        )
        client = app.config.get("GENAI_CLIENT") or genai.Client(api_key=api_key)
        try:
            response = client.models.generate_content(
                model=app.config["GEMINI_MODEL"],
                contents=prompt,
                config=genai.types.GenerateContentConfig(response_mime_type="application/json"),
            )
        except errors.APIError:
            app.logger.exception("Gemini guided-writing request failed")
            return jsonify(error="Gemini could not complete the request. Check the server logs and API configuration."), 502
        if not response.text:
            return jsonify(error="Gemini returned an empty guided-writing response."), 502
        try:
            suggestions = json.loads(response.text)
        except json.JSONDecodeError:
            app.logger.error("Gemini returned invalid JSON for guided writing")
            return jsonify(error="Gemini returned an invalid guided-writing response. Please try again."), 502
        if not isinstance(suggestions, dict):
            return jsonify(error="Gemini returned an invalid guided-writing response. Please try again."), 502
        writing_prompt = suggestions.get("writing_prompt")
        expanded_idea = suggestions.get("expanded_idea")
        if any(
            not isinstance(value, str) or not value.strip() or len(value) > MAX_GUIDED_RESPONSE_LENGTH
            for value in (writing_prompt, expanded_idea)
        ):
            return jsonify(error="Gemini returned an invalid guided-writing response. Please try again."), 502
        return jsonify(
            writing_prompt=writing_prompt.strip(),
            expanded_idea=expanded_idea.strip(),
        )

    @app.post("/api/ai/reflection")
    @login_required
    def ai_reflection():
        body = json_body()
        prompt_type = body.get("prompt") if body else None
        memory_id = body.get("memoryId") if body else None
        collection = body.get("collection") if body else None
        if not isinstance(prompt_type, str) or not prompt_type.strip() or len(prompt_type.strip()) > 500:
            return jsonify(error="Enter a question of 1 to 500 characters."), 400
        if memory_id is not None and (not isinstance(memory_id, str) or not memory_id.strip()):
            return jsonify(error="Choose a valid memory to reflect on."), 400
        if collection is not None and (
            not isinstance(collection, str) or not collection.strip() or len(collection.strip()) > 40
        ):
            return jsonify(error="Choose a valid collection to reflect on."), 400
        if memory_id is not None and collection is not None:
            return jsonify(error="Choose either a memory or a collection to reflect on."), 400
        with database() as connection:
            user = connection.execute(
                "SELECT ai_terms_accepted_at FROM users WHERE id = ?",
                (session["user_id"],),
            ).fetchone()
            if user is None or not user["ai_terms_accepted_at"]:
                return jsonify(error="Review and accept the Memoir AI limitations before continuing."), 403
            if memory_id is not None:
                selected_memory = connection.execute(
                    """SELECT title, entry_date, body FROM memories
                    WHERE id = ? AND user_id = ? AND ai_allowed = 1""",
                    (memory_id, session["user_id"]),
                ).fetchone()
                memories = [selected_memory] if selected_memory else []
            elif collection is not None:
                memories = connection.execute(
                    """SELECT title, entry_date, body FROM memories
                    WHERE user_id = ? AND ai_allowed = 1 AND collection = ?
                    ORDER BY entry_date DESC, rowid DESC LIMIT 3""",
                    (session["user_id"], collection.strip()),
                ).fetchall()
            else:
                memories = connection.execute(
                    """SELECT title, entry_date, body FROM memories
                    WHERE user_id = ? AND ai_allowed = 1
                    ORDER BY entry_date DESC, rowid DESC LIMIT 3""",
                    (session["user_id"],),
                ).fetchall()
        if memory_id is not None and not memories:
            return jsonify(error="This memory has not been shared with Memoir AI."), 403
        if not memories:
            return jsonify(
                answer="No memories are currently shared with Memoir AI. Edit a memory and choose “Allow Memoir AI” to include it.",
                sources=[],
            )
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            return jsonify(error="Gemini is not configured. Set GEMINI_API_KEY in the server environment."), 503
        context = "\n\n".join(
            f"Memory: {row['title']} ({row['entry_date']})\n{row['body']}" for row in memories
        )
        prompt = (
            "You are Memoir AI, a gentle reflection assistant. Use only the user-provided memories "
            "below. Do not invent events or claim certainty. Reflect briefly and distinguish "
            "interpretation from facts.\n\n"
            f"User's question: {REFLECTION_PROMPTS.get(prompt_type, prompt_type.strip())}\n\n"
            f"Memories explicitly shared with Memoir AI:\n{context}"
        )
        client = app.config.get("GENAI_CLIENT") or genai.Client(api_key=api_key)
        try:
            response = client.models.generate_content(
                model=app.config["GEMINI_MODEL"],
                contents=prompt,
            )
        except errors.APIError:
            app.logger.exception("Gemini request failed")
            return jsonify(error="Gemini could not complete the request. Check the server logs and API configuration."), 502
        if not response.text:
            return jsonify(error="Gemini returned an empty response."), 502
        return jsonify(
            answer=response.text,
            sources=[{"title": row["title"], "date": row["entry_date"]} for row in memories],
        )

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("MEMOIR_PORT", "5000")), debug=False)
