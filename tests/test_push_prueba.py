from extensions import db
from models import PushToken
from services import push_svc
from tests.conftest import login, crear_usuario

URL = '/admin/configuracion/test-push'
WEB = '{"apiKey":"x","projectId":"p","messagingSenderId":"1","appId":"a"}'


def _cfg(app, tmp_path, web=WEB, vapid='Bxyz', cred=True):
    ruta = tmp_path / 'cred.json'
    if cred:
        ruta.write_text('{}')
    app.config.update(FIREBASE_WEB_CONFIG=web, FIREBASE_VAPID_PUBLIC=vapid, FIREBASE_CREDENTIALS_PATH=str(ruta))


class TestPushPrueba:

    def test_solo_admin(self, client, app):
        login(client, crear_usuario('x@test.com'))
        assert client.post(URL).status_code in (302, 403, 404)

    def test_web_config_invalido(self, client, app, tmp_path, admin_user):
        _cfg(app, tmp_path, web='const firebaseConfig = {apiKey: "x"}')
        login(client, admin_user)
        r = client.post(URL).get_json()
        assert not r['ok'] and 'JSON válido' in r['msg']

    def test_archivo_no_existe(self, client, app, tmp_path, admin_user):
        _cfg(app, tmp_path, cred=False)
        login(client, admin_user)
        r = client.post(URL).get_json()
        assert not r['ok'] and 'No existe el archivo' in r['msg']

    def test_sin_suscripcion(self, client, app, tmp_path, admin_user, monkeypatch):
        _cfg(app, tmp_path)
        monkeypatch.setattr(push_svc, '_inicializar_firebase', lambda: True)
        login(client, admin_user)
        r = client.post(URL).get_json()
        assert not r['ok'] and r['sin_suscripcion']

    def test_envia_a_mis_navegadores(self, client, app, tmp_path, admin_user, monkeypatch):
        _cfg(app, tmp_path)
        enviados = []
        monkeypatch.setattr(push_svc, '_inicializar_firebase', lambda: True)
        monkeypatch.setattr(push_svc, 'enviar_push', lambda t, *a, **k: enviados.append(t) or t != 'malo')
        otro = crear_usuario('otro@test.com', rol='admin')
        db.session.add_all([PushToken(usuario_id=admin_user.id, token='bueno'),
                            PushToken(usuario_id=admin_user.id, token='malo'),
                            PushToken(usuario_id=otro.id, token='ajeno')])
        db.session.commit()
        login(client, admin_user)
        r = client.post(URL).get_json()
        assert r['ok'] and '1 de 2' in r['msg'] and sorted(enviados) == ['bueno', 'malo']

    def test_boton_en_panel(self, client, app, tmp_path, admin_user):
        _cfg(app, tmp_path)
        login(client, admin_user)
        html = client.get('/admin/configuracion').get_data(as_text=True)
        assert 'Enviar notificación de prueba' in html and 'Activar en este navegador' in html
