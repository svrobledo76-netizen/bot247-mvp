
import os
import sys
from dotenv import load_dotenv
from google import genai
from google.genai import types
from db import get_conn, get_or_create_tenant

load_dotenv()

client = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options={"api_version": "v1beta"}
)

EMBEDDING_MODEL = "gemini-embedding-001"

CHAT_MODEL = "gemini-3.5-flash-lite"
CHAT_MODELS = [CHAT_MODEL, "gemini-3.8-flash"]

TOP_K = 4
MIN_SIMILARITY = 0.0

SYSTEM_PROMPT = """Eres el asistente virtual de un negocio. Respondes SOLO con la información del contexto.

Reglas:
1. Si la respuesta está en el contexto, responde de forma clara y concisa.
2. Si NO está en el contexto, responde exactamente: "No tengo esa información. Puedes consultarlo directamente con el responsable del negocio."
3. Nunca inventes precios, horarios ni políticas.
4. Responde en español, con tono amable y profesional.
"""


def embed(text: str) -> list[float]:
    response = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=[text],
        config=types.EmbedContentConfig(
            output_dimensionality=768
        )
    )
    return response.embeddings[0].values


def retrieve(tenant_id: str, question: str, k: int = TOP_K):
    emb = embed(question)
    conn = get_conn()

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT content,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM chunks
            WHERE tenant_id = %s
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """,
            (emb, tenant_id, emb, k)
        )
        rows = cur.fetchall()

    conn.close()

    return [
        (r[0], float(r[1]))
        for r in rows
        if float(r[1]) >= MIN_SIMILARITY
    ]


def answer(tenant_name: str, question: str) -> dict:
    tenant_id = get_or_create_tenant(tenant_name)

    chunks = retrieve(tenant_id, question)

    if not chunks:
        return {
            "answer": "No tengo esa información. Puedes consultarlo directamente con el responsable del negocio.",
            "sources": [],
            "confidence": 0.0
        }

    context = "\n\n---\n\n".join(c[0] for c in chunks)

    prompt = (
        f"Contexto:\n{context}\n\n"
        f"Pregunta del cliente: {question}\n\n"
        "Respuesta:"
    )

    response = None

    for model_name in CHAT_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.2
                )
            )
            break

        except Exception as e:
            print(
                f"ERROR REAL del modelo {model_name}: "
                f"{type(e).__name__}: {e}",
                flush=True
            )
            continue

    if not response or not response.text:
        return {
            "answer": (
                "Lo siento, nuestro sistema está recibiendo muchas "
                "preguntas en este momento. Por favor, intenta de "
                "nuevo en unos minutos."
            ),
            "sources": [],
            "confidence": 0.0
        }

    return {
        "answer": response.text.strip(),
        "sources": chunks,
        "confidence": max(c[1] for c in chunks)
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Uso: python src/query.py <nombre_negocio> <pregunta>")
        sys.exit(1)

    result = answer(sys.argv[1], sys.argv[2])

    print(f"\nPregunta: {sys.argv[2]}")
    print(f"Respuesta: {result['answer']}")
    print(f"Confianza: {result['confidence']:.2f}")
