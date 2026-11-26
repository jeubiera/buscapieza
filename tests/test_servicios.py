"""Área de Servicios: registro y verificación de profesionales, solicitud, cotización con materiales
opcionales, pago, trabajo, confirmación/reclamo, pago al profesional y referidos."""
import io
from datetime import timedelta
from decimal import Decimal

import pytest

from extensions import db
from models import (Especialidad, Profesional, DocumentoProfesional, SolicitudServicio, CotizacionServicio,
                    Transaccion, Pago, ComisionReferido, AvisoAdmin, Rating, Provincia, ahora_utc)
from services import servicios as svc, referidos, cloudinary_svc
from tests.conftest import crear_usuario, login
from tests.test_solicitudes import PNG_1PX

PDF = b'%PDF-1.4\n%prueba\n'


@pytest.fixture(autouse=True)
def _carpetas(app, tmp_path, monkeypatch):
    app.config['UPLOAD_FOLDER'] = str(tmp_path / 'uploads')
    monkeypatch.setattr(cloudinary_svc, 'carpeta_privada', lambda: str(tmp_path / 'privado'))


def _esp(nombre='Electricista'):
    return Especialidad.query.filter_by(nombre=nombre).one()


def _prov():
    return Provincia.query.order_by(Provincia.id).first()


def _registrar(client, usuario, especialidad='Electricista', **extra):
    login(client, usuario)
    data = {'especialidades': str(_esp(especialidad).id), 'provincias': str(_prov().id), 'experiencia': '8',
            'ciudad': 'Santiago',
            'descripcion': 'Electricista residencial y comercial con 8 años de experiencia.',
            'cedula': (io.BytesIO(PNG_1PX), 'cedula.png'), 'antecedentes': (io.BytesIO(PDF), 'buena_conducta.pdf'),
            'trabajo': (io.BytesIO(PNG_1PX), 'panel.png')}
    data.update(extra)
    return client.post('/servicios/profesional/registro', data=data, content_type='multipart/form-data')


def _profesional_verificado(client, admin_user, email='pro@test.com'):
    u = crear_usuario(email, nombre='Juan Electricista', telefono='8095551111')
    assert _registrar(client, u).status_code == 302
    prof = u.perfil_profesional
    login(client, admin_user)
    client.post(f'/admin/servicios/profesionales/{prof.id}/estado', data={'accion': 'verificar'})
    assert prof.estado == 'verificado'
    return u, prof


def _solicitar(client, cliente):
    login(client, cliente)
    r = client.post('/servicios/solicitar', data={
        'especialidad_id': str(_esp().id), 'provincia_id': str(_prov().id), 'sector': 'Los Prados',
        'direccion': 'Calle Secreta #12', 'titulo': 'Instalar 3 abanicos de techo',
        'descripcion': 'Tres abanicos en las habitaciones, ya tengo los abanicos.',
        'fotos': (io.BytesIO(PNG_1PX), 'techo.png')}, content_type='multipart/form-data')
    assert r.status_code == 302
    return SolicitudServicio.query.order_by(SolicitudServicio.id.desc()).first()


def _hasta_cotizada(client, admin_user, con_materiales_ofrecidos=True):
    pro_u, prof = _profesional_verificado(client, admin_user)
    cliente = crear_usuario('cliente@test.com', nombre='Ana Cliente', telefono='8095552222')
    sol = _solicitar(client, cliente)
    login(client, admin_user)
    assert any(f['profesional'].id == prof.id for f in svc.sugerir_profesionales(sol))
    client.post(f'/admin/servicios/{sol.id}/asignar', data={'profesional_id': str(prof.id)})
    assert sol.estado == 'asignada'
    login(client, pro_u)
    html = client.get(f'/servicios/trabajo/{sol.id}').get_data(as_text=True)
    assert 'Calle Secreta' not in html and '8095552222' not in html       # privacidad antes del pago
    client.post(f'/servicios/trabajo/{sol.id}/cotizar', data={
        'mano_obra': '5000', 'alcance': 'Instalación de 3 abanicos con su cableado', 'duracion': '1 día',
        'materiales': '30 pies de cable #12, 3 cajas'})
    cot = sol.cotizaciones.filter_by(estado='nueva').one()
    login(client, admin_user)
    data = {'porcentaje': '15', 'nota': 'Incluye garantía de BuscatodoRD'}
    if con_materiales_ofrecidos:
        data.update(ofrece_materiales='1', costo_materiales='1000', precio_materiales='1300')
    client.post(f'/admin/servicios/cotizacion/{cot.id}/enviar', data=data)
    assert sol.estado == 'cotizada' and cot.precio_mano_obra == Decimal('5750.00')
    return pro_u, prof, cliente, sol, cot


