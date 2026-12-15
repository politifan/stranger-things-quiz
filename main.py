import json
import mimetypes
import os
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time
from urllib.error import URLError
from urllib.request import Request as ApiRequest, urlopen

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
QUIZ = json.loads((ROOT / "quiz.json").read_text(encoding="utf-8"))
mimetypes.add_type("image/webp", ".webp")

SETTINGS = {
    key: os.getenv(key, "").strip()
    for key in ("SITE_ANNOUNCEMENT", "SITE_EVENT", "SITE_RESULT_NOTE", "SITE_CONTACT")
}
SHOW_ID = os.getenv("TVMAZE_SHOW_ID", "").strip()
TVMAZE_ENABLED = SHOW_ID.isascii() and SHOW_ID.isdecimal() and 0 < len(SHOW_ID) <= 9
show_lock = Lock()
show_expires = 0.0
show_cache = None


DATABASE = ROOT / "hawkins.sqlite3"
SESSION_AGE = 30 * 24 * 3600


@asynccontextmanager
async def lifespan(app: FastAPI):
    with closing(sqlite3.connect(DATABASE)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, nickname TEXT UNIQUE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS results (
                user_id INTEGER NOT NULL REFERENCES users, attempt TEXT NOT NULL,
                winner TEXT NOT NULL, runner_up TEXT NOT NULL,
                created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                PRIMARY KEY (user_id, attempt)
            );
        """)
    yield


app = FastAPI(title="Хокинс · Психологический портрет", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")


def database():
    with closing(sqlite3.connect(DATABASE, check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def current_user(request: Request, db=Depends(database)):
    user = db.execute(
        """SELECT users.id, users.name FROM sessions JOIN users ON users.id = user_id
           WHERE token = ? AND expires > ?""",
        (request.cookies.get("hawkins"), time()),
    ).fetchone()
    return dict(user) if user else None


class Account(BaseModel):
    name: str = Field(max_length=40)


def start_session(db, response, user):
    token = token_urlsafe()
    db.execute("DELETE FROM sessions WHERE expires <= ?", (time(),))
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token, user["id"], int(time()) + SESSION_AGE))
    response.set_cookie("hawkins", token, httponly=True, samesite="lax", max_age=SESSION_AGE)
    return user


@app.post("/api/register", status_code=201)
def register(account: Account, response: Response, db=Depends(database)):
    name = account.name.strip()
    if not name:
        raise HTTPException(400, "Введи никнейм.")
    with db:
        row = db.execute(
            "INSERT INTO users (name, nickname) VALUES (?, ?) ON CONFLICT(nickname) DO NOTHING",
            (name, name.casefold()),
        )
        if not row.rowcount:
            raise HTTPException(409, "Никнейм занят. Войди или выбери другой.")
        return start_session(db, response, {"id": row.lastrowid, "name": name})


@app.post("/api/login")
def login(account: Account, response: Response, db=Depends(database)):
    user = db.execute(
        "SELECT id, name FROM users WHERE nickname = ?", (account.name.strip().casefold(),)
    ).fetchone()
    if not user:
        raise HTTPException(404, "Такого профиля пока нет. Зарегистрируйся.")
    with db:
        return start_session(db, response, dict(user))


@app.post("/api/logout")
def logout(request: Request, response: Response, db=Depends(database)):
    with db:
        db.execute("DELETE FROM sessions WHERE token = ?", (request.cookies.get("hawkins"),))
    response.delete_cookie("hawkins")
    return {"ok": True}


class Result(BaseModel):
    attempt: str = Field(min_length=1, max_length=64)
    user_id: int
    winner: str
    runner_up: str


@app.post("/api/results")
def save_result(result: Result, user=Depends(current_user), db=Depends(database)):
    # A different profile may have signed in from another tab.
    if not user or user["id"] != result.user_id:
        raise HTTPException(401, "Профиль изменился. Обнови страницу.")
    pair = {result.winner, result.runner_up}
    if len(pair) != 2 or not pair.issubset(QUIZ["profiles"]):
        raise HTTPException(400, "Неизвестный результат.")
    with db:
        db.execute(
            """INSERT INTO results (user_id, attempt, winner, runner_up) VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, attempt) DO NOTHING""",
            (user["id"], result.attempt, result.winner, result.runner_up),
        )
    return {"ok": True}


@app.get("/api/profile")
def profile(response: Response, user=Depends(current_user), db=Depends(database)):
    response.headers["Cache-Control"] = "no-store"
    if not user:
        raise HTTPException(401, "Войди в профиль.")
    rows = db.execute(
        """SELECT winner, runner_up, created_at FROM results
           WHERE user_id = ? ORDER BY created_at DESC, rowid DESC""",
        (user["id"],),
    )
    return {**user, "results": [dict(row) for row in rows]}


@app.get("/", response_class=HTMLResponse)
def homepage(request: Request, user=Depends(current_user)):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"quiz": QUIZ, "settings": SETTINGS, "show_enabled": TVMAZE_ENABLED, "user": user},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/show")
def show_metadata():
    global show_cache, show_expires
    if not TVMAZE_ENABLED:
        return {"available": False}

    with show_lock:
        if monotonic() < show_expires:
            return show_cache

        show_cache = {"available": False}
        show_expires = monotonic() + 60
        try:
            request = ApiRequest(
                f"https://api.tvmaze.com/shows/{int(SHOW_ID)}",
                headers={"User-Agent": "HawkinsPersonalityQuiz/1.0"},
            )
            with urlopen(request, timeout=3) as response:
                payload = json.loads(response.read(262_144))
            show_cache = {
                "available": True,
                "name": payload["name"],
                "premiered": payload.get("premiered"),
                "rating": payload.get("rating", {}).get("average"),
                "url": f"https://www.tvmaze.com/shows/{int(SHOW_ID)}",
            }
            show_expires = monotonic() + 3600
        except (URLError, TimeoutError, ValueError, TypeError, KeyError, AttributeError):
            pass

        return show_cache
