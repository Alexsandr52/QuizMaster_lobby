import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware


BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "quizmaster.sqlite3"))
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin")
SESSION_SECRET = os.getenv("SESSION_SECRET", "quizmaster-local-session-secret")
FAVICON_PATH = BASE_DIR / "app" / "static" / "favicon.svg"

templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))


@contextmanager
def db_connection() -> Iterator[sqlite3.Connection]:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                score INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS score_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id INTEGER NOT NULL,
                delta INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (team_id) REFERENCES teams (id) ON DELETE CASCADE
            )
            """
        )
        conn.commit()


def list_teams() -> list[dict]:
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, name, score, created_at
            FROM teams
            ORDER BY score DESC, name COLLATE NOCASE ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_recent_events(limit: int = 12) -> list[dict]:
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT score_events.id,
                   score_events.delta,
                   score_events.reason,
                   score_events.created_at,
                   teams.name AS team_name
            FROM score_events
            JOIN teams ON teams.id = score_events.team_id
            ORDER BY score_events.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def add_team(name: str) -> tuple[bool, str]:
    clean_name = " ".join(name.strip().split())[:80]
    if not clean_name:
        return False, "Введите название команды."

    try:
        with db_connection() as conn:
            conn.execute("INSERT INTO teams (name) VALUES (?)", (clean_name,))
            conn.commit()
    except sqlite3.IntegrityError:
        return False, "Команда с таким названием уже есть."

    return True, f"Команда «{clean_name}» добавлена."


def change_team_score(team_id: int, delta: int, reason: str) -> tuple[bool, str]:
    reason = " ".join(reason.strip().split())[:120]
    with db_connection() as conn:
        team = conn.execute("SELECT id, name FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            return False, "Команда не найдена."

        conn.execute("UPDATE teams SET score = score + ? WHERE id = ?", (delta, team_id))
        conn.execute(
            "INSERT INTO score_events (team_id, delta, reason) VALUES (?, ?, ?)",
            (team_id, delta, reason),
        )
        conn.commit()

    sign = "+" if delta > 0 else ""
    return True, f"{team['name']}: {sign}{delta} баллов."


def set_team_score(team_id: int, score: int) -> tuple[bool, str]:
    with db_connection() as conn:
        team = conn.execute("SELECT id, name, score FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            return False, "Команда не найдена."

        delta = score - int(team["score"])
        conn.execute("UPDATE teams SET score = ? WHERE id = ?", (score, team_id))
        conn.execute(
            "INSERT INTO score_events (team_id, delta, reason) VALUES (?, ?, ?)",
            (team_id, delta, "Ручная установка"),
        )
        conn.commit()

    return True, f"{team['name']}: выставлено {score}."


def delete_team(team_id: int) -> tuple[bool, str]:
    with db_connection() as conn:
        team = conn.execute("SELECT id, name FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            return False, "Команда не найдена."

        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))
        conn.commit()

    return True, f"Команда «{team['name']}» удалена."


def reset_scores() -> tuple[bool, str]:
    with db_connection() as conn:
        teams = conn.execute("SELECT id, score FROM teams").fetchall()
        for team in teams:
            if int(team["score"]) != 0:
                conn.execute(
                    "INSERT INTO score_events (team_id, delta, reason) VALUES (?, ?, ?)",
                    (team["id"], -int(team["score"]), "Сброс баллов"),
                )
        conn.execute("UPDATE teams SET score = 0")
        conn.commit()

    return True, "Баллы всех команд сброшены."


def parse_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def admin_required(request: Request) -> None:
    if not request.session.get("is_admin"):
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/admin/login"},
        )


def redirect_to(path: str, **params: str) -> RedirectResponse:
    clean_params = {key: value for key, value in params.items() if value}
    target = path
    if clean_params:
        target = f"{path}?{urlencode(clean_params)}"
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="QuizMaster", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=False,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(FAVICON_PATH, media_type="image/svg+xml")


@app.get("/", response_class=HTMLResponse)
def scoreboard(request: Request):
    return templates.TemplateResponse(
        request,
        "scoreboard.html",
        {
            "request": request,
            "teams": list_teams(),
            "updated_at": datetime.now().strftime("%H:%M:%S"),
        },
    )


@app.get("/admin/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("is_admin"):
        return redirect_to("/admin")
    return templates.TemplateResponse(
        request,
        "login.html",
        {"request": request, "error": request.query_params.get("error", "")},
    )


@app.post("/admin/login")
def login(request: Request, password: str = Form(...)):
    if password != ADMIN_PASSWORD:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": "Неверный пароль."},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    request.session["is_admin"] = True
    return redirect_to("/admin", notice="Вход выполнен.")


@app.post("/admin/logout")
def logout(request: Request):
    request.session.clear()
    return redirect_to("/admin/login")


@app.get("/admin", response_class=HTMLResponse)
def admin_panel(request: Request):
    if not request.session.get("is_admin"):
        return redirect_to("/admin/login")

    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "request": request,
            "teams": list_teams(),
            "events": list_recent_events(),
            "notice": request.query_params.get("notice", ""),
            "error": request.query_params.get("error", ""),
        },
    )


@app.post("/admin/teams")
def create_team(request: Request, name: str = Form(...)):
    admin_required(request)
    ok, message = add_team(name)
    if not ok:
        return redirect_to("/admin", error=message)
    return redirect_to("/admin", notice=message)


@app.post("/admin/teams/{team_id}/add")
def add_score(
    request: Request,
    team_id: int,
    delta: str = Form(...),
    reason: str = Form(""),
):
    admin_required(request)
    parsed_delta = parse_int(delta)
    if parsed_delta is None:
        return redirect_to("/admin", error="Введите число баллов.")
    if parsed_delta == 0:
        return redirect_to("/admin", error="Изменение на 0 не нужно.")

    ok, message = change_team_score(team_id, parsed_delta, reason)
    if not ok:
        return redirect_to("/admin", error=message)
    return redirect_to("/admin", notice=message)


@app.post("/admin/teams/{team_id}/set")
def set_score(request: Request, team_id: int, score: str = Form(...)):
    admin_required(request)
    parsed_score = parse_int(score)
    if parsed_score is None:
        return redirect_to("/admin", error="Введите итоговый счет числом.")

    ok, message = set_team_score(team_id, parsed_score)
    if not ok:
        return redirect_to("/admin", error=message)
    return redirect_to("/admin", notice=message)


@app.post("/admin/teams/{team_id}/delete")
def remove_team(request: Request, team_id: int):
    admin_required(request)
    ok, message = delete_team(team_id)
    if not ok:
        return redirect_to("/admin", error=message)
    return redirect_to("/admin", notice=message)


@app.post("/admin/reset-scores")
def reset_all_scores(request: Request):
    admin_required(request)
    ok, message = reset_scores()
    if not ok:
        return redirect_to("/admin", error=message)
    return redirect_to("/admin", notice=message)