def _pagar(client, admin_user, cliente, trans):
    from services import pagos
    pago = pagos.crear_pago_venta(trans, cliente, 'transferencia')
    db.session.commit()
    login(client, admin_user)
    client.post(f'/admin/pago/{pago.id}/aprobar')
    assert trans.estado_pago == 'pagado'


class TestProfesionales:

    def test_registro_y_verificacion(self, client, admin_user):
        u = crear_usuario('pro@test.com', nombre='Juan Electricista')
        assert _registrar(client, u).status_code == 302
        prof = u.perfil_profesional
        assert prof.estado == 'pendiente' and prof.experiencia == 8
        tipos = {d.tipo: d for d in prof.documentos}
        assert tipos['cedula'].referencia.startswith('local:') and tipos['cedula'].url is None   # privado
        assert tipos['trabajo'].url                                                              # pública
        assert AvisoAdmin.query.filter(AvisoAdmin.titulo.like('Profesional por verificar%')).count() == 1
        login(client, admin_user)
        assert client.get(f'/admin/servicios/documento/{tipos["cedula"].id}').status_code == 404  # ruta errónea
        assert client.get(f'/admin/servicios/profesionales/documento/{tipos["cedula"].id}').status_code == 200
        client.post(f'/admin/servicios/profesionales/{prof.id}/estado', data={'accion': 'verificar'})
        assert prof.estado == 'verificado'

    def test_documento_privado_solo_admin(self, client, admin_user):
        u = crear_usuario('pro@test.com')
        _registrar(client, u)
        doc = next(d for d in u.perfil_profesional.documentos if d.tipo == 'cedula')
        r = client.get(f'/admin/servicios/profesionales/documento/{doc.id}')
        assert r.status_code == 302 and '/admin' not in r.headers['Location']           # el propio profesional no

    def test_faltan_documentos_y_codia(self, client):
        u = crear_usuario('pro@test.com')
        login(client, u)
        r = client.post('/servicios/profesional/registro', data={
            'especialidades': str(_esp('Ingeniero civil').id), 'provincias': str(_prov().id), 'experiencia': '5',
            'descripcion': 'Ingeniero civil con experiencia en obras.'}, content_type='multipart/form-data')
        html = r.get_data(as_text=True)
        assert r.status_code == 400 and 'cédula' in html and 'antecedentes' in html and 'CODIA' in html
        assert Profesional.query.count() == 0

    def test_rechazo_y_reenvio(self, client, admin_user):
        u = crear_usuario('pro@test.com')
        _registrar(client, u)
        prof = u.perfil_profesional
        login(client, admin_user)
        client.post(f'/admin/servicios/profesionales/{prof.id}/estado', data={'accion': 'rechazar', 'motivo': ''})
        assert prof.estado == 'pendiente'                                     # sin motivo no se rechaza
        client.post(f'/admin/servicios/profesionales/{prof.id}/estado',
                    data={'accion': 'rechazar', 'motivo': 'La cédula no se lee'})
        assert prof.estado == 'rechazado'
        # reenvía sin volver a subir los documentos que ya tenía
        login(client, u)
        r = client.post('/servicios/profesional/registro', data={
            'especialidades': str(_esp().id), 'provincias': str(_prov().id), 'experiencia': '9', 'ciudad': 'Santiago',
            'descripcion': 'Electricista residencial con 9 años de experiencia.',
            'cedula': (io.BytesIO(PNG_1PX), 'cedula_nueva.png')}, content_type='multipart/form-data')
        assert r.status_code == 302 and prof.estado == 'pendiente' and prof.experiencia == 9


