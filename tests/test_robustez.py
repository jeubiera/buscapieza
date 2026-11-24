from decimal import Decimal

from sqlalchemy import event

from extensions import db
from models import AvisoAdmin, Publicacion
from services import limites, config_svc, cloudinary_svc
from tests.conftest import login, crear_usuario, PASSWORD
from tests.test_solicitudes import PNG_1PX
from tests.test_ventas import _vendedor, _publicar, _aprobar


class TestLimiteLogin:

    def test_bloquea_tras_5_fallos_y_desbloquea_al_acertar(self, client, app):
        app.config['LIMITAR_INTENTOS'] = True
        limites.reiniciar()
        crear_usuario('ana@test.com')
        for _ in range(5):
            r = client.post('/auth/login', data={'email': 'ana@test.com', 'password': 'mala'})
            assert r.status_code == 200
        r = client.post('/auth/login', data={'email': 'ana@test.com', 'password': PASSWORD})
        assert r.status_code == 429 and 'Demasiados intentos' in r.get_data(as_text=True)
        # Otra cuenta desde la misma IP aún puede entrar (límite por IP es 20)
        crear_usuario('beto@test.com')
        assert client.post('/auth/login', data={'email': 'beto@test.com', 'password': PASSWORD}).status_code == 302
        limites.reiniciar()

    def test_registro_por_ip(self, client, app):
        app.config['LIMITAR_INTENTOS'] = True
        limites.reiniciar()
        for i in range(10):
            limites.registrar('registro-ip:127.0.0.1', 3600)
        r = client.post('/auth/registro', data={'nombre': 'Bot', 'email': 'bot@test.com', 'telefono': '8095550000',
                                                'password': 'Clave12345', 'password2': 'Clave12345', 'rol': 'cliente'})
        assert r.status_code == 302
        from models import Usuario
        assert not Usuario.query.filter_by(email='bot@test.com').first()
        limites.reiniciar()

    def test_desactivado_en_tests(self, app):
        assert app.config['LIMITAR_INTENTOS'] is False


class TestPanelEntrada:

    def test_quita_prefijo_env(self):
        d = config_svc.normalizar_entrada({'FIREBASE_CREDENTIALS_PATH': r' FIREBASE_CREDENTIALS_PATH=C:\BuscatodoRD\x.json '})
        assert d['FIREBASE_CREDENTIALS_PATH'] == r'C:\BuscatodoRD\x.json'

    def test_cloudinary_url(self):
        d = config_svc.normalizar_entrada({'CLOUDINARY_CLOUD_NAME': 'CLOUDINARY_URL=cloudinary://123456:AbC-xyz@MiNube',
                                           'CLOUDINARY_API_KEY': '', 'CLOUDINARY_API_SECRET': ''})
        assert (d['CLOUDINARY_CLOUD_NAME'], d['CLOUDINARY_API_KEY'], d['CLOUDINARY_API_SECRET']) == ('MiNube', '123456', 'AbC-xyz')


class TestPruebaFotos:

    def test_local_funciona(self, client, app, tmp_path, admin_user):
        app.config['UPLOAD_FOLDER'] = str(tmp_path)
        login(client, admin_user)
        r = client.post('/admin/configuracion/test-fotos').get_json()
        assert r['ok'] and 'disco' in r['msg']
        assert list(tmp_path.iterdir()) == []                   # la borró

    def test_cloudinary_malo_explica(self, client, app, admin_user, monkeypatch):
        app.config.update(CLOUDINARY_CLOUD_NAME='x', CLOUDINARY_API_KEY='1', CLOUDINARY_API_SECRET='s')
        def falla(*a, **k): raise Exception('Invalid api_key 1')
        monkeypatch.setattr(cloudinary_svc, '_subir_cloudinary', falla)
        login(client, admin_user)
        r = client.post('/admin/configuracion/test-fotos').get_json()
        assert not r['ok'] and 'Cloudinary' in r['msg'] and 'API Secret' in r['msg']
        aviso = AvisoAdmin.query.order_by(AvisoAdmin.id.desc()).first()
        assert aviso and 'Fallo al guardar fotos en Cloudinary' in aviso.titulo and 'Invalid api_key' in aviso.detalle

    def test_fallo_al_publicar_no_deja_publicacion_huerfana(self, client, app, tmp_path, monkeypatch):
        app.config.update(CLOUDINARY_CLOUD_NAME='x', CLOUDINARY_API_KEY='1', CLOUDINARY_API_SECRET='s')
        def falla(*a, **k): raise Exception('Invalid Signature')
        monkeypatch.setattr(cloudinary_svc, '_subir_cloudinary', falla)
        _vendedor(client, app, tmp_path)
        r = _publicar(client)
        assert r.status_code == 400 and 'problema nuestro' in r.get_data(as_text=True)
        assert Publicacion.query.count() == 0


class TestCatalogoSinNmas1:

    def test_fotos_en_una_consulta(self, client, app, tmp_path, admin_user):
        v = _vendedor(client, app, tmp_path)
        for i in range(6):
            _publicar(client, titulo=f'Articulo numero {i}')
        for pub in Publicacion.query.all():
            _aprobar(client, admin_user, pub)
        client.get('/auth/logout')
        consultas = []
        def contar(conn, cursor, statement, *a):
            if 'publicacion_fotos' in statement:
                consultas.append(statement)
        event.listen(db.engine, 'before_cursor_execute', contar)
        try:
            client.get('/catalogo')
            client.get('/')
        finally:
            event.remove(db.engine, 'before_cursor_execute', contar)
        assert len(consultas) == 2                               # una por página, no una por artículo


class TestCobroSinAplicar:

    def test_aviso_urgente(self, app):
        from services import pagos as svc
        from models import Pago
        p = Pago(concepto='venta', metodo='azul', monto=Decimal('8250'), estado='cancelado')
        p.referencia = 'PG-2026-000099'
        svc.alertar_cobro_no_aplicado(p, 'El pago estaba cancelado', 'Azul')
        aviso = AvisoAdmin.query.order_by(AvisoAdmin.id.desc()).first()
        assert '🚨' == aviso.icono and 'PG-2026-000099' in aviso.titulo and 'RD$8,250.00' in aviso.detalle

    def test_aprobar_sigue_siendo_idempotente(self, client, app, tmp_path, admin_user):
        from tests.test_pagos import _venta
        from services import pagos as svc
        _, comprador, _, trans = _venta(client, app, tmp_path)
        pago = svc.crear_pago_venta(trans, comprador, 'transferencia')
        db.session.commit()
        assert svc.aprobar(pago) is True and svc.aprobar(pago) is False
