import os
import sys
import pdfplumber
import tiktoken
from dotenv import load_dotenv
from google import genai
from google.genai import types
from db import get_conn, get_or_create_tenant

load_dotenv()
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={'api_version': 'v1beta'})

EMBEDDING_MODEL = "gemini-embedding-001"
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

def extract_text(path: str) -> str:
    if path.lower().endswith(".pdf"):
        text = ""
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                text += (page.extract_text() or "") + "\n"
        return text
    with open(path, "r", encoding="utf-8") as f:
        return f.read()

def chunk_text(text: str) -> list[str]:
    enc = tiktoken.get_encoding("cl100k_base")
    tokens = enc.encode(text)
    chunks = []
    i = 0
    while i < len(tokens):
        chunks.append(enc.decode(tokens[i:i + CHUNK_SIZE]))
        i += CHUNK_SIZE - CHUNK_OVERLAP
    return [c for c in chunks if c.strip()]

def embed(texts: list[str]) -> list[list[float]]:
    response = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=texts,
        config=types.EmbedContentConfig(output_dimensionality=768) # <-- Aquí comprimimos a 768
    )
    return [e.values for e in response.embeddings]

def ingest(tenant_name: str, filepath: str):
    tenant_id = get_or_create_tenant(tenant_name)
    text = extract_text(filepath)
    chunks = chunk_text(text)
    print(f"Documento: {filepath}")
    print(f"Chunks generados: {len(chunks)}")
    embeddings = embed(chunks)

    conn = get_conn()
    with conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (tenant_id, filename) VALUES (%s, %s) RETURNING id",
            (tenant_id, os.path.basename(filepath))
        )
        doc_id = cur.fetchone()[0]
        for chunk, emb in zip(chunks, embeddings):
            cur.execute(
                """INSERT INTO chunks (document_id, tenant_id, content, embedding)
                   VALUES (%s, %s, %s, %s::vector)""",
                (doc_id, tenant_id, chunk, emb)
            )
    conn.close()
    print(f"✅ Ingesta completa. Tenant: {tenant_name}")

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Uso: python src/ingest.py <nombre_negocio> <archivo>")
        sys.exit(1)
    ingest(sys.argv[1], sys.argv[2])