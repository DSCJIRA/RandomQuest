
import json
import os
import random
import secrets
import sqlite3
import time
from fastapi import FastAPI, HTTPException, Header
from dotenv import load_dotenv

load_dotenv()
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "missions.db"
MISSION_PATH = BASE_DIR / "mission.json"

TIMEOUT = 60

with open(MISSION_PATH, "r", encoding="utf-8") as f:
    MISSIONS = json.load(f)

MISSION_BY_ID = {m["id"]: m for m in MISSIONS}

app = FastAPI(title="Random Quest")

app.mount(
    "/static",
    StaticFiles(directory=BASE_DIR / "static"),
    name="static"
)


@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS groups (
            group_code TEXT PRIMARY KEY,
            group_name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS invites (
            token TEXT PRIMARY KEY,
            group_code TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS members (
            group_code TEXT NOT NULL,
            user_id TEXT NOT NULL,
            nickname TEXT NOT NULL,
            PRIMARY KEY (group_code, user_id)
        );

        CREATE TABLE IF NOT EXISTS used (
            group_code TEXT NOT NULL,
            mission_id INTEGER NOT NULL,
            user_id TEXT NOT NULL,
            nickname TEXT NOT NULL,
            created_at REAL NOT NULL,
            PRIMARY KEY (group_code, mission_id)
        );

        CREATE TABLE IF NOT EXISTS pending (
            group_code TEXT NOT NULL,
            user_id TEXT NOT NULL,
            first_id INTEGER NOT NULL,
            second_id INTEGER NOT NULL,
            expires REAL NOT NULL,
            PRIMARY KEY (group_code, user_id)
        );
        """)


init_db()
ADMIN_TOKEN = os.getenv("RQ_ADMIN_TOKEN", "")

class GroupRequest(BaseModel):
    group_name: str = Field(min_length=1, max_length=40)


class DrawRequest(BaseModel):
    group_code: str
    user_id: str
    nickname: str = Field(min_length=1, max_length=20)


class ChooseRequest(BaseModel):
    group_code: str
    user_id: str
    choice: int


class JoinRequest(BaseModel):
    user_id: str
    nickname: str = Field(min_length=1, max_length=20)


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/join/{token}")
def invite_page(token: str):
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.post("/api/groups")
def create_group(req: GroupRequest):
    group_code = secrets.token_hex(4).upper()
    token = secrets.token_urlsafe(20)

    with connect() as con:
        con.execute(
            "INSERT INTO groups VALUES (?, ?)",
            (group_code, req.group_name)
        )
        con.execute(
            "INSERT INTO invites VALUES (?, ?)",
            (token, group_code)
        )

    return {
        "group_name": req.group_name,
        "group_code": group_code,
        "invite_url": f"/join/{token}"
    }


@app.post("/api/join/{token}")
def join_group(token: str, req: JoinRequest):
    with connect() as con:
        invite = con.execute(
            "SELECT group_code FROM invites WHERE token=?",
            (token,)
        ).fetchone()

        if not invite:
            raise HTTPException(404, "초대 링크가 유효하지 않습니다.")

        group_code = invite["group_code"]

        con.execute(
            """INSERT INTO members
               (group_code, user_id, nickname)
               VALUES (?, ?, ?)
               ON CONFLICT(group_code, user_id)
               DO UPDATE SET nickname=excluded.nickname""",
            (group_code, req.user_id, req.nickname)
        )

        group = con.execute(
            "SELECT group_name FROM groups WHERE group_code=?",
            (group_code,)
        ).fetchone()

    return {
        "group_code": group_code,
        "group_name": group["group_name"]
    }


@app.post("/api/draw")
def draw(req: DrawRequest):
    if len(MISSIONS) < 2:
        raise HTTPException(400, "미션이 2개 이상 필요합니다.")

    now = time.time()

    with connect() as con:
        con.execute("BEGIN IMMEDIATE")

        member = con.execute(
            """SELECT 1 FROM members
               WHERE group_code=? AND user_id=?""",
            (req.group_code, req.user_id)
        ).fetchone()

        if not member:
            raise HTTPException(403, "그룹에 먼저 참여해 주세요.")

        con.execute(
            "DELETE FROM pending WHERE expires < ?",
            (now,)
        )

        old = con.execute(
            """SELECT * FROM pending
               WHERE group_code=? AND user_id=?""",
            (req.group_code, req.user_id)
        ).fetchone()

        if old:
            raise HTTPException(409, "이미 진행 중인 추첨이 있습니다.")

        used = {
            row["mission_id"]
            for row in con.execute(
                "SELECT mission_id FROM used WHERE group_code=?",
                (req.group_code,)
            )
        }

        reserved = set()
        for row in con.execute(
            """SELECT first_id, second_id FROM pending
               WHERE group_code=?""",
            (req.group_code,)
        ):
            reserved.add(row["first_id"])
            reserved.add(row["second_id"])

        available = [
            m for m in MISSIONS
            if m["id"] not in used and m["id"] not in reserved
        ]

        if len(available) < 2:
            if reserved:
                raise HTTPException(
                    409, "다른 친구가 미션을 선택 중입니다. 잠시 후 다시 시도해 주세요."
                )

            con.execute(
                "DELETE FROM used WHERE group_code=?",
                (req.group_code,)
            )
            available = MISSIONS.copy()

        if len(available) < 2:
            raise HTTPException(409, "추첨 가능한 미션이 부족합니다.")

        selected = random.sample(available, 2)

        con.execute(
            "INSERT INTO pending VALUES (?, ?, ?, ?, ?)",
            (
                req.group_code,
                req.user_id,
                selected[0]["id"],
                selected[1]["id"],
                now + TIMEOUT
            )
        )

    return {
        "first": selected[0],
        "second": selected[1],
        "expires_in": TIMEOUT
    }


@app.post("/api/choose")
def choose(req: ChooseRequest):
    if req.choice not in (1, 2):
        raise HTTPException(400, "선택값은 1 또는 2여야 합니다.")

    now = time.time()

    with connect() as con:
        con.execute("BEGIN IMMEDIATE")

        pending = con.execute(
            """SELECT * FROM pending
               WHERE group_code=? AND user_id=?""",
            (req.group_code, req.user_id)
        ).fetchone()

        if not pending:
            raise HTTPException(404, "선택 정보가 없습니다.")

        if pending["expires"] < now:
            con.execute(
                "DELETE FROM pending WHERE group_code=? AND user_id=?",
                (req.group_code, req.user_id)
            )
            raise HTTPException(410, "선택 시간이 만료되었습니다.")

        mission_id = (
            pending["first_id"]
            if req.choice == 1
            else pending["second_id"]
        )

        member = con.execute(
            """SELECT nickname FROM members
               WHERE group_code=? AND user_id=?""",
            (req.group_code, req.user_id)
        ).fetchone()

        if not member:
            raise HTTPException(403, "그룹 참여 정보를 찾을 수 없습니다.")

        con.execute(
            """INSERT INTO used
               VALUES (?, ?, ?, ?, ?)""",
            (
                req.group_code,
                mission_id,
                req.user_id,
                member["nickname"],
                now
            )
        )

        con.execute(
            "DELETE FROM pending WHERE group_code=? AND user_id=?",
            (req.group_code, req.user_id)
        )

    return {
        "status": "confirmed",
        "mission": MISSION_BY_ID[mission_id],
        "nickname": member["nickname"]
    }


@app.get("/api/history/{group_code}")
def history(group_code: str):
    with connect() as con:
        group = con.execute(
            "SELECT group_name FROM groups WHERE group_code=?",
            (group_code,)
        ).fetchone()

        if not group:
            raise HTTPException(404, "그룹을 찾을 수 없습니다.")

        rows = con.execute(
            """SELECT mission_id, nickname, created_at
               FROM used WHERE group_code=?
               ORDER BY created_at DESC""",
            (group_code,)
        ).fetchall()

    return {
        "group_name": group["group_name"],
        "missions": [
            {
                **MISSION_BY_ID[row["mission_id"]],
                "nickname": row["nickname"],
                "created_at": row["created_at"]
            }
            for row in rows
            if row["mission_id"] in MISSION_BY_ID
        ]
    }

@app.post("/api/reset/{group_code}")
def reset_group(
    group_code: str,
    admin_token: str = Header(default="", alias="X-Admin-Token")
):
    if not ADMIN_TOKEN:
        raise HTTPException(
            503,
            "관리자 비밀번호가 서버에 설정되지 않았습니다."
        )

    if not secrets.compare_digest(admin_token, ADMIN_TOKEN):
        raise HTTPException(403, "관리자 비밀번호가 올바르지 않습니다.")

    with connect() as con:
        group = con.execute(
            "SELECT group_code FROM groups WHERE group_code=?",
            (group_code,)
        ).fetchone()

        if not group:
            raise HTTPException(404, "그룹을 찾을 수 없습니다.")

        con.execute(
            "DELETE FROM used WHERE group_code=?",
            (group_code,)
        )

        con.execute(
            "DELETE FROM pending WHERE group_code=?",
            (group_code,)
        )

    return {
        "status": "success",
        "message": "그룹 미션 기록과 진행 중인 추첨이 초기화되었습니다."
    }
