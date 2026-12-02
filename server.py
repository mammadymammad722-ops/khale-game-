"""Small HTTPS-hosted backend for secure Telegram HTML5 Game score submission."""
import base64
import hashlib
import hmac
import os
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SIGNING_SECRET = os.getenv("GAME_SIGNING_SECRET", "").strip()
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

app = FastAPI(title="KHALE Game Backend", docs_url=None, redoc_url=None)


class ScoreRequest(BaseModel):
    launch: str = Field(min_length=20, max_length=1000)
    score: int = Field(ge=0, le=500)


def verify_launch_token(token: str):
    if not SIGNING_SECRET or len(SIGNING_SECRET) < 32:
        raise HTTPException(status_code=503, detail="Server score signing key is not configured")
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        user_text, chat_text, message_text, expires_text, signature = decoded.split(".")
        payload = ".".join((user_text, chat_text, message_text, expires_text))
        expected = hmac.new(
            SIGNING_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("bad signature")
        user_id, chat_id, message_id, expires = map(
            int, (user_text, chat_text, message_text, expires_text)
        )
        now = int(time.time())
        if expires < now or expires > now + 7500:
            raise ValueError("expired or invalid token")
        if user_id <= 0 or message_id <= 0:
            raise ValueError("invalid identifiers")
        return user_id, chat_id, message_id
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired game session")


@app.get("/")
async def game_page():
    return FileResponse(ROOT / "index.html", media_type="text/html")


@app.get("/health")
async def health():
    return {"ok": True, "service": "khale-game"}


@app.post("/api/score")
async def submit_score(payload: ScoreRequest):
    if not BOT_TOKEN:
        raise HTTPException(status_code=503, detail="Bot token is not configured on the game server")

    user_id, chat_id, message_id = verify_launch_token(payload.launch)
    form = {
        "user_id": user_id,
        "chat_id": chat_id,
        "message_id": message_id,
        "score": payload.score,
        "disable_edit_message": "false",
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(f"{TELEGRAM_API}/setGameScore", data=form)
            result = response.json()
    except Exception:
        raise HTTPException(status_code=502, detail="Could not contact Telegram Bot API")

    if result.get("ok"):
        return {"ok": True, "message": "score_saved"}

    description = str(result.get("description", ""))
    # Telegram rejects scores that do not beat the user's current best score.
    if "SCORE_NOT_MODIFIED" in description or "not higher" in description.lower():
        return {"ok": True, "message": "existing_record_is_better"}

    raise HTTPException(status_code=502, detail=description or "Telegram rejected the score")
