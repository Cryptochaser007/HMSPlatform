"""Offline trust fixtures. These are deliberately not NHA signature test vectors."""
import base64
import json
from uuid import uuid4

from app.abdm import callback_trust, m4_registry
from app.abdm.m4_evidence import provenance
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

CLAIMS = {"iss": "https://issuer.stub.invalid", "aud": "hms-test-bridge"}


async def provider_evidence(owner, monkeypatch, hid, uid, kind):
    """Seed M4 prerequisites for the M2/M3 journeys. Use real RLS for evidence reads."""
    async def no_calls(operation, data):
        raise AssertionError("Clinical operation attempted registry I/O")

    h = await owner.fetchrow("""UPDATE hospitals SET hfr_facility_id=coalesce(hfr_facility_id,$1)
        WHERE id=$2 RETURNING hip_id,hiu_id,hfr_facility_id""", uuid4().hex, hid)
    b = m4_registry.Binding(str(hid), "SANDBOX", h["hfr_facility_id"], "test-bridge",
                            h["hip_id"], h["hiu_id"], no_calls)
    previous = m4_registry.connector_for
    monkeypatch.setattr(m4_registry, "connector_for",
                        lambda key, mode: b if key == str(hid) else previous(key, mode))
    evidence = json.dumps({"evidence": provenance(b), "council": "test"})
    await owner.execute("""INSERT INTO hfr_facilities(hospital_id,hfr_id,facility_name,bridge_code,
        registry_status,synced_at,source_payload) VALUES($1,$2,'Synthetic',$3,'ACTIVE',now(),$4)
        ON CONFLICT(hfr_id) DO NOTHING""", hid, b.facility, b.bridge, evidence)
    await owner.execute("""INSERT INTO hpr_practitioners(hospital_id,hpr_id,user_id,practitioner_name,
        registration_number,bridge_code,registry_status,synced_at,source_payload)
        SELECT hospital_id,$1,id,full_name,registration_number,$2,'VERIFIED',now(),$3
        FROM users WHERE id=$4""", uuid4().hex, b.bridge, evidence, uid)
    await owner.execute("""INSERT INTO abdm_registry_links(hospital_id,mode,facility_id,bridge_id,
        service_type,service_id,active,checked_at) VALUES($1,'SANDBOX',$2,$3,$4,$5,true,now())
        ON CONFLICT DO NOTHING""", hid, b.facility, b.bridge, kind, b.hiu if kind == "HIU" else b.hip)


def install_trust(monkeypatch):
    signer = Ed25519PrivateKey.generate()

    def encode(detail):
        return json.dumps(detail, sort_keys=True, separators=(",", ":")).encode()

    def verify(detail, signature):
        try:
            signer.public_key().verify(base64.b64decode(signature, validate=True), encode(detail))
        except (InvalidSignature, ValueError, TypeError):
            return False
        return True

    recipients = {"STUB-HIU": "https://receiver.stub.invalid/data", "EXPORT-HIU": "https://stub.invalid/receive"}
    profile = callback_trust.CallbackTrust(CLAIMS["iss"], CLAIMS["aud"], verify, recipients.get)
    monkeypatch.setattr(callback_trust, "trusted_profile", lambda mode: profile)
    return lambda detail: base64.b64encode(signer.sign(encode(detail))).decode()