class TestFlujoCompleto:

    def test_con_materiales_de_buscatodo(self, client, admin_user):
        referidos.guardar_config({'activo': '1', 'niveles': '10', 'base': 'comision', 'promocion': '10'})
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        jose = crear_usuario('jose@test.com')
        referidos.asignar_patrocinador(cliente, referidos.asegurar_codigo(jose))
        db.session.commit()

        login(client, cliente)
        html = client.get(f'/servicios/{sol.id}').get_data(as_text=True)
        assert 'RD$5,750.00' in html and 'RD$1,300.00' in html and 'RD$7,050.00' in html
        r = client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar', 'con_materiales': '1'})
        trans = sol.transaccion_activa()
        assert r.headers['Location'].endswith(f'/pagos/venta/{trans.id}')       # directo a pagar, sin envío
        assert (trans.precio_cliente, trans.precio_proveedor, trans.costo_materiales, trans.comision_broker) == \
            (Decimal('7050.00'), Decimal('5000.00'), Decimal('1000.00'), Decimal('1050.00'))
        assert client.get(f'/pagos/venta/{trans.id}').status_code == 200

        _pagar(client, admin_user, cliente, trans)
        assert sol.estado == 'en_curso'
        assert AvisoAdmin.query.filter(AvisoAdmin.titulo.like('Comprar materiales%')).count() == 1
        login(client, pro_u)
        html = client.get(f'/servicios/trabajo/{sol.id}').get_data(as_text=True)
        assert 'Calle Secreta' in html and '8095552222' in html                # ya pagó: ve los datos
        assert ComisionReferido.query.count() == 0                              # aún no: falta confirmar

        client.post(f'/servicios/trabajo/{sol.id}/terminado', data={'nota': 'Listo, probado'})
        assert sol.estado == 'terminada'
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/confirmar')
        assert sol.estado == 'completada' and sol.confirmado_por == 'cliente'
        c = ComisionReferido.query.one()
        assert c.beneficiario_id == jose.id and c.monto == Decimal('105.00')     # 10 % de lo que ganó BuscatodoRD

        client.post(f'/servicios/{sol.id}/calificar', data={'estrellas': '5', 'comentario': 'Excelente'})
        assert Rating.query.one().calificacion_general == 5
        assert svc.estadisticas(prof) == {'rating': 5.0, 'opiniones': 1, 'completados': 1}

        login(client, admin_user)
        assert svc.por_pagar_a_profesionales() == [trans]
        client.post(f'/admin/servicios/{sol.id}/pagar-profesional', data={'metodo': 'transferencia', 'referencia': 'TR-1'})
        assert trans.vendedor_pagado_en and svc.por_pagar_a_profesionales() == []

    def test_sin_materiales(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar'})     # desmarcó materiales
        trans = sol.transaccion_activa()
        assert (trans.precio_cliente, trans.costo_materiales, trans.comision_broker) == \
            (Decimal('5750.00'), Decimal('0.00'), Decimal('750.00'))
        assert cot.con_materiales is False

    def test_rechazo_y_reasignacion(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user, con_materiales_ofrecidos=False)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'rechazar', 'motivo': 'Muy caro'})
        assert sol.estado == 'asignada' and cot.estado == 'rechazada' and cot.motivo_rechazo == 'Muy caro'
        assert sol.transaccion_activa() is None
        login(client, admin_user)
        client.post(f'/admin/servicios/{sol.id}/cotizar', data={'mano_obra': '4000', 'alcance': 'Rebajó el precio'})
        assert sol.cotizaciones.filter_by(estado='nueva').one().mano_obra == Decimal('4000')

    def test_reclamo_cancelado(self, client, admin_user):
        referidos.guardar_config({'activo': '1', 'niveles': '10'})
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar'})
        trans = sol.transaccion_activa()
        _pagar(client, admin_user, cliente, trans)
        login(client, pro_u)
        client.post(f'/servicios/trabajo/{sol.id}/terminado')
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/reclamar', data={'texto': 'Un abanico hace ruido y tambalea'})
        assert sol.estado == 'reclamada'
        login(client, admin_user)
        client.post(f'/admin/servicios/{sol.id}/pagar-profesional', data={'metodo': 'transferencia'})
        assert trans.vendedor_pagado_en is None                                    # retenido por el reclamo
        client.post(f'/admin/servicios/{sol.id}/resolver', data={'accion': 'cancelar', 'resolucion': 'Se devuelve el dinero'})
        assert sol.estado == 'cancelada' and ComisionReferido.query.count() == 0

    def test_reclamo_resuelto_paga(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar'})
        _pagar(client, admin_user, cliente, sol.transaccion_activa())
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/reclamar', data={'texto': 'No ha venido el profesional'})
        login(client, admin_user)
        client.post(f'/admin/servicios/{sol.id}/resolver', data={'accion': 'completar', 'resolucion': 'Vino y terminó'})
        assert sol.estado == 'completada' and sol.confirmado_por == 'admin'

    def test_confirmacion_automatica(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar'})
        _pagar(client, admin_user, cliente, sol.transaccion_activa())
        login(client, pro_u)
        client.post(f'/servicios/trabajo/{sol.id}/terminado')
        sol.terminado_en = ahora_utc() - timedelta(days=10)
        db.session.commit()
        assert svc.confirmar_vencidos() == [sol]
        assert sol.estado == 'completada' and sol.confirmado_por == 'automatico'

    def test_cancelar_antes_de_pagar(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        login(client, cliente)
        client.post(f'/servicios/{sol.id}/responder', data={'accion': 'aceptar'})
        trans = sol.transaccion_activa()
        client.post(f'/servicios/{sol.id}/cancelar')
        assert sol.estado == 'cancelada' and trans.estado_pago == 'cancelado'


class TestPermisosYPantallas:

    def test_ajenos_no_ven(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        otro = crear_usuario('otro@test.com')
        login(client, otro)
        assert client.get(f'/servicios/{sol.id}').status_code == 404
        assert client.get(f'/servicios/trabajo/{sol.id}').status_code == 302          # no es profesional
        otro_pro, _ = _profesional_verificado(client, admin_user, email='otro.pro@test.com')
        login(client, otro_pro)
        assert client.get(f'/servicios/trabajo/{sol.id}').status_code == 404
        login(client, cliente)
        assert client.get('/admin/servicios/').status_code == 302

    def test_pantallas(self, client, admin_user):
        pro_u, prof, cliente, sol, cot = _hasta_cotizada(client, admin_user)
        assert b'Electricista' in client.get('/servicios/').data
        login(client, admin_user)
        for url in ('/admin/servicios/', f'/admin/servicios/{sol.id}', '/admin/servicios/profesionales',
                    f'/admin/servicios/profesionales/{prof.id}', '/admin/servicios/?estado=cotizada'):
            assert client.get(url).status_code == 200, url
        login(client, pro_u)
        assert client.get('/servicios/profesional').status_code == 200
        login(client, cliente)
        assert client.get('/servicios/mis-solicitudes').status_code == 200
        assert client.get('/servicios/solicitar').status_code == 200

    def test_campanita(self, client, admin_user):
        from services import avisos
        crear_usuario('pro@test.com')
        u = crear_usuario('pro2@test.com')
        _registrar(client, u)
        textos = {t for _, t, n, _ in avisos.pendientes(confirmar=False)}
        assert 'profesional(es) por verificar' in textos
