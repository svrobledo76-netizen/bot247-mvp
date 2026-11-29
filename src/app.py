import streamlit as st
import os
from dotenv import load_dotenv
from google import genai
from google.genai import types
from db import get_conn, get_or_create_tenant
import ingest # Reutilizamos la lógica de ingesta
from query import answer # Importamos la lógica de respuesta

# Cargar variables de entorno (Streamlit usa Secrets, localmente usa .env)
load_dotenv()

# Configuración de la página
st.set_page_config(page_title="Conecta - Que no se te escape ningún cliente", page_icon="🤖", layout="centered")

# Encabezado con Branding
st.title("🤖 Conecta")
st.markdown("**Que no se te escape ningún cliente.** Sube tu documento (PDF o TXT) y empieza a chatear con tu asistente 24/7.")

# 1. Sección para subir el archivo
st.divider()
nombre_negocio = st.text_input("Nombre de tu negocio:", "Mi Negocio")
archivo_subido = st.file_uploader("Sube tu archivo (PDF o TXT)", type=["pdf", "txt"])

if st.button("Entrenar Bot", type="primary"):
    if archivo_subido and nombre_negocio:
        # Construimos la ruta segura para guardar el archivo temporal
        base_dir = os.path.dirname(os.path.dirname(__file__)) # Sube a la carpeta raíz bot247-mvp
        data_dir = os.path.join(base_dir, "data")
        os.makedirs(data_dir, exist_ok=True)
        ruta_temp = os.path.join(data_dir, archivo_subido.name)
        
        # Guardamos el archivo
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
                
                # Guardamos el negocio en la sesión y limpiamos el chat anterior
                st.session_state["negocio_activo"] = nombre_negocio
                st.session_state.messages = []
                
                st.success(f"✅ ¡Bot entrenado con éxito para {nombre_negocio}!")
            except Exception as e:
                st.error(f"Error al entrenar: {e}")
    else:
        st.warning("Por favor, escribe el nombre del negocio y sube un archivo.")

# 2. Sección de Chat
if "negocio_activo" in st.session_state:
    st.divider()
    st.subheader(f"Chatea con el bot de: {st.session_state['negocio_activo']}")
    
    # Inicializar historial de chat si no existe
    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Mostrar historial
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    # Input del usuario
    if prompt := st.chat_input("Escribe tu pregunta aquí..."):
        # Mostrar mensaje del usuario
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Generar respuesta del bot
        with st.chat_message("assistant"):
            with st.spinner("Pensando..."):
                try:
                    # Llamamos a la función answer de query.py
                    resultado = answer(st.session_state["negocio_activo"], prompt)
                    respuesta = resultado["answer"]
                    
                    # Mostrar respuesta y guardar en historial
                    st.markdown(respuesta)
                    st.session_state.messages.append({"role": "assistant", "content": respuesta})
                except Exception as e:
                    st.error(f"Error: {e}")