"""Contesta 3.44.C: reproducible concurrent-send diagnostic.
Run from repository root. Uses existing integration fixture, no real API/AI.
"""
import asyncio
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

root = Path.cwd()
fixture = root / 'tests' / 'integration_circuit_344.py'
if not fixture.is_file():
    raise SystemExit('ERROR: ejecuta desde bot247-mvp con el commit 4d53a78')
if subprocess.check_output(['git', 'branch', '--show-current'], text=True).strip() != 'feature/ycloud-stability':
    raise SystemExit('ERROR: rama incorrecta')
spec = importlib.util.spec_from_file_location('fixture344', fixture)
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)

async def race():
    first = f.outgoing('Prueba ficticia concurrencia A')
    second = f.outgoing('Prueba ficticia concurrencia B')
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def fake_provider(to, body):
        calls.append(body)
        if body.endswith(' A'):
            entered.set()
            await asyncio.wait_for(release.wait(), timeout=25)
            raise f.YCloudError('rejected', 400,
                provider_error_code='131037', provider_request_id='req_race_344c',
                provider_fbtrace_id='trace_race_344c', provider_api_code='BAD_REQUEST')
        release.set()
        return {'id': 'mock-race-' + f.secrets.token_hex(12),
                'status': 'accepted', 'simulated': True}

    mock = AsyncMock(side_effect=fake_provider)
    with patch('ycloud.message_service.enviar_mensaje_whatsapp', mock):
        async def competing():
            try:
                return await f.enviar_registrado(second)
            finally:
                release.set()
        a = asyncio.create_task(f.enviar_registrado(first))
        b = None
        try:
            await asyncio.wait_for(entered.wait(), timeout=15)
            b = asyncio.create_task(competing())
            # If a future implementation serializes calls, release A after a
            # bounded observation window so that B can finish normally.
            try:
                await asyncio.wait_for(asyncio.shield(b), timeout=8)
            except asyncio.TimeoutError:
                pass
            finally:
                release.set()
            results = await asyncio.gather(a, b, return_exceptions=True)
        finally:
            release.set()
            await asyncio.gather(*[t for t in (a,b) if t is not None], return_exceptions=True)
        f.check('Primer rechazo 131037 registrado', f.row(first)[0:3] == ('failed','131037',400))
        f.check('Canal OPEN tras rechazo', f.db(lambda c:f.canal_bloqueado(c,f.TENANT,f.number)))
        f.check('Dos mensajes distintos: una sola llamada durante transicion', mock.call_count == 1)
        f.check('Segundo mensaje no aceptado por proveedor', f.row(second)[0] in ('pending','failed'))
        late = f.outgoing('Prueba ficticia posterior al bloqueo')
        before = mock.call_count
        result = await f.enviar_registrado(late)
        f.check('Envio posterior al bloqueo sin llamada externa', result is None and mock.call_count == before)
        f.check('Tercer mensaje permanece pendiente', f.row(late)[0] == 'pending')
        print('LLAMADAS SIMULADAS DURANTE TRANSICION:', before)
        print('ESTADO SEGUNDO MENSAJE:', f.row(second)[0])
    f.check('Reactivacion del canal de prueba', f.db(lambda c:f.reactivar_canal(c,f.TENANT,f.number)))
    a_id = f.outgoing('Prueba ficticia normal A')
    b_id = f.outgoing('Prueba ficticia normal B')
    started = asyncio.Event()
    finish = asyncio.Event()

    async def normal_provider(to, body):
        if body.endswith(' A'):
            started.set()
            await asyncio.wait_for(finish.wait(), timeout=25)
        return {'id':'mock-normal-'+f.secrets.token_hex(12),
                'status':'accepted','simulated':True}

    normal = AsyncMock(side_effect=normal_provider)
    with patch('ycloud.message_service.enviar_mensaje_whatsapp', normal):
        task = asyncio.create_task(f.enviar_registrado(a_id))
        try:
            await asyncio.wait_for(started.wait(), timeout=15)
            result = await asyncio.wait_for(f.enviar_registrado(b_id), timeout=10)
            f.check('Canal ocupado difiere segundo envio', result is None and normal.call_count==1 and f.row(b_id)[0]=='pending')
        finally:
            finish.set()
            await task
        result = await f.enviar_registrado(b_id)
        f.check('Canal libre permite segundo envio', bool(result) and result['estado']=='accepted' and normal.call_count==2)
        f.check('Dos envios normales aceptados sin duplicados', f.row(a_id)[0]==f.row(b_id)[0]=='accepted')


if __name__ == '__main__':
    print('CONTESTA 3.44.E | CONCURRENCIA DE MENSAJES DISTINTOS', flush=True)
    if not f.db(f.empty):
        raise SystemExit('ERROR: numeros ficticios ocupados; no se modifico nada')
    env = {'YCLOUD_MODE':'mock','MY_WHATSAPP_NUMBER':f.number,
           'YCLOUD_TEST_RECIPIENT':f.client,'YCLOUD_TENANT_ID':f.TENANT,
           'YCLOUD_AI_ENABLED':'false','YCLOUD_AUTO_REPLY_ENABLED':'false'}
    try:
        with patch.dict(os.environ,env):
            asyncio.run(race())
    finally:
        f.db(f.clean)
        f.check('Registros ficticios eliminados',f.db(f.empty))
    print('RESULTADO CONCURRENCIA: %d/%d' % (sum(f.checks),len(f.checks)))
    print('ESTADO:', 'PRUEBAS SUPERADAS; NO DESPLEGAR TODAVIA' if all(f.checks) else 'REQUIERE CORRECCION; NO DESPLEGAR')
    sys.exit(0 if all(f.checks) else 1)
