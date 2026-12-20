"""Tenant-scoped delivery checkpoints. Store request digests, never clinical payloads."""
import base64
import hashlib
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from app.abdm.callback_receipts import reserve_delivery
from app.abdm.client import ABDMError
from app.abdm.fidelius import encrypt_fhir_bundle, generate_ephemeral_keypair
from app.abdm.m2_linking import scope
from app.core import database


async def checkpoint(txn: str, step: str, fingerprint: dict, send: Callable[[], Awaitable[None]]) -> None:
    # A successful page must survive rollback of a later notification. A refusal
    # rolls its receipt back, allowing the authenticated callback to be retried.
    async with database.async_session_factory.begin() as db:
        await database.set_db_scope(db, scope()["hid"])
        if await reserve_delivery(db, "m2_" + step, txn, fingerprint):
            await send()


def validate_keys(keys: dict) -> datetime:
    try:
        expiry = datetime.fromisoformat(keys["dhPublicKey"]["expiry"])
        if (keys["cryptoAlg"] != "ECDH" or keys["curve"] != "Curve25519"
                or expiry.utcoffset() is None or expiry <= datetime.now(UTC)
                or not keys["dhPublicKey"].get("parameters")
                or len(base64.b64decode(keys["nonce"], validate=True)) != 32
                or not isinstance(keys["dhPublicKey"]["keyValue"], str)):
            raise ValueError
        return expiry
    except (KeyError, ValueError, TypeError) as exc:
        raise ABDMError("Invalid or expired recipient key material", http_status=422) from exc


def page(bundle: dict, ref: str, keys: dict) -> dict:
    # Fidelius derives its IV from the two nonces. One key pair per document.
    encoded = json.dumps(bundle, default=str, allow_nan=False)
    try:
        content, sender = encrypt_fhir_bundle(plaintext_json=encoded, receiver_key_material=keys,
                                               sender_keypair=generate_ephemeral_keypair())
    except (ValueError, TypeError, IndexError, OverflowError) as exc:
        raise ABDMError("Incompatible recipient public key", http_status=422) from exc
    return {"keyMaterial": sender.to_key_material(), "entries": [{
        "content": content, "media": "application/fhir+json", "careContextReference": ref,
        # HIE-CM wire checksum only. Integrity is authenticated by AES-GCM.
        "checksum": hashlib.md5(encoded.encode(), usedforsecurity=False).hexdigest(),
    }]}
