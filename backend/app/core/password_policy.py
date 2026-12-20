from string import ascii_lowercase, ascii_uppercase, digits, punctuation

from fastapi import HTTPException


def validate_new_password(password: str) -> None:
    # Avoid FastAPI reflecting the submitted password in validation errors.
    if len(password) < 10 or len(password.encode("utf-8")) > 72 or not all(
        any(char in group for char in password)
        for group in (ascii_uppercase, ascii_lowercase, digits, punctuation)
    ):
        raise HTTPException(
            422, "Use at least 10 characters including A-Z, a-z, 0-9 and a symbol such as !@#$%. "
            "The maximum is 72 UTF-8 bytes.",
        )
