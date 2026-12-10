"""Contesta 3.47: local latency benchmark; no external AI or messaging."""
import os
import sys
import subprocess
import statistics
import math
from pathlib import Path
from time import perf_counter
from unittest.mock import patch, Mock
from contextlib import closing

ROOT = Path.cwd()
if not (ROOT / 'tests/integration_conversation_346.py').is_file():
    raise SystemExit('ERROR: ejecuta desde bot247-mvp con la etapa 3.46 instalada')
if subprocess.check_output(['git', 'branch', '--show-current'], text=True).strip() != 'feature/ycloud-stability':
    raise SystemExit('ERROR: rama incorrecta')
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'src')]
import integration_conversation_346 as g
f = g.f
from ycloud.event_repository import conectar
from ycloud.services import respuesta_catalogo
from ycloud.conversation_state import leer_contexto

N = 20
samples = {}
def measure(label, operation):
    start = perf_counter()
    result = operation()
    samples.setdefault(label, []).append((perf_counter()-start)*1000)
    return result

def connect():
    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT 1')
            if cur.fetchone() != (1,):
                raise RuntimeError('Conexion invalida')

def main():
    print('CONTESTA 3.47 | LATENCIA LOCAL + SUPABASE', flush=True)
    if not f.db(f.empty) or f.db(g.state) is not None:
        raise SystemExit('ERROR: numeros ficticios ocupados; no se modifico nada')
    env = {'YCLOUD_MODE':'mock','MY_WHATSAPP_NUMBER':g.N,'YCLOUD_TEST_RECIPIENT':g.C,
           'YCLOUD_TENANT_ID':g.T,'YCLOUD_AI_ENABLED':'true','YCLOUD_AI_SINCE':f.started,
           'YCLOUD_AUTO_REPLY_ENABLED':'false','YCLOUD_WORKER_ENABLED':'false'}
    forbidden = Mock(side_effect=AssertionError('Llamada externa prohibida'))
    try:
        with patch.dict(os.environ,env), patch('ycloud.services.responder_con_catalogo',forbidden), patch('ycloud.message_service.enviar_mensaje_whatsapp',forbidden):
            # Warm-up, not counted.
            connect()
            g.message('Me interesa una limpieza dental.')
            context_mid = f.inbound('Cuanto cuesta?')
            for i in range(N):
                measure('Conexion + SELECT 1',connect)
                r=measure('Catalogo (incluye conexion)',lambda:respuesta_catalogo(g.T,'Cuanto cuesta una limpieza dental?'))
                assert '600.00 MXN' in r['answer'], 'Precio inesperado'
                r=measure('Memoria (incluye conexion)',lambda:f.db(lambda c:leer_contexto(c,g.T,g.N,g.C,context_mid)))
                assert r=='limpieza dental', 'Contexto inesperado'
            # Full path: inbound creation and queue admission, processing and readback.
            # Separate processor measurement excludes inbound creation and admission.
            from ycloud.ai_activation import encolar_inteligente
            from ycloud.ai_runtime import procesar_siguiente_ia
            for i in range(N):
                body = 'Cuanto cuesta?' if i%2==0 else 'Cuanto tiempo tarda?'
                start=perf_counter()
                mid=f.inbound(body)
                assert f.db(lambda c:encolar_inteligente(c,mid)), 'Entrada no encolada'
                result=measure('Procesamiento: seleccion a respuesta preparada',lambda:procesar_siguiente_ia(mid))
                assert result and result['estado']=='completed', 'Generacion no completada'
                samples.setdefault('Integral: entrada a respuesta preparada',[]).append((perf_counter()-start)*1000)
                def read(cur):
                    cur.execute("SELECT contenido->>'body' FROM ycloud_test.mensajes WHERE tenant_id=%s AND id=%s",(g.T,result['salida_id']))
                    return cur.fetchone()[0]
                answer=f.db(read)
                assert ('600.00 MXN' if i%2==0 else '30 minutos') in answer, 'Respuesta incorrecta'
                print(f'OK | Muestra {i+1}/{N}',flush=True)
            assert forbidden.call_count==0,'Se intento una llamada externa'
    finally:
        f.db(g.clear)
        if not f.db(f.empty) or f.db(g.state) is not None:
            raise RuntimeError('Limpieza incompleta de registros ficticios')
        print('OK | Registros ficticios eliminados',flush=True)
    print('\nRESULTADOS EN MILISEGUNDOS (p95: rango mas cercano)')
    for label, values in samples.items():
        ordered=sorted(values)
        p95=ordered[math.ceil(.95*len(ordered))-1]
        print(f'{label} | n={len(values)} | media={statistics.mean(values):.1f} | mediana={statistics.median(values):.1f} | p95={p95:.1f} | max={max(values):.1f}')
    print('LLAMADAS EXTERNAS AI/WHATSAPP: 0')
    print('ESTADO: MEDICION COMPLETADA; NO DESPLEGAR')

if __name__=='__main__':
    main()
