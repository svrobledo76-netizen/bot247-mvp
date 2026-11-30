
import os
from datetime import datetime
from dotenv import load_dotenv
from cryptography.fernet import Fernet
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from db import get_conn

load_dotenv()

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events.freebusy",
    "https://www.googleapis.com/auth/calendar.events.owned",
]

TOKEN_URI = "https://oauth2.googleapis.com/token"


def config():
    return {
        "web": {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": TOKEN_URI,
            "redirect_uris": [
                os.environ["GOOGLE_REDIRECT_URI"]
            ],
        }
    }


def cipher():
    return Fernet(
        os.environ["CALENDAR_TOKEN_KEY"].encode()
    )


def encrypt_token(token):
    return cipher().encrypt(token.encode()).decode()


def decrypt_token(token):
    return cipher().decrypt(token.encode()).decode()


def get_connection(tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                SELECT calendar_id,
                       refresh_token_encrypted,
                       timezone,
                       active
                FROM calendar_connections
                WHERE tenant_id = %s
                ''',
                (tenant_id,)
            )

            row = cur.fetchone()

            if not row:
                raise ValueError("Calendario no configurado")

            return {
                "calendar_id": row[0],
                "refresh_token_encrypted": row[1],
                "timezone": row[2],
                "active": row[3],
            }

    finally:
        conn.close()


def make_flow(state=None, code_verifier=None):
    return Flow.from_client_config(
        config(),
        scopes=SCOPES,
        state=state,
        redirect_uri=os.environ["GOOGLE_REDIRECT_URI"],
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )


def get_auth_url(tenant_id):
    get_connection(tenant_id)

    flow = make_flow()

    url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )

    return url, state, flow.code_verifier


def get_credentials(tenant_id):
    data = get_connection(tenant_id)

    if not data["active"]:
        raise ValueError("Calendario pendiente de autorizacion")

    if not data["refresh_token_encrypted"]:
        raise ValueError("Token no disponible")

    credentials = Credentials(
        token=None,
        refresh_token=decrypt_token(
            data["refresh_token_encrypted"]
        ),
        token_uri=TOKEN_URI,
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )

    credentials.refresh(Request())

    return credentials


def get_calendar_service(tenant_id):
    return build(
        "calendar",
        "v3",
        credentials=get_credentials(tenant_id),
        cache_discovery=False,
    )
