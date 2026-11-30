
import os
import secrets
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from googleapiclient.discovery import build

from calendar_manager import (
    get_auth_url,
    get_connection,
    make_flow,
    encrypt_token,
    decrypt_token,
    SCOPES,
)

from db import get_conn

router = APIRouter()
security = HTTPBasic()

TENANT_ID = "db35eb18-9644-4377-9f0e-81cd8479ce39"
COOKIE = "contesta_calendar_oauth"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def require_admin(
    credentials: HTTPBasicCredentials = Depends(security)
):
    password = os.environ.get("CALENDAR_ADMIN_PASSWORD")

    if not password:
        raise HTTPException(503, "Administracion deshabilitada")

    valid_user = secrets.compare_digest(
        credentials.username.encode(), b"admin"
    )

    valid_password = secrets.compare_digest(
        credentials.password.encode(), password.encode()
    )

    if not (valid_user and valid_password):
        raise HTTPException(
            status_code=401,
            detail="Acceso no autorizado",
            headers={"WWW-Authenticate": "Basic"}
        )


def save_state(state, verifier, browser):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM calendar_oauth_states "
                "WHERE expires_at <= NOW()"
            )

            cur.execute(
                '''
                INSERT INTO calendar_oauth_states (
                    state_hash,
                    tenant_id,
                    code_verifier_encrypted,
                    browser_hash,
                    expires_at
                )
                VALUES (
                    %s, %s, %s, %s,
                    NOW() + INTERVAL '10 minutes'
                )
                ''',
                (
                    digest(state),
                    TENANT_ID,
                    encrypt_token(verifier),
                    digest(browser)
                )
            )

        conn.commit()

    finally:
        conn.close()


def consume_state(state, browser):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                DELETE FROM calendar_oauth_states
                WHERE state_hash = %s
                  AND browser_hash = %s
                  AND expires_at > NOW()
                RETURNING tenant_id,
                          code_verifier_encrypted
                ''',
                (digest(state), digest(browser))
            )

            row = cur.fetchone()

        conn.commit()

        if not row:
            return None

        return str(row[0]), decrypt_token(row[1])

    finally:
        conn.close()


def save_token(tenant_id, refresh_token, calendar_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                UPDATE calendar_connections
                SET refresh_token_encrypted = %s,
                    active = TRUE,
                    updated_at = NOW()
                WHERE tenant_id = %s
                  AND calendar_id = %s
                ''',
                (
                    encrypt_token(refresh_token),
                    tenant_id,
                    calendar_id
                )
            )

            if cur.rowcount != 1:
                raise RuntimeError("Conexion no encontrada")

        conn.commit()

    finally:
        conn.close()


def result(message, status=200):
    response = PlainTextResponse(
        message,
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer"
        }
    )

    response.delete_cookie(
        COOKIE,
        path="/calendar/oauth",
        secure=True,
        httponly=True,
        samesite="lax"
    )

    return response


@router.get("/calendar/oauth/start")
def oauth_start(admin=Depends(require_admin)):
    url, state, verifier = get_auth_url(TENANT_ID)
    browser = secrets.token_urlsafe(32)

    save_state(state, verifier, browser)

    response = RedirectResponse(
        url,
        status_code=303,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer"
        }
    )

    response.set_cookie(
        COOKIE,
        browser,
        max_age=600,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/calendar/oauth"
    )

    return response


@router.get("/calendar/oauth/callback")
def oauth_callback(request: Request):
    state = request.query_params.get("state")
    code = request.query_params.get("code")
    browser = request.cookies.get(COOKIE)

    if not state or not browser:
        return result("Autorizacion invalida.", 400)

    if len(state) > 256 or len(browser) > 256:
        return result("Autorizacion invalida.", 400)

    try:
        data = consume_state(state, browser)

        if not data:
            return result(
                "Autorizacion expirada o invalida.", 400
            )

        if request.query_params.get("error") or not code:
            return result("Autorizacion cancelada.", 400)

        tenant_id, verifier = data

        flow = make_flow(
            state=state,
            code_verifier=verifier
        )

        flow.fetch_token(code=code, timeout=20)

        credentials = flow.credentials

        if not credentials.refresh_token:
            return result("Token de actualizacion ausente.", 400)

        granted = set(credentials.granted_scopes or [])

        if not set(SCOPES).issubset(granted):
            return result("Permisos insuficientes.", 400)

        connection = get_connection(tenant_id)
        calendar_id = connection["calendar_id"]

        service = build(
            "calendar",
            "v3",
            credentials=credentials,
            cache_discovery=False
        )

        service.events().list(
            calendarId=calendar_id,
            maxResults=1
        ).execute(num_retries=0)

        save_token(
            tenant_id,
            credentials.refresh_token,
            calendar_id
        )

        return result(
            "CONTESTA: Calendario autorizado correctamente."
        )

    except Exception:
        return result(
            "No fue posible completar la autorizacion. "
            "Inicia nuevamente el proceso.",
            502
        )
