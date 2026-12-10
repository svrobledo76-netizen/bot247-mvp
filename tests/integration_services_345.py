"""Run from repo root. No AI, no WhatsApp; DB mutations rolled back."""
import sys
from pathlib import Path
from contextlib import closing
from decimal import Decimal
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path.cwd()/"src"))
from dotenv import load_dotenv
load_dotenv(".env")
from ycloud.event_repository import conectar
from ycloud.services import buscar_precio, responder_con_catalogo, NO_INFO
from ycloud.ai_context import contextualizar_pregunta
from ycloud.ai_activation import TENANT_DEMO
from uuid import uuid4

checks=[]
def check(label, ok):
    checks.append(bool(ok)); print(("OK" if ok else "ERROR")+" | "+label,flush=True)

with closing(conectar()) as conn:
    try:
        with conn.cursor() as cur:
            for name, price in [("limpieza dental",600),("consulta dental",350),("extraccion dental",900),("ortodoncia",450)]:
                row=buscar_precio(cur,TENANT_DEMO,name)
                check("Precio autorizado: "+name, bool(row) and row[1]==Decimal(price) and row[2])
            check("Sin coincidencia parcial",buscar_precio(cur,TENANT_DEMO,"limpieza") is None)
            check("Aislamiento tenant",buscar_precio(cur,str(uuid4()),"limpieza dental") is None)
            cur.execute("UPDATE ycloud_test.servicios SET activo=false WHERE tenant_id=%s AND nombre_normalizado='limpieza dental'",(TENANT_DEMO,))
            check("Servicio inactivo distinguible",buscar_precio(cur,TENANT_DEMO,"limpieza dental")[2] is False)
    finally:
        conn.rollback()

fallback=Mock(side_effect=AssertionError("No llamar IA"))
for q, expected in [("Cuanto cuesta una limpieza dental?","600.00 MXN"),("Cuanto cuesta una consulta dental?","350.00 MXN"),("Cuanto cuesta una cirugia de implantes dentales?",NO_INFO)]:
    check("Ruta directa: "+q,expected in responder_con_catalogo(TENANT_DEMO,q,fallback=fallback)["answer"])
q=contextualizar_pregunta("Cuanto cuesta?",[{"role":"user","content":"Cuanto cuesta una limpieza dental?"}])
check("Precio contextual", "600.00 MXN" in responder_con_catalogo(TENANT_DEMO,q,fallback=fallback)["answer"])
check("Cero llamadas a fallback",fallback.call_count==0)
fallback=Mock(return_value={"answer":"Horario ficticio","sources":["demo"]})
check("Ruta RAG conservada",responder_con_catalogo(TENANT_DEMO,"Que dias y en que horarios atienden?",fallback=fallback)["answer"]=="Horario ficticio" and fallback.call_count==1)
print("RESULTADO CATALOGO: %s/%s"%(sum(checks),len(checks)))
raise SystemExit(0 if all(checks) else 1)
