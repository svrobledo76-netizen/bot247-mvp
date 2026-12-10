"""Contesta 3.44: integration checks, no external messaging or AI calls.
Run from repository root with the existing virtual environment.
"""
import asyncio
import os
import sys
import secrets
import subprocess
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, AsyncMock, Mock
from uuid import UUID

ROOT = Path.cwd()
if not (ROOT / 'src/ycloud/circuit_breaker.py').is_file():
    raise SystemExit('ERROR: ejecuta desde la carpeta bot247-mvp')
branch = subprocess.check_output(['git','branch','--show-current'], text=True).strip()
if branch != 'feature/ycloud-stability':
    raise SystemExit('ERROR: rama incorrecta: ' + branch)
sys.path.insert(0, str(ROOT / 'src'))
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg2.extras import Json
from ycloud.event_repository import conectar
from ycloud.circuit_breaker import canal_bloqueado, registrar_bloqueo, reactivar_canal
from ycloud.ai_activation import encolar_inteligente, TENANT_DEMO
from ycloud.ai_runtime import procesar_siguiente_ia
from ycloud.auto_reply import encolar_respuesta
from ycloud.auto_dispatch import seleccionar_respuesta
from ycloud.ai_dispatch import seleccionar_respuesta_ia
from ycloud.message_service import registrar_salida, enviar_registrado
from ycloud.ycloud_client import YCloudError

TENANT = str(UUID(os.environ['YCLOUD_TENANT_ID']))
if TENANT != TENANT_DEMO:
    raise SystemExit('ERROR: tenant no es el de demostracion')
# Numbers are synthetic, never contacted. Unique for this run.
number = '+1555' + str(secrets.randbelow(10000000)).zfill(7)
client = '+1555' + str(secrets.randbelow(10000000)).zfill(7)
while client == number:
    client = '+1555' + str(secrets.randbelow(10000000)).zfill(7)
if {number, client} & {os.getenv('MY_WHATSAPP_NUMBER'), os.getenv('YCLOUD_TEST_RECIPIENT')}:
    raise SystemExit('ERROR: colision con numero configurado')
checks = []
ids = []
started = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
config = {'tenant_id': TENANT, 'cliente': client, 'negocio': number, 'desde': datetime.fromisoformat(started)}

def check(label, ok):
    checks.append(bool(ok))
    print(('OK' if ok else 'ERROR') + ' | ' + label, flush=True)

def db(fn):
    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:
            return fn(cur)

def inbound(body):
    def insert(cur):
        cur.execute('''INSERT INTO ycloud_test.mensajes
          (tenant_id,direccion,de,para,tipo,contenido,estado)
          VALUES (%s,'inbound',%s,%s,'text',%s,'received') RETURNING id''',
          (TENANT,client,number,Json({'body':body})))
        return str(cur.fetchone()[0])
    mid = db(insert)
    ids.append(mid)
    return mid

def row(mid):
    def get(cur):
        cur.execute('''SELECT estado,provider_error_code,provider_http_status,
          provider_request_id,provider_fbtrace_id,provider_api_code
          FROM ycloud_test.mensajes WHERE tenant_id=%s AND id=%s''',(TENANT,mid))
        return cur.fetchone()
    return db(get)

def outgoing(body):
    mid=registrar_salida(client,body)
    ids.append(mid)
    return mid

def clean(cur):
    # Only the isolated synthetic conversation. Verify scope before starting.
    cur.execute('''DELETE FROM ycloud_test.generaciones WHERE tenant_id=%s
      AND mensaje_entrada_id IN (SELECT id FROM ycloud_test.mensajes
      WHERE tenant_id=%s AND direccion='inbound' AND de=%s AND para=%s)''',
      (TENANT,TENANT,client,number))
    for direction,src,dst in [('outbound',number,client),('inbound',client,number)]:
        cur.execute('DELETE FROM ycloud_test.mensajes WHERE tenant_id=%s AND direccion=%s AND de=%s AND para=%s', (TENANT,direction,src,dst))
    cur.execute('DELETE FROM ycloud_test.channel_blocks WHERE tenant_id=%s AND phone_number=%s',(TENANT,number))

def empty(cur):
    cur.execute('''SELECT NOT EXISTS (SELECT 1 FROM ycloud_test.mensajes
       WHERE tenant_id=%s AND (de IN (%s,%s) OR para IN (%s,%s)))
       AND NOT EXISTS (SELECT 1 FROM ycloud_test.channel_blocks
       WHERE tenant_id=%s AND phone_number IN (%s,%s))''',
       (TENANT,number,client,number,client,TENANT,number,client))
    return cur.fetchone()[0]

