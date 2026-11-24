"""Seguridad de cuentas: sesiones que caen al cambiar la contraseña, recuperar la contraseña por WhatsApp
y verificación en dos pasos (TOTP) con códigos de respaldo."""
import re
import time
from datetime import timedelta

import pytest

from extensions import db
from models import Usuario, ahora_utc
from services import seguridad, whatsapp_svc
from tests.conftest import crear_usuario, login, PASSWORD


@pytest.fixture
def mensajes(monkeypatch):
    enviados = []
    monkeypatch.setattr(whatsapp_svc, '_enviar', lambda numero, texto: enviados.append((numero, texto)) or True)
    return enviados


def _codigo_de(mensajes):
    return re.search(r'\*(\d{6})\*', mensajes[-1][1]).group(1)


def _totp_actual(usuario):
    return seguridad._codigo_totp(seguridad._secreto(usuario), int(time.time()) // 30)


class TestSesiones:

    def test_cambiar_contrasena_cierra_las_otras_sesiones(self, app):
        u = crear_usuario('ana@test.com')
        a, b = app.test_client(), app.test_client()
        login(a, u)
        login(b, u)
        assert b.get('/auth/cambiar-password').status_code == 200
        r = a.post('/auth/cambiar-password', data={'actual': PASSWORD, 'password': 'NuevaClave123',
                                                    'password2': 'NuevaClave123'})
        assert r.status_code == 302 and u.sesion_version == 1
        assert a.get('/auth/cambiar-password').status_code == 200            # este navegador sigue dentro
        assert b.get('/auth/cambiar-password').status_code == 302            # el otro quedó fuera

    def test_sesiones_viejas_siguen_valiendo_mientras_no_cambie(self, client):
        u = crear_usuario('ana@test.com')
        with client.session_transaction() as s:
            s['_user_id'] = str(u.id)                                         # formato anterior: solo el id
        assert client.get('/auth/cambiar-password').status_code == 200


class TestRecuperar:

    def test_por_correo(self, client, mensajes):
        u = crear_usuario('ana@test.com', whatsapp='18095551234')
        r = client.post('/auth/recuperar', data={'identificador': 'ANA@test.com'})
        assert r.status_code == 302 and r.headers['Location'].endswith('/auth/recuperar/codigo')
        assert mensajes and mensajes[-1][0] == '18095551234'
        codigo = _codigo_de(mensajes)
        assert u.reset_hash and codigo not in u.reset_hash                    # se guarda solo el hash
        r = client.post('/auth/recuperar/codigo', data={'identificador': 'ana@test.com', 'codigo': codigo,
                                                         'password': 'OtraClave123', 'password2': 'OtraClave123'})
        assert r.status_code == 302 and u.check_password('OtraClave123')
        assert u.reset_hash is None and u.sesion_version == 1
        r = client.post('/auth/login', data={'email': 'ana@test.com', 'password': 'OtraClave123'})
        assert r.status_code == 302

    def test_por_telefono(self, client, mensajes):
        crear_usuario('ana@test.com', telefono='809-555-7777')
        client.post('/auth/recuperar', data={'identificador': '(809) 555 7777'})
        assert mensajes

    def test_cuenta_que_no_existe_misma_respuesta(self, client, mensajes):
        r = client.post('/auth/recuperar', data={'identificador': 'nadie@test.com'}, follow_redirects=True)
        assert 'Si los datos corresponden a una cuenta' in r.get_data(as_text=True) and not mensajes

    def test_cinco_intentos_y_se_bloquea(self, client, mensajes):
        u = crear_usuario('ana@test.com')
        client.post('/auth/recuperar', data={'identificador': 'ana@test.com'})
        codigo = _codigo_de(mensajes)
        malo = '000000' if codigo != '000000' else '111111'
        for _ in range(5):
            r = client.post('/auth/recuperar/codigo', data={'identificador': 'ana@test.com', 'codigo': malo,
                                                             'password': 'OtraClave123', 'password2': 'OtraClave123'})
            assert r.status_code == 400
        r = client.post('/auth/recuperar/codigo', data={'identificador': 'ana@test.com', 'codigo': codigo,
                                                         'password': 'OtraClave123', 'password2': 'OtraClave123'})
        assert r.status_code == 400 and not u.check_password('OtraClave123')

    def test_codigo_vencido(self, client, mensajes):
        u = crear_usuario('ana@test.com')
        client.post('/auth/recuperar', data={'identificador': 'ana@test.com'})
        u.reset_expira = ahora_utc() - timedelta(minutes=1)
        db.session.commit()
        r = client.post('/auth/recuperar/codigo', data={'identificador': 'ana@test.com', 'codigo': _codigo_de(mensajes),
                                                         'password': 'OtraClave123', 'password2': 'OtraClave123'})
        assert r.status_code == 400 and 'venció' in r.get_data(as_text=True)

    def test_enlace_en_el_login(self, client):
        assert '/auth/recuperar' in client.get('/auth/login').get_data(as_text=True)


class TestSegundoFactor:

    def _activar(self, client, u):
        login(client, u)
        html = client.get('/auth/seguridad').get_data(as_text=True)
        assert 'data:image/png;base64' in html
        with client.session_transaction() as s:
            secreto = s['totp_nuevo']
        codigo = seguridad._codigo_totp(secreto, int(time.time()) // 30)
        html = client.post('/auth/seguridad', data={'accion': 'activar', 'codigo': codigo}).get_data(as_text=True)
        assert u.totp_activo and seguridad._secreto(u) == secreto and secreto not in (u.totp_secreto or '')
        respaldo = re.findall(r'>([0-9A-F]{4}-[0-9A-F]{4})<', html)
        assert len(respaldo) == 8
        client.get('/auth/logout')
        return respaldo

    def test_login_pide_el_codigo(self, client, admin_user):
        self._activar(client, admin_user)
        r = client.post('/auth/login', data={'email': admin_user.email, 'password': PASSWORD})
        assert r.headers['Location'].endswith('/auth/2fa/verificar')
        assert client.get('/admin/dashboard').status_code == 302              # todavía no está dentro
        r = client.post('/auth/2fa/verificar', data={'codigo': '000000' if _totp_actual(admin_user) != '000000' else '111111'})
        assert r.status_code == 200 and 'Código incorrecto' in r.get_data(as_text=True)
        r = client.post('/auth/2fa/verificar', data={'codigo': _totp_actual(admin_user)})
        assert r.status_code == 302 and client.get('/admin/dashboard').status_code == 200

    def test_codigo_de_respaldo_sirve_una_vez(self, client):
        u = crear_usuario('ana@test.com')
        respaldo = self._activar(client, u)
        for intento, esperado in ((1, 302), (2, 200)):
            client.get('/auth/logout')
            client.post('/auth/login', data={'email': 'ana@test.com', 'password': PASSWORD})
            r = client.post('/auth/2fa/verificar', data={'codigo': respaldo[0].lower()})
            assert r.status_code == esperado, intento
        assert seguridad.codigos_respaldo_restantes(u) == 7

    def test_sin_contrasena_no_hay_segundo_paso(self, client):
        assert client.get('/auth/2fa/verificar').status_code == 302

    def test_tiempo_vencido(self, client):
        u = crear_usuario('ana@test.com')
        self._activar(client, u)
        client.post('/auth/login', data={'email': 'ana@test.com', 'password': PASSWORD})
        with client.session_transaction() as s:
            s['2fa']['t'] -= 10 * 60
            s.modified = True
        r = client.post('/auth/2fa/verificar', data={'codigo': _totp_actual(u)})
        assert r.status_code == 302 and r.headers['Location'].endswith('/auth/login')

    def test_desactivar_pide_codigo(self, client):
        u = crear_usuario('ana@test.com')
        self._activar(client, u)
        client.post('/auth/login', data={'email': 'ana@test.com', 'password': PASSWORD})
        client.post('/auth/2fa/verificar', data={'codigo': _totp_actual(u)})
        client.post('/auth/seguridad', data={'accion': 'desactivar', 'codigo': '123'})
        assert u.totp_activo
        client.post('/auth/seguridad', data={'accion': 'desactivar', 'codigo': _totp_actual(u)})
        assert not u.totp_activo and u.totp_secreto is None

    def test_aviso_al_admin_sin_2fa(self, client, admin_user):
        login(client, admin_user)
        assert 'no tiene verificación en dos pasos' in client.get('/admin/dashboard').get_data(as_text=True)

    def test_comando_quitar_2fa(self, app, client):
        u = crear_usuario('ana@test.com')
        self._activar(client, u)
        r = app.test_cli_runner().invoke(args=['quitar-2fa', '--email', 'ana@test.com'])
        assert 'desactivada' in r.output and not u.totp_activo and u.sesion_version == 1

    def test_vectores_rfc6238(self):
        import base64
        sec = base64.b32encode(b'12345678901234567890').decode()
        assert seguridad.totp_valido(sec, '287082', ahora=59)
        assert seguridad.totp_valido(sec, '050471', ahora=1111111111)
        assert not seguridad.totp_valido(sec, '050471', ahora=1111111111 + 120)
