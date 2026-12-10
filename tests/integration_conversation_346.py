"""Real database, synthetic numbers only, no external APIs."""
import os
import sys
from pathlib import Path
from unittest.mock import patch, Mock
from uuid import uuid4
from datetime import datetime, timezone, timedelta
import integration_circuit_344 as f
from ycloud.conversation_state import leer_contexto, guardar_contexto, resolver
from ycloud.ai_runtime import procesar_siguiente_ia
from ycloud.ai_activation import encolar_inteligente
from ycloud.circuit_breaker import registrar_bloqueo, reactivar_canal
from ycloud.services import NO_INFO

T,N,C=f.TENANT,f.number,f.client

def state(cur):
    cur.execute('SELECT servicio FROM ycloud_test.estado_conversacional WHERE tenant_id=%s AND negocio=%s AND cliente=%s',(T,N,C))
    return cur.fetchone()

def clear(cur):
    cur.execute('DELETE FROM ycloud_test.estado_conversacional WHERE tenant_id=%s AND negocio=%s AND cliente=%s',(T,N,C))
    f.clean(cur)

def message(body):
    mid=f.inbound(body)
    assert f.db(lambda c:encolar_inteligente(c,mid)), 'No se encolo entrada'
    result=procesar_siguiente_ia(mid)
    assert result and result['estado']=='completed', 'Generacion no completada'
    def read(cur):
        cur.execute("SELECT contenido->>'body' FROM ycloud_test.mensajes WHERE tenant_id=%s AND id=%s",(T,result['salida_id']))
        return cur.fetchone()[0]
    return mid,f.db(read)

if __name__=='__main__':
    if not f.db(f.empty) or f.db(state) is not None:
        raise SystemExit('ERROR: numeros ficticios ocupados')
    env={'YCLOUD_MODE':'mock','MY_WHATSAPP_NUMBER':N,'YCLOUD_TEST_RECIPIENT':C,
         'YCLOUD_TENANT_ID':T,'YCLOUD_AI_ENABLED':'true','YCLOUD_AI_SINCE':f.started,
         'YCLOUD_AUTO_REPLY_ENABLED':'false'}
    fake=Mock(side_effect=AssertionError('No Gemini'))
    try:
        with patch.dict(os.environ,env), patch('ycloud.services.responder_con_catalogo',fake):
            first,answer=message('Me interesa una limpieza dental.')
            f.check('Interes identifica servicio', '600.00 MXN' in answer and f.db(state)==('limpieza dental',))
            second,answer=message('Cuanto cuesta?')
            f.check('Precio persistente', '600.00 MXN' in answer)
            _,answer=message('Cuanto tiempo tarda?')
            f.check('Duracion persistente', '30 minutos' in answer)
            _,answer=message('Y la consulta?')
            f.check('Cambio de servicio', '350.00 MXN' in answer and f.db(state)==('consulta dental',))
            latest,answer=message('Cuanto cuesta?')
            f.check('Precio nuevo contexto', '350.00 MXN' in answer)
            f.check('Mensaje antiguo no sobrescribe', not f.db(lambda c:guardar_contexto(c,T,N,C,first,'limpieza dental')) and f.db(state)==('consulta dental',))
            mid=f.inbound('Cuanto cuesta?')
            f.check('Aislamiento tenant', f.db(lambda c:leer_contexto(c,str(uuid4()),N,C,mid)) is None)
            f.check('Aislamiento cliente', f.db(lambda c:leer_contexto(c,T,N,'+15550000000',mid)) is None)
            f.check('Aislamiento canal', f.db(lambda c:leer_contexto(c,T,'+15550000000',C,mid)) is None)
            def expire(cur):
                cur.execute("UPDATE ycloud_test.estado_conversacional SET actualizado_en=NOW()-INTERVAL '25 hours' WHERE tenant_id=%s AND negocio=%s AND cliente=%s",(T,N,C))
            f.db(expire)
            _,answer=message('Cuanto cuesta?')
            f.check('Caducidad de contexto','servicio' in answer and f.db(state)==(None,))
            message('Y la limpieza?')
            f.db(lambda c:registrar_bloqueo(c,T,N,'131037'))
            f.db(lambda c:reactivar_canal(c,T,N))
            _,answer=message('Cuanto cuesta?')
            f.check('Reactivacion invalida memoria','servicio' in answer and f.db(state)==(None,))
            message('Y la consulta?')
            _,answer=message('Y los implantes?')
            f.check('Servicio desconocido limpia contexto',answer==NO_INFO and f.db(state)==(None,))
            f.check('Sin fallback ni Gemini',fake.call_count==0)
    finally:
        f.db(clear)
        f.check('Limpieza de registros ficticios',f.db(f.empty) and f.db(state) is None)
    print('RESULTADO ESTADO CONVERSACIONAL: %d/%d'%(sum(f.checks),len(f.checks)))
    sys.exit(0 if all(f.checks) else 1)
