from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class CredentialRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def without_credentials(request: Request):
            try:
                return await handle(request)
            except RequestValidationError as exc:
                if any("email_verified_token" in error["loc"] for error in exc.errors()):
                    raise HTTPException(400, "Verify your email before registering.") from None
                # A missing field can otherwise echo the entire signup payload.
                raise HTTPException(422, [
                    {"loc": error["loc"], "type": error["type"], "msg": error["msg"]}
                    for error in exc.errors()
                ]) from None

        return without_credentials