async def run():
    question=inbound('Cuanto cuesta una limpieza dental?')
    hello=inbound('Hola Contesta')
    check('Generacion admitida antes del bloqueo', bool(db(lambda c:encolar_inteligente(c,question))))
    check('Saludo admitido antes del bloqueo', bool(db(lambda c:encolar_respuesta(c,hello))))
    mid=outgoing('Prueba rechazo administrativo')
    provider=AsyncMock(side_effect=YCloudError('rejected',400,provider_error_code='131037',provider_request_id='req_344',provider_fbtrace_id='trace_344',provider_api_code='BAD_REQUEST'))
    with patch('ycloud.message_service.enviar_mensaje_whatsapp',provider):
        result=await enviar_registrado(mid)
        check('Rechazo registrado',result['estado']=='failed')
        check('Cinco campos persistidos',row(mid)==('failed','131037',400,'req_344','trace_344','BAD_REQUEST'))
        check('Bloqueo visible en nueva conexion',db(lambda c:canal_bloqueado(c,TENANT,number)))
        new=inbound('Cuanto cuesta una consulta dental?')
        greeting=inbound('Hola Contesta')
        check('Nueva generacion no admitida',db(lambda c:encolar_inteligente(c,new)) is None)
        check('Nuevo saludo no admitido',db(lambda c:encolar_respuesta(c,greeting)) is None)
        responder=Mock(side_effect=AssertionError('Gemini no debe ejecutarse'))
        check('Generacion pendiente no procesada',procesar_siguiente_ia(question,responder=responder) is None and responder.call_count==0)
        check('Despacho fijo detenido',db(seleccionar_respuesta) is None)
        check('Despacho inteligente detenido',db(lambda c:seleccionar_respuesta_ia(c,config)) is None)
        a,b=outgoing('Prueba bloqueada A'),outgoing('Prueba bloqueada B')
        results=await asyncio.gather(enviar_registrado(a),enviar_registrado(b))
        check('Dos envios concurrentes rechazados sin API',results==[None,None] and provider.call_count==1)
        check('Mensajes bloqueados no cambiaron a sending',row(a)[0]==row(b)[0]=='pending')
    check('Reactivacion manual',db(lambda c:reactivar_canal(c,TENANT,number)))
    check('Canal disponible',not db(lambda c:canal_bloqueado(c,TENANT,number)))
    # Old queued work must not be replayed after reopening.
    old_fixed=db(seleccionar_respuesta)
    responder=Mock(return_value={'answer':'Respuesta ficticia','sources':['demo']})
    old_ai=procesar_siguiente_ia(question,responder=responder)
    check('Reactivacion no recupera saludo antiguo',old_fixed is None)
    check('Reactivacion no genera respuesta antigua',old_ai is None and responder.call_count==0)
    check('Envios pendientes anteriores cerrados',row(a)[0]==row(b)[0]=='failed')
    def old_generation(cur):
        cur.execute("SELECT estado, ultimo_error FROM ycloud_test.generaciones WHERE tenant_id=%s AND mensaje_entrada_id=%s",(TENANT,question))
        return cur.fetchone()
    check('Generacion anterior cerrada con motivo',db(old_generation)==('failed','channel_reactivated'))
    # Delayed processing of inbound messages already stored during OPEN.
    check('Entrada antigua no vuelve a encolar IA',db(lambda c:encolar_inteligente(c,new)) is None)
    check('Entrada antigua no vuelve a encolar saludo',db(lambda c:encolar_respuesta(c,greeting)) is None)
    fresh_question=inbound('Cuanto cuesta una limpieza dental?')
    fresh_hello=inbound('Hola Contesta')
    check('Nueva pregunta admitida tras reactivar',bool(db(lambda c:encolar_inteligente(c,fresh_question))))
    check('Nuevo saludo admitido tras reactivar',bool(db(lambda c:encolar_respuesta(c,fresh_hello))))
    responder=Mock(return_value={'answer':'Respuesta ficticia','sources':['demo']})
    generated=procesar_siguiente_ia(fresh_question,responder=responder)
    check('Nueva generacion funciona sin Gemini real',bool(generated) and generated.get('estado')=='completed' and responder.call_count==1)
    check('Nuevo saludo seleccionable',db(seleccionar_respuesta) is not None)
    # Same-message reservation: only one provider call, even with simultaneous attempts.
    fresh=outgoing('Prueba concurrencia mismo mensaje')
    async def simulated(*args,**kwargs):
        await asyncio.sleep(0.1)
        return {'id':'mock-344-'+secrets.token_hex(12),'status':'accepted','simulated':True}
    mock=AsyncMock(side_effect=simulated)
    with patch('ycloud.message_service.enviar_mensaje_whatsapp',mock):
        results=await asyncio.gather(enviar_registrado(fresh),enviar_registrado(fresh),return_exceptions=True)
    check('Mismo mensaje: una sola llamada',mock.call_count==1 and row(fresh)[0]=='accepted')

if __name__=='__main__':
    print('CONTESTA 3.44.B | PRUEBAS INTEGRALES',flush=True)
    if not db(empty):
        raise SystemExit('ERROR: numeros de prueba ocupados; no se modifico nada')
    env={'YCLOUD_MODE':'mock','MY_WHATSAPP_NUMBER':number,'YCLOUD_TEST_RECIPIENT':client,
         'YCLOUD_TENANT_ID':TENANT,'YCLOUD_AI_ENABLED':'true','YCLOUD_AI_SINCE':started,
         'YCLOUD_AUTO_REPLY_ENABLED':'true','YCLOUD_AUTO_REPLY_SINCE':started}
    try:
        with patch.dict(os.environ,env):
            asyncio.run(run())
    finally:
        db(clean)
        check('Registros ficticios eliminados',db(empty))
    print('RESULTADO INTEGRAL: %d/%d' % (sum(checks),len(checks)))
    suite=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests'])
    print('SUITE AUTOMATIZADA:', 'OK' if suite.returncode==0 else 'ERROR')
    if not all(checks) or suite.returncode:
        print('ESTADO: REQUIERE CORRECCIONES; NO DESPLEGAR')
        sys.exit(1)
    print('ESTADO: PRUEBAS SUPERADAS; NO DESPLEGAR TODAVIA')
