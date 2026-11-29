import streamlit as st
import os
from dotenv import load_dotenv
from google import genai
from google.genai import types
from db import get_conn, get_or_create_tenant
import ingest # Reutilizamos tu lógica de ingesta

load_dotenv()
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={'api_version': 'v1beta'})
CHAT_MODEL = "gemini-3.5-flash"
EMBEDDING_MODEL = "gemini-embedding-001"

# Configuración de la página
st.set_page_config(page_title="Bot247 - Tu Asistente", page_icon="🤖")
st.title("🤖 Crea tu propio Bot 24/7")
st.markdown("Sube un documento (PDF o TXT) con la información de tu negocio y empieza a chatear con tu asistente virtual.")

# 1. Sección para subir el archivo
nombre_negocio = st.text_input("Nombre de tu negocio:", "Mi Negocio")
archivo_subido = st.file_uploader("Sube tu archivo (PDF o TXT)", type=["pdf", "txt"])

if st.button("Entrenar Bot"):
    if archivo_subido and nombre_negocio:
        # Guardamos el archivo temporalmente
        ruta_temp = f"data/{archivo_subido.name}"
        with open(ruta_temp, "wb") as f:
            f.write(archivo_subido.getbuffer())
        
        with st.spinner("Entrenando al bot (leyendo y convirtiendo a números)..."):
            try:
                # Usamos tu script de ingesta
                tenant_id = get_or_create_tenant(nombre_negocio)
                text = ingest.extract_text(ruta_temp)
                chunks = ingest.chunk_text(text)
                embeddings = ingest.embed(chunks)
                
                conn = get_conn()
                with conn, conn.cursor() as cur:
                    cur.execute("INSERT INTO documents (tenant_id, filename) VALUES (%s, %s) RETURNING id", (tenant_id, os.path.basename(ruta_temp)))
                    doc_id = cur.fetchone()[0]
                    for chunk, emb in zip(chunks, embeddings):
                        cur.execute(
                            "INSERT INTO chunks (document_id, tenant_id, content, embedding) VALUES (%s, %s, %s, %s::vector)",
                            (doc_id, tenant_id, chunk, emb)
                        )
                conn.close()
                st.success(f"✅ ¡Bot entrenado con éxito para {nombre_negocio}!")
                st.session_state["negocio_activo"] = nombre_negocio
            except Exception as e:
                st.error(f"Error al entrenar: {e}")

# 2. Sección de Chat
if "negocio_activo" in st.session_state:
    st.divider()
    st.subheader(f"Chatea con el bot de: {st.session_state['negocio_activo']}")
    
    # Historial de chat
    if "messages" not in st.session_state:
        st.session_state.messages = []

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    # Input del usuario
    if prompt := st.chat_input("Escribe tu pregunta aquí..."):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Pensando..."):
                try:
                    # Lógica de búsqueda y respuesta
                    from query import answer
                    resultado = answer(st.session_state["negocio_activo"], prompt)
                    respuesta = resultado["answer"]
                    st.markdown(respuesta)
                    st.session_state.messages.append({"role": "assistant", "content": respuesta})
                except Exception as e:
                    st.error(f"Error: {e}")