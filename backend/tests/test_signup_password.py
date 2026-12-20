import pytest
from app.core.password_policy import validate_new_password
from fastapi import HTTPException


@pytest.mark.parametrize("value", [
    "Abcdefg1!", "abcdefghi1!", "ABCDEFGHI1!", "Abcdefghi!", "Abcdefgh 1", "Aa1!" + "é" * 35,
])
def test_invalid_signup_password(value: str) -> None:
    with pytest.raises(HTTPException) as error:
        validate_new_password(value)
    assert error.value.status_code == 422
    assert value not in error.value.detail


@pytest.mark.parametrize("value", ["Abcdefgh1!", "Aa1_" + "é" * 34])
def test_valid_signup_password(value: str) -> None:
    validate_new_password(value)


@pytest.mark.asyncio
async def test_staff_password_rejected_without_echo(auth_client) -> None:
    weak = "MissingDigit!"
    response = await auth_client.post("/api/v1/auth/signup", json={
        "email": "example-nurse@example.org", "full_name": "Test Nurse", "role": "NURSE", "password": weak,
    })
    assert response.status_code == 422
    assert "10 characters" in response.text and weak not in response.text
