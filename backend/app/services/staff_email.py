"""Staff login changes only. No registration proofs or console delivery."""
import hashlib
import hmac
import secrets

import httpx
from fastapi import HTTPException

from app.core.config import get_settings
from app.core.security import security_redis


def enabled() -> bool:
    cfg = get_settings()
    return bool(cfg.STAFF_EMAIL_CHANGES and cfg.BREVO_API_KEY.strip()
                and "@" in cfg.BREVO_SENDER_EMAIL and not cfg.BREVO_SENDER_EMAIL.endswith(".local"))


def digest(value: str) -> str:
    return hmac.new(get_settings().SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


async def send(context: str, address: str) -> None:
    if not enabled():
        raise HTTPException(503, "Verified email changes are unavailable")
    redis = await security_redis()
    cfg = get_settings()
    key = "staff-email:" + digest(context)
    code = str(100000 + secrets.randbelow(900000))
    proof = digest(f"{context}:{address}:{code}")
    if not await redis.set(key + ":cooldown", "1", ex=60, nx=True):
        raise HTTPException(429, "Wait one minute before requesting another code")
    await redis.delete(key)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.post("https://api.brevo.com/v3/smtp/email",
                headers={"api-key": cfg.BREVO_API_KEY},
                json={"sender": {"name": "HMS Platform", "email": cfg.BREVO_SENDER_EMAIL},
                      "to": [{"email": address}], "subject": "Confirm staff login email change",
                      "textContent": f"Your staff email change code is {code}. Valid for 10 minutes. "
                      "Only confirm with your hospital administrator if you requested this change."})
            response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "Unable to deliver verification code") from None
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(key, proof, ex=600)
        pipe.set(key + ":tries", 0, ex=600)
        await pipe.execute()


async def consume(context: str, address: str, code: str) -> None:
    if not enabled():
        raise HTTPException(503, "Verified email changes are unavailable")
    redis = await security_redis()
    key = "staff-email:" + digest(context)
    raw = await redis.get(key)
    saved = raw.decode() if isinstance(raw, bytes) else raw
    valid = hmac.compare_digest(saved or "", digest(f"{context}:{address}:{code}"))
    result = await redis.eval("""
        if redis.call('GET',KEYS[1]) ~= ARGV[1] then return 0 end
        if ARGV[2]=='1' then redis.call('DEL',KEYS[1],KEYS[2]); return 1 end
        if redis.call('INCR',KEYS[2])>=5 then redis.call('DEL',KEYS[1],KEYS[2]) end
        return 0
    """, 2, key, key + ":tries", saved or "", "1" if valid else "0")
    if result != 1:
        raise HTTPException(400, "Invalid or expired verification code")
