"""Trusted callback inputs. Never derive trust anchors from the inbound message."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.abdm.config import ABDMMode


@dataclass(frozen=True)
class CallbackTrust:
    issuer: str
    audience: str
    verify_grant: Callable[[dict[str, Any], str], bool]
    recipient_url: Callable[[str], str | None]
    # Only an independently authorized, exact PHR destination can receive a bearer.
    phr_push_url: str | None = None
    # Verify the HIP independently of the gateway and bind it to the exact push.
    verify_peer: Callable[[str, bytes, Mapping[str, str]], bool] | None = None


def trusted_profile(mode: ABDMMode) -> CallbackTrust | None:
    """Live profiles await authoritative issuer, audience and CM signature fixtures.

    Only local tests install synthetic trust. No shared-secret or mock fallback.
    """
    return None


def trusted_recipient(mode: ABDMMode, hiu_id: str, url: str) -> bool:
    profile = trusted_profile(mode)
    if not profile or not hiu_id or not isinstance(url, str) or profile.recipient_url(hiu_id) != url:
        return False
    try:
        parts = urlsplit(url)
        return bool(parts.scheme == "https" and parts.hostname and not parts.fragment
                    and parts.username is None and parts.password is None and parts.port in (None, 443))
    except ValueError:
        return False
