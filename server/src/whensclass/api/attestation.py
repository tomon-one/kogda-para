"""Одноразовая аппаратная аттестация Android для отдельной квоты чтения."""
import asyncio
import base64
import json
import os
import re
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Request, Response
from starlette.responses import JSONResponse

router = APIRouter(prefix="/v2/attestation")
PRIVATE = {"Cache-Control": "no-store"}
CHALLENGE_TTL = 90
MAX_BODY = 24 * 1024
MAX_PENDING = 1024
pending: dict[str, tuple[float, bytes]] = {}
active = 0


def verifier_config() -> tuple[str, str] | None:
    executable = os.environ.get("WHENSCLASS_ATTESTATION_VERIFIER", "")
    digest = os.environ.get("WHENSCLASS_ATTESTATION_SIGNER_SHA256", "")
    if Path(executable).is_absolute() and re.fullmatch(r"[a-f0-9]{64}", digest):
        return executable, digest
    return None


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def empty(status: int) -> Response:
    return Response(status_code=status, headers=PRIVATE)


@router.post("/challenge")
async def challenge() -> Response:
    if verifier_config() is None:
        return empty(404)
    now = time.monotonic()
    for key, (until, _) in list(pending.items()):
        if until <= now:
            del pending[key]
    if len(pending) >= MAX_PENDING:
        return empty(429)
    nonce = b64(secrets.token_bytes(32))
    proof = secrets.token_bytes(32)
    pending[nonce] = (now + CHALLENGE_TTL, proof)
    return JSONResponse({"challenge": nonce, "proof": b64(proof)}, headers=PRIVATE)


@router.post("/complete")
async def complete(request: Request) -> Response:
    global active
    config = verifier_config()
    if config is None:
        return empty(404)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            return empty(413)
        body.extend(chunk)
    try:
        submitted = json.loads(body)
        package, nonce, chain, signature = (
            submitted[key] for key in ("package", "challenge", "chain", "signature")
        )
        if (package not in ("ru.whensclass", "ru.whensclass.tested")
                or not isinstance(nonce, str) or len(nonce) != 44 or not isinstance(chain, list)
                or not 2 <= len(chain) <= 8 or not isinstance(signature, str)):
            return empty(400)
        if package == "ru.whensclass" and os.environ.get("WHENSCLASS_ATTESTATION_MAIN") != "1":
            return empty(403)
        for value in [signature, *chain]:
            if not isinstance(value, str) or not base64.b64decode(value, validate=True):
                return empty(400)
    except (ValueError, KeyError, TypeError, RecursionError):
        return empty(400)
    if active >= 2:
        return empty(429)
    issued = pending.pop(nonce, None)
    if issued is None or issued[0] <= time.monotonic():
        return empty(403)
    active += 1
    try:
        executable, digest = config
        proc = await asyncio.create_subprocess_exec(executable, package, digest, stdin=asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.DEVNULL,
                                                   stderr=asyncio.subprocess.DEVNULL)
        try:
            proof = issued[1]
            await asyncio.wait_for(proc.communicate(
                ("\n".join([nonce, b64(proof), signature, *chain]) + "\n").encode("ascii")
            ), timeout=8)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        if proc.returncode == 0:
            return Response(status_code=204, headers=PRIVATE | {"X-WhensClass-Verified": "1"})
        return empty(403)
    except (OSError, TimeoutError):
        return empty(503)
    finally:
        active -= 1
