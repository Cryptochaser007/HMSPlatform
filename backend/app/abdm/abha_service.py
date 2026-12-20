"""
ABHAService – ABDM v3 Milestone 1 (M1) ABHA Creation, Verification & Scan-and-Share.

Supports:
- Aadhaar OTP enrolment & e-KYC verification (ABHA v3)
- Mobile OTP login & verification (ABHA v3)
- ABHA Address (@abdm / @sbx) search & profile fetch
- Persisting verified 14-digit ABHA Number, ABHA Address, KYC status & timestamp onto `patients`
- ABHA QR Scan & Share (`/v3/hip/patient-share`) instant OPD counter check-in queue
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import desc, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import m1_identity as identity
from app.abdm.client import ABDMClient, ABDMError
from app.abdm.config import ABDM_ENDPOINTS, ABDMMode
from app.core.tenant_context import current_hospital, tenant_cache_key
from app.core.wasa_security import mask_identifier

logger = logging.getLogger("abdm.abha")

_RE_ABHA_NUM = re.compile(r"^\d{2}-?\d{4}-?\d{4}-?\d{4}$")
_RE_ABHA_ADDR = re.compile(r"^[a-zA-Z0-9._-]{3,64}@(abdm|sbx|ndhm)$", re.IGNORECASE)


class ABHAProfile(BaseModel):
    """Represents a verified ABHA v3 Digital Health Account profile."""

    health_id: str = Field(..., description="ABHA address (e.g. user@sbx or user@abdm)")
    health_id_number: str = Field(
        ..., description="14-digit ABHA number (XX-XXXX-XXXX-XXXX)"
    )
    name: str = Field(..., description="Full name as on e-KYC")
    first_name: str | None = Field(default=None)
    middle_name: str | None = Field(default=None)
    last_name: str | None = Field(default=None)
    gender: str = Field(..., description="M / F / O")
    year_of_birth: int | None = Field(None, ge=1800, le=9999)
    month_of_birth: int | None = Field(default=None, ge=1, le=12)
    day_of_birth: int | None = Field(default=None, ge=1, le=31)
    address: str | None = Field(default=None)
    district: str | None = Field(default=None)
    state: str | None = Field(default=None)
    pincode: str | None = Field(default=None)
    mobile: str | None = Field(default=None)
    email: str | None = Field(default=None)
    profile_photo: str | None = Field(default=None)
    kycVerified: bool = Field(default=False)
    kyc_status: str = Field(default="UNVERIFIED")
    abdm_mode: str = Field(default="MOCK")

    @property
    def date_of_birth(self) -> date | None:
        if self.year_of_birth and self.month_of_birth and self.day_of_birth:
            return date(self.year_of_birth, self.month_of_birth, self.day_of_birth)
        return None


class ABHAService:
    """Service layer for ABDM v3 M1 ABHA lifecycle and Scan & Share workflows."""

    def __init__(self, client: ABDMClient | None = None) -> None:
        self._client = client or ABDMClient()

    @property
    def mode(self) -> ABDMMode:
        return self._client.mode

    # ------------------------------------------------------------------
    # M1: Aadhaar OTP flow (ABHA v3)
    # ------------------------------------------------------------------

    async def generate_aadhaar_otp(
        self, aadhaar_number: str, user_id: str | None = None
    ) -> dict:
        aadhaar_clean = aadhaar_number.replace(" ", "").replace("-", "")
        if len(aadhaar_clean) != 12 or not aadhaar_clean.isdigit():
            raise ABDMError(
                message="Aadhaar number must be exactly 12 digits",
                error_code="VALIDATION",
                http_status=422,
            )

        logger.info(
            "ABHA v3 Aadhaar OTP request (masked=%s)",
            mask_identifier(aadhaar_clean, 4),
        )
        login_id_val = aadhaar_clean
        if self._client.mode != ABDMMode.MOCK:
            cert = await self.get_nha_public_certificate()
            login_id_val = self.encrypt_with_nha_rsa_oaep(aadhaar_clean, cert)

        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["abha_aadhaar_generate_otp"],
            target="abha",
            data={
                "txnId": "",
                "scope": ["abha-enrol"],
                "loginHint": "aadhaar",
                "loginId": login_id_val,
                "otpSystem": "aadhaar",
            },
            user_id=user_id,
        )

    async def verify_aadhaar_otp(
        self, txn_id: str, otp: str, mobile: str | None = None, user_id: str | None = None
    ) -> dict:
        otp_clean = otp.strip()
        if len(otp_clean) != 6 or not otp_clean.isdigit():
            raise ABDMError(
                message="OTP must be exactly 6 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        otp_val = otp_clean
        if self._client.mode != ABDMMode.MOCK:
            cert = await self.get_nha_public_certificate()
            otp_val = self.encrypt_with_nha_rsa_oaep(otp_clean, cert)

        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["abha_aadhaar_verify_otp"],
            target="abha",
            data={
                "txnId": txn_id,
                "authData": {
                    "authMethods": ["otp"],
                    "otp": {
                        "txnId": txn_id,
                        "otpValue": otp_val,
                        "mobile": mobile or "",
                    },
                },
                "consent": {"code": "abha-enrollment", "version": "1.4"},
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: Mobile OTP flow (ABHA v3)
    # ------------------------------------------------------------------

    async def generate_mobile_otp(
        self, mobile: str, user_id: str | None = None
    ) -> dict:
        mobile_clean = mobile.replace(" ", "").replace("-", "").replace("+91", "")
        if len(mobile_clean) != 10 or not mobile_clean.isdigit():
            raise ABDMError(
                message="Mobile number must be exactly 10 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        logger.info(
            "ABHA v3 Mobile OTP request (masked=%s)",
            mask_identifier(mobile_clean, 4),
        )
        login_id = mobile_clean
        if self._client.mode != ABDMMode.MOCK:
            login_id = self.encrypt_with_nha_rsa_oaep(mobile_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["abha_mobile_generate_otp"],
            target="abha",
            data={
                "scope": ["abha-login", "mobile-verify"],
                "loginHint": "mobile",
                "loginId": login_id,
                "otpSystem": "abdm",
            },
            user_id=user_id,
        )

    async def verify_mobile_otp(
        self, txn_id: str, otp: str, user_id: str | None = None
    ) -> dict:
        otp_clean = otp.strip()
        if len(otp_clean) != 6 or not otp_clean.isdigit():
            raise ABDMError(
                message="OTP must be exactly 6 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        otp_value = otp_clean
        if self._client.mode != ABDMMode.MOCK:
            otp_value = self.encrypt_with_nha_rsa_oaep(otp_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["abha_mobile_verify_otp"],
            target="abha",
            data={
                "scope": ["abha-login", "mobile-verify"],
                "authData": {
                    "authMethods": ["otp"],
                    "otp": {"txnId": txn_id, "otpValue": otp_value},
                },
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: ABHA Address Search & Profile Fetch
    # ------------------------------------------------------------------

    async def search_by_health_id(
        self, health_id: str, user_id: str | None = None
    ) -> dict:
        cleaned = health_id.strip()
        if not (_RE_ABHA_NUM.match(cleaned) or _RE_ABHA_ADDR.match(cleaned)):
            raise ABDMError(
                message="Invalid ABHA format. Provide a 14-digit ABHA Number or handle ending in @abdm/@sbx",
                error_code="VALIDATION",
                http_status=422,
            )
        login_id = cleaned
        if self._client.mode != ABDMMode.MOCK:
            login_id = self.encrypt_with_nha_rsa_oaep(cleaned, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["abha_address_search"],
            target="abha",
            data={"abhaAddress": login_id, "healthId": login_id, "loginId": login_id},
            user_id=user_id,
        )

    async def get_abha_profile(
        self, abha_id: str, user_id: str | None = None
    ) -> ABHAProfile:
        if self.mode != ABDMMode.MOCK:
            raise ABDMError("Authenticate with an OTP to access a profile", http_status=403)
        cleaned = abha_id.strip()
        result = await self._client._make_request(
            method="GET",
            endpoint=ABDM_ENDPOINTS["abha_profile"],
            target="abha",
            headers={"X-Health-Id": cleaned},
            user_id=user_id,
        )
        return self._parse_profile(result)

    # ------------------------------------------------------------------
    # M1: Persist Verified ABHA onto `patients` table
    # ------------------------------------------------------------------

    async def link_verified_abha_to_patient(
        self,
        db: AsyncSession,
        *,
        patient_id: str,
        abha_number: str,
        abha_address: str,
        verification_id: str,
        user: dict,
    ) -> dict[str, Any]:
        from fastapi import HTTPException

        from app.core.audit import AuditAction, get_audit_logger
        from app.services.patient_service import patient_service

        if self.mode == ABDMMode.MOCK:
            raise HTTPException(403, "Simulation cannot link an ABHA")
        self._client._request_adapter()
        patient = await patient_service.get_patient(db, patient_id, lock=True)
        digits = identity.number(abha_number)
        addr = identity.address(abha_address, self.mode)
        await identity.consume(self.mode, user, verification_id, patient, digits, addr)
        existing = await identity.matched_patient(db, user["hospital_id"], digits, addr, adding_number=True)
        if ((existing and existing.id != patient.id)
                or (not existing and (patient.abha_id or patient.abha_address))):
            raise HTTPException(409, "This mapping would replace an existing ABHA or duplicate a patient")

        now = datetime.now(UTC)
        patient.abha_id = digits
        patient.abha_address = addr
        patient.abha_kyc_status = "VERIFIED"
        patient.abha_verified_at = now
        await patient_service.flush_identifiers(db)
        await (await get_audit_logger()).log(
            db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="Patient",
            entity_id=patient.id, new_value={"event": "ABHA_LINKED", "mode": self.mode.value},
        )

        return {
            "patient_id": str(patient.id),
            "uhid": patient.registration_number,
            "abha_id": patient.abha_id,
            "abha_address": patient.abha_address,
            "abha_kyc_status": patient.abha_kyc_status,
            "abha_verified_at": now.isoformat(),
        }

    # ------------------------------------------------------------------
    # M1: ABHA QR Scan & Share Counter Check-in (`/v3/hip/patient-share`)
    # ------------------------------------------------------------------

    async def handle_patient_share(
        self, db: AsyncSession, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Process incoming NHA ABHA QR Scan & Share webhook and issue instant OPD token."""
        req_id = payload.get("requestId") or str(uuid.uuid4())
        meta_data = payload.get("metaData") or {}
        profile = payload.get("profile") or {}
        patient_data = (profile.get("patient") or payload.get("patient") or {}) if isinstance(profile, dict) else {}
        if not isinstance(patient_data, dict) or not isinstance(meta_data, dict) or not isinstance(req_id, str) or len(req_id) > 100:
            raise ABDMError("Invalid profile share", http_status=422)
        name = patient_data.get("name")
        gender = patient_data.get("gender")
        yob = patient_data.get("yearOfBirth")
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 255 or gender not in ("M", "F", "O", "D", "T", "U")
                or (yob is not None and not re.fullmatch(r"[0-9]{4}", str(yob)))
                or not isinstance(patient_data.get("identifiers", []), list)):
            raise ABDMError("Incomplete counter profile", http_status=422)
        if self.mode == ABDMMode.MOCK:
            # Synthetic callbacks must never enter the hospital queue or match real patients.
            return {"status": "ACCEPTED", "token_number": "SIMULATED", "abdm_mode": "MOCK"}
        hospital = current_hospital.get() or {}
        if not hospital.get("hip_id") or hospital.get("abdm_env") != self.mode.value:
            raise ABDMError("Missing share facility", http_status=403)
        intent = payload.get("intent")
        if isinstance(intent, dict):
            intent = intent.get("type")
        if (intent != "PROFILE_SHARE" or meta_data.get("hipId") != hospital["hip_id"]
                or not meta_data.get("context") or not yob or not isinstance(profile.get("patient"), dict)):
            raise ABDMError("Missing share intent, facility, counter or patient details", http_status=422)
        numbers = {identity.number(patient_data[k]) for k in ("abhaNumber", "healthIdNumber", "ABHANumber")
                   if patient_data.get(k)}
        addresses = {identity.address(patient_data[k], self.mode) for k in ("abhaAddress", "healthId")
                     if patient_data.get(k)}
        if len(numbers) > 1 or len(addresses) != 1:
            raise ABDMError("One address and at most one ABHA number required", http_status=422)
        abha_number = numbers.pop() if numbers else None
        abha_address = addresses.pop()
        found = await identity.matched_patient(db, hospital["hospital_id"], abha_number, abha_address)
        if found and not identity.demographics_match(found, name, gender, identity.birth_date(patient_data)):
            raise ABDMError("Profile conflicts with hospital record", http_status=409)
        matched_patient_id = str(found.id) if found else None
        raw_mobile = None
        for ident in patient_data.get("identifiers", []):
            if isinstance(ident, dict) and str(ident.get("type", "")).upper() == "MOBILE":
                raw_mobile = ident.get("value")
        if not raw_mobile:
            raw_mobile = patient_data.get("phoneNumber") or patient_data.get("mobile")
        mobile_masked = mask_identifier(str(raw_mobile), 4) if raw_mobile else None

        hip_id = hospital["hip_id"]
        counter_id = meta_data["context"]
        if not isinstance(counter_id, str) or not counter_id.strip() or len(counter_id) > 100:
            raise ABDMError("Invalid counter", http_status=422)
        from app.core.redis_state import InMemoryRedisFallback, get_redis
        redis = await get_redis()
        if isinstance(redis, InMemoryRedisFallback):
            raise ABDMError("Counter unavailable", http_status=503)
        day_key = (datetime.now(UTC) + timedelta(hours=5, minutes=30)).strftime("%Y%m%d")
        token_key = tenant_cache_key(f"abdm:share:token:{self.mode.value}:{day_key}")
        sequence = await redis.eval("""
            local n = redis.call('INCR', KEYS[1])
            if n == 1 then redis.call('EXPIRE', KEYS[1], 172800) end
            return n
        """, 1, token_key)
        token_number = str(sequence)
        now = datetime.now(UTC)
        expires_at = now + timedelta(minutes=30)

        # Record inbound webhook in WASA transaction log
        await self._client.record_transaction(
            request_id=req_id,
            direction="INBOUND",
            http_method="POST",
            endpoint="/api/v1/abdm/v3/hip/patient-share",
            http_status=202,
            payload=payload,
        )

        from app.models.abdm import ABDMShareProfile

        share_row = ABDMShareProfile(
            hospital_id=hospital["hospital_id"], source_mode=self.mode.value, request_id=req_id,
            hip_id=hip_id, counter_id=counter_id, token_number=token_number, abha_number=abha_number,
            abha_address=abha_address, patient_name=name.strip(), gender=gender,
            year_of_birth=int(yob) if yob else None, mobile_masked=mobile_masked,
            patient_id=matched_patient_id, status="PENDING_CHECKIN", expires_at=expires_at,
        )
        db.add(share_row)
        await db.flush()
        share_row_id = str(share_row.id)
        share_hospital_id = str(share_row.hospital_id)

        # Keep optional registration fields only for the active share window.
        if matched_patient_id is None and share_row_id:
            from app.services.patient_registration_share import remember_demographics

            try:
                await remember_demographics(share_hospital_id, share_row_id, patient_data, raw_mobile)
            except (RedisError, RuntimeError, ValueError, TypeError):
                logger.warning("Scan & Share registration autofill cache unavailable")

        return {
            "status": "ACCEPTED",
            "token_number": token_number,
            "expires_in_seconds": 1800,
        }

    async def acknowledge_share(self, hospital: dict, delivery_id: str) -> None:
        """Post after the HTTP response. A retry reuses the same committed counter token."""
        from app.core import database
        from app.models.abdm import ABDMShareProfile
        from app.models.tenant import Hospital

        scope = current_hospital.set(hospital)
        try:
            async with database.async_session_factory.begin() as db:
                await database.require_rls_runtime_role(db)
                await database.set_db_scope(db, hospital["hospital_id"])
                share = await db.scalar(select(ABDMShareProfile).join(
                    Hospital, Hospital.id == ABDMShareProfile.hospital_id
                ).where(
                    Hospital.id == hospital["hospital_id"], Hospital.is_active.is_(True),
                    Hospital.is_deleted.is_(False), Hospital.hip_id == hospital["hip_id"],
                    Hospital.abdm_env == self.mode.value, ABDMShareProfile.hip_id == Hospital.hip_id,
                    ABDMShareProfile.source_mode == self.mode.value, ABDMShareProfile.request_id == delivery_id,
                    ABDMShareProfile.is_deleted.is_(False), ABDMShareProfile.acknowledged_at.is_(None),
                    ABDMShareProfile.expires_at > func.now(),
                ).with_for_update(of=ABDMShareProfile, skip_locked=True))
                if not share:
                    return
                remaining = max(1, round((share.expires_at - datetime.now(UTC)).total_seconds()))
                ack = await self._client._make_request(
                    method="POST", endpoint=ABDM_ENDPOINTS["patient_share_on_share"],
                    data={
                        "acknowledgement": {
                            "status": "SUCCESS", "abhaAddress": share.abha_address,
                            "profile": {"context": share.counter_id, "tokenNumber": share.token_number,
                                        "expiry": str(remaining)},
                        },
                        "response": {"requestId": delivery_id},
                    }, correlation_id=delivery_id,
                )
                if ack.get("error") or ack.get("status") in ("FAILED", "REJECTED"):
                    raise ABDMError("Counter acknowledgement rejected", http_status=503)
                share.acknowledged_at = datetime.now(UTC)
        except (ABDMError, SQLAlchemyError, OSError, RedisError):
            logger.warning("Counter acknowledgement pending retry", exc_info=False)
        finally:
            current_hospital.reset(scope)

    async def list_share_queue(self, db: AsyncSession) -> list[dict[str, Any]]:
        """List recent ABHA QR Scan & Share counter check-in profiles."""
        if self.mode == ABDMMode.MOCK:
            return []
        hospital = current_hospital.get() or {}
        try:
            from app.models.abdm import ABDMShareProfile

            res = await db.execute(
                select(ABDMShareProfile)
                .where(ABDMShareProfile.is_deleted.is_(False), ABDMShareProfile.status == "PENDING_CHECKIN",
                       ABDMShareProfile.expires_at > func.now(), ABDMShareProfile.source_mode == self.mode.value,
                       ABDMShareProfile.hospital_id == hospital.get("hospital_id"),
                       ABDMShareProfile.hip_id == hospital.get("hip_id"))
                .order_by(desc(ABDMShareProfile.created_at))
                .limit(25)
            )
            rows = res.scalars().all()
            if rows:
                return [
                    {
                        "id": str(r.id),
                        "request_id": r.request_id,
                        "hip_id": r.hip_id,
                        "counter_id": r.counter_id,
                        "token_number": r.token_number,
                        "abha_number": r.abha_number,
                        "abha_address": r.abha_address,
                        "patient_name": r.patient_name,
                        "gender": r.gender,
                        "year_of_birth": r.year_of_birth,
                        "mobile_masked": r.mobile_masked,
                        "patient_id": str(r.patient_id) if r.patient_id else None,
                        "status": r.status,
                        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                        "created_at": r.created_at.isoformat() if r.created_at else None,
                    }
                    for r in rows
                ]
            return []
        except Exception as exc:
            raise ABDMError("Share queue unavailable", http_status=503) from exc

    # ------------------------------------------------------------------
    # M1: RSA-OAEP NHA Public Certificate Fetching & Encryption (SANDBOX mode)
    # ------------------------------------------------------------------

    async def get_nha_public_certificate(self) -> str:
        """Fetch NHA RSA public certificate for SANDBOX/PRODUCTION Aadhaar/OTP encryption.

        Endpoint: GET /profile/public/certificate
        Cached in memory for 23 hours.
        Returns PEM-encoded public key string.
        """
        import time as _time

        now = _time.time()
        cached = getattr(self, "_nha_cert_cache", None)
        cached_at = getattr(self, "_nha_cert_cached_at", 0.0)
        cert_scope = (self.mode.value, self._client.settings.abha_url)
        if cached and getattr(self, "_cert_scope", None) == cert_scope and 0 <= now - cached_at < 82800:
            return cached

        logger.info("Fetching NHA RSA public certificate for OTP encryption")
        result = await self._client._make_request(
            method="GET",
            endpoint=ABDM_ENDPOINTS.get("abha_public_cert", "/profile/public/certificate"),
            target="abha",
        )
        cert = result.get("publicKey") or result.get("certificate") or result.get("cert") or ""
        if str(result.get("encryptionAlgorithm")).lower() != "rsa/ecb/oaepwithsha-1andmgf1padding":
            raise ABDMError("Missing or unsupported ABHA encryption algorithm", http_status=503)
        if not cert:
            raise ABDMError(
                message="NHA public certificate response missing publicKey field",
                error_code="ABDM-CERT",
                http_status=502,
            )
        if not isinstance(cert, str):
            raise ABDMError("Invalid ABHA certificate", http_status=502)
        if not cert.startswith("-----BEGIN PUBLIC KEY-----"):
            cert = "-----BEGIN PUBLIC KEY-----\n" + cert.strip() + "\n-----END PUBLIC KEY-----"
        self._cert_scope = cert_scope
        self._nha_cert_cache = cert
        self._nha_cert_cached_at = now
        return cert

    @staticmethod
    def encrypt_with_nha_rsa_oaep(plaintext: str, public_key_pem: str) -> str:
        """Encrypt plaintext using NHA's RSA public key with OAEP-SHA1 padding.

        Required by ABDM v3 for encrypting Aadhaar number and OTP values
        before sending to NHA endpoints in SANDBOX/PRODUCTION mode.
        Returns base64-encoded ciphertext string.
        """
        try:
            import base64

            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding as asym_padding

            public_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
            from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
            if not isinstance(public_key, RSAPublicKey):
                raise TypeError("NHA certificate must contain an RSA public key")
            ciphertext = public_key.encrypt(
                plaintext.encode("utf-8"),
                asym_padding.OAEP(
                    mgf=asym_padding.MGF1(algorithm=hashes.SHA1()),
                    algorithm=hashes.SHA1(),
                    label=None,
                ),
            )
            return base64.b64encode(ciphertext).decode("utf-8")
        except ImportError as exc:
            raise ABDMError(
                message="cryptography library required for SANDBOX mode RSA encryption",
                error_code="ABDM-DEPS",
                http_status=500,
            ) from exc
        except Exception as exc:
            raise ABDMError(
                message=f"RSA-OAEP encryption failed: {exc}",
                error_code="ABDM-ENCRYPT",
                http_status=500,
            ) from exc

    # ------------------------------------------------------------------
    # M1: Resend OTP (CRT_ABHA_106 / VRFY_ABHA_305 / VRFY_ABHA_405)
    # ------------------------------------------------------------------

    async def resend_otp(
        self, txn_id: str, otp_system: str = "aadhaar", user_id: str | None = None
    ) -> dict:
        """Resend OTP for existing transaction (max 2 times per NHA spec).

        CRT_ABHA_106: Resend OTP button activatable max 2 times after 60 seconds.
        """
        from app.core.redis_state import get_redis
        redis_client = await get_redis()
        key = tenant_cache_key("abha:otp-resend:" + hashlib.sha256(txn_id.encode()).hexdigest())
        try:
            count = int(await redis_client.get(key) or 0)
            cooldown = await redis_client.get(f"{key}:cooldown")
            if count >= 2 or cooldown:
                raise ABDMError("OTP resend limit reached; wait 60 seconds between attempts", "ABDM-OTP-RESEND-LIMIT", 429)
            await redis_client.set(key, count + 1, ex=86400)
            await redis_client.set(f"{key}:cooldown", "1", ex=60)
        except ABDMError:
            raise
        except Exception as exc:
            if self._client.mode != ABDMMode.MOCK:
                raise ABDMError("OTP resend guard unavailable", "ABDM-OTP-GUARD", 503) from exc
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_resend_otp", "/enrollment/request/otp"),
            target="abha",
            data={
                "txnId": txn_id,
                "scope": ["abha-enrol"] if otp_system == "aadhaar" else ["abha-login", "mobile-verify"],
                "loginHint": "aadhaar" if otp_system == "aadhaar" else "mobile",
                "otpSystem": otp_system,
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: Demographic Auth (CRT_ABHA_301–309)
    # ------------------------------------------------------------------

    async def enrol_by_demographic(
        self,
        *,
        aadhaar_number: str,
        name: str,
        date_of_birth: str,
        gender: str,
        mobile: str,
        state_code: str | None = None,
        district_code: str | None = None,
        address: str | None = None,
        pincode: str | None = None,
        user_id: str | None = None,
    ) -> dict:
        """Create ABHA via Aadhaar demographic authentication (no OTP)."""
        aadhaar_clean = aadhaar_number.replace(" ", "").replace("-", "")
        if len(aadhaar_clean) != 12 or not aadhaar_clean.isdigit():
            raise ABDMError(
                message="Aadhaar number must be exactly 12 digits",
                error_code="VALIDATION",
                http_status=422,
            )

        gender_upper = gender.strip().upper()
        if gender_upper not in ("M", "F", "O"):
            raise ABDMError(
                message="Gender must be M, F, or O",
                error_code="VALIDATION",
                http_status=422,
            )

        try:
            from datetime import date

            dob_parts = date_of_birth.split("-")
            if len(dob_parts) != 3:
                raise ValueError("bad format")
            date(int(dob_parts[0]), int(dob_parts[1]), int(dob_parts[2]))
        except (ValueError, IndexError) as exc:
            raise ABDMError(
                message="date_of_birth must be in YYYY-MM-DD format",
                error_code="VALIDATION",
                http_status=422,
            ) from exc

        logger.info(
            "ABHA v3 Demographic enrolment (aadhaar_masked=%s)",
            mask_identifier(aadhaar_clean, 4),
        )
        aadhaar_value = aadhaar_clean
        if self._client.mode != ABDMMode.MOCK:
            aadhaar_value = self.encrypt_with_nha_rsa_oaep(aadhaar_clean, await self.get_nha_public_certificate())

        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_demographic_enrol", "/enrollment/enrol/byAadhaar"),
            target="abha",
            data={
                "txnId": "",
                "scope": ["abha-enrol"],
                "authData": {
                    "authMethods": ["demographics"],
                    "demographics": {
                        "aadhaarNumber": aadhaar_value,
                        "name": name.strip(),
                        "gender": gender_upper,
                        "dateOfBirth": date_of_birth,
                        "mobile": mobile.replace(" ", "").replace("-", "").replace("+91", ""),
                        **({"stateCode": state_code} if state_code else {}),
                        **({"districtCode": district_code} if district_code else {}),
                        **({"address": address} if address else {}),
                        **({"pincode": pincode} if pincode else {}),
                    },
                },
                "consent": {"code": "abha-enrollment", "version": "1.4"},
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: Communication Mobile Login (VRFY_ABHA_301–305)
    # ------------------------------------------------------------------

    async def login_by_communication_mobile(
        self, mobile: str, user_id: str | None = None
    ) -> dict:
        """Initiate ABHA retrieval/login using communication mobile number."""
        mobile_clean = mobile.replace(" ", "").replace("-", "").replace("+91", "")
        if len(mobile_clean) != 10 or not mobile_clean.isdigit():
            raise ABDMError(
                message="Mobile number must be exactly 10 digits",
                error_code="VALIDATION",
                http_status=422,
            )

        logger.info(
            "ABHA v3 Communication Mobile login OTP (masked=%s)",
            mask_identifier(mobile_clean, 4),
        )
        login_id = mobile_clean
        if self._client.mode != ABDMMode.MOCK:
            login_id = self.encrypt_with_nha_rsa_oaep(mobile_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_login_request_otp", "/profile/login/request/otp"),
            target="abha",
            data={
                "scope": ["abha-login"],
                "loginHint": "mobile",
                "loginId": login_id,
                "otpSystem": "abdm",
            },
            user_id=user_id,
        )

    async def verify_communication_mobile_otp(
        self, txn_id: str, otp: str, user_id: str | None = None
    ) -> dict:
        """Verify OTP for communication mobile login and return matching ABHA list."""
        otp_clean = otp.strip()
        if len(otp_clean) != 6 or not otp_clean.isdigit():
            raise ABDMError(
                message="OTP must be exactly 6 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        otp_value = otp_clean
        if self._client.mode != ABDMMode.MOCK:
            otp_value = self.encrypt_with_nha_rsa_oaep(otp_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_login_verify_otp", "/profile/login/verify"),
            target="abha",
            data={
                "scope": ["abha-login"],
                "authData": {
                    "authMethods": ["otp"],
                    "otp": {"txnId": txn_id, "otpValue": otp_value},
                },
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: ABHA Login by Aadhaar OTP (VRFY_ABHA_101/401)
    # ------------------------------------------------------------------

    async def login_by_aadhaar_otp(
        self, aadhaar_number: str, user_id: str | None = None
    ) -> dict:
        """Initiate ABHA verification/login using Aadhaar OTP."""
        aadhaar_clean = aadhaar_number.replace(" ", "").replace("-", "")
        if len(aadhaar_clean) != 12 or not aadhaar_clean.isdigit():
            raise ABDMError(
                message="Aadhaar number must be exactly 12 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        logger.info(
            "ABHA v3 Aadhaar login OTP request (masked=%s)",
            mask_identifier(aadhaar_clean, 4),
        )
        login_id = aadhaar_clean
        if self._client.mode != ABDMMode.MOCK:
            login_id = self.encrypt_with_nha_rsa_oaep(aadhaar_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_login_request_otp", "/profile/login/request/otp"),
            target="abha",
            data={
                "scope": ["abha-login", "aadhaar-verify"],
                "loginHint": "aadhaar",
                "loginId": login_id,
                "otpSystem": "aadhaar",
            },
            user_id=user_id,
        )

    async def authenticated_profile(self, token: str) -> dict:
        """Use the user token from this login once. Never return it to the browser."""
        return await self._client._make_request(
            method="GET", endpoint=ABDM_ENDPOINTS["abha_profile"], target="abha",
            headers={"X-token": f"Bearer {token}"},
        )

    async def verify_aadhaar_login_otp(
        self, txn_id: str, otp: str, user_id: str | None = None
    ) -> dict:
        """Verify Aadhaar OTP for ABHA login and return ABHA profile."""
        otp_clean = otp.strip()
        if len(otp_clean) != 6 or not otp_clean.isdigit():
            raise ABDMError(
                message="OTP must be exactly 6 digits",
                error_code="VALIDATION",
                http_status=422,
            )
        otp_value = otp_clean
        if self._client.mode != ABDMMode.MOCK:
            otp_value = self.encrypt_with_nha_rsa_oaep(otp_clean, await self.get_nha_public_certificate())
        return await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS.get("abha_login_verify_otp", "/profile/login/verify"),
            target="abha",
            data={
                "scope": ["abha-login", "aadhaar-verify"],
                "authData": {
                    "authMethods": ["otp"],
                    "otp": {"txnId": txn_id, "otpValue": otp_value},
                },
            },
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: ABHA Card Data Fetch (CRT_ABHA_114/209/308)
    # ------------------------------------------------------------------

    async def get_abha_card(
        self, abha_token: str, user_id: str | None = None
    ) -> dict:
        """Fetch ABHA card data including QR code and demographics."""
        return await self._client._make_request(
            method="GET",
            endpoint=ABDM_ENDPOINTS.get("abha_card", "/profile/account/abha-card"),
            target="abha",
            headers={"X-Token": f"Bearer {abha_token}"},
            user_id=user_id,
        )

    async def get_abha_qr(
        self, abha_token: str, user_id: str | None = None
    ) -> dict:
        """Fetch ABHA QR code for display on registration counter."""
        return await self._client._make_request(
            method="GET",
            endpoint=ABDM_ENDPOINTS.get("abha_qr", "/profile/account/qrCode"),
            target="abha",
            headers={"X-Token": f"Bearer {abha_token}"},
            user_id=user_id,
        )

    # ------------------------------------------------------------------
    # M1: ABHA Address Suggestions (CRT_ABHA_112)
    # ------------------------------------------------------------------

    async def get_abha_address_suggestions(
        self, txn_id: str, user_id: str | None = None
    ) -> dict:
        """Get at least 3 ABHA address suggestions after OTP verification."""
        return await self._client._make_request(
            method="GET",
            endpoint=ABDM_ENDPOINTS.get("abha_address_suggestions", "/enrollment/enrol/suggestions"),
            target="abha",
            headers={"Transaction_Id": txn_id},
            user_id=user_id,
        )

    async def enrol_abha_address(self, txn_id: str, abha_address: str, user_id: str | None = None) -> dict:
        """Finalize selection of an ABHA address returned by the suggestion flow."""
        if not _RE_ABHA_ADDR.fullmatch(abha_address):
            raise ABDMError("Invalid ABHA address", "VALIDATION", 422)
        return await self._client._make_request(
            method="POST", endpoint=ABDM_ENDPOINTS["abha_address_enrol"], target="abha",
            headers={"Transaction_Id": txn_id}, data={"abhaAddress": abha_address}, user_id=user_id,
        )

    @staticmethod
    def _parse_profile(data: dict) -> ABHAProfile:
        dob = identity.birth_date(data)
        return ABHAProfile(
            health_id=data.get("healthId") or data.get("preferredAbhaAddress") or "",
            health_id_number=data.get("healthIdNumber") or data.get("ABHANumber") or "",
            name=data.get("name", ""),
            first_name=data.get("firstName"),
            middle_name=data.get("middleName"),
            last_name=data.get("lastName"),
            gender=data.get("gender") or "",
            year_of_birth=dob.year if dob else None,
            month_of_birth=dob.month if dob else None,
            day_of_birth=dob.day if dob else None,
            address=data.get("address"),
            district=data.get("districtName") or data.get("district"),
            state=data.get("stateName") or data.get("state"),
            pincode=data.get("pincode"),
            mobile=data.get("mobile"),
            email=data.get("email"),
            profile_photo=data.get("profilePhoto"),
            kycVerified=False,
            kyc_status="UNVERIFIED",
            abdm_mode="MOCK",
        )


abha_service = ABHAService()
