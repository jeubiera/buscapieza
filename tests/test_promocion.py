"""Comisión por promoción (afiliado), patrocinio por el primer enlace y cobro duplicado."""
import time
from decimal import Decimal

from extensions import db
from models import Usuario, Publicacion, Interes, Envio, ComisionReferido, AvisoAdmin, ahora_utc
from services import referidos as svc, negociacion, envios
from tests.conftest import crear_usuario, login, PASSWORD
from tests.test_referidos import _activar
from tests.test_ventas import _vendedor, _publicar


def _articulo(client, app, tmp_path):
    """Publicación aprobada: el vendedor recibe 20 000, se vende a 23 000 -> BuscatodoRD gana 3 000."""
    v = _vendedor(client, app, tmp_path)
    _publicar(client)
    pub = Publicacion.query.one()
    negociacion.publicar(pub, Decimal('20000'), Decimal('15'), True)
    db.session.commit()
    return v, pub


def _codigo(u):
    c = svc.asegurar_codigo(u)
    db.session.commit()
    return c


def _me_interesa(client, comprador, pub, ref=None):
    login(client, comprador)
    client.get(f'/catalogo/{pub.id}' + (f'?ref={ref}' if ref else ''))
    client.post(f'/catalogo/{pub.id}/interes', data={'mensaje': 'Lo quiero'})
    return Interes.query.filter_by(publicacion_id=pub.id, comprador_id=comprador.id).one()


def _vender_y_entregar(pub, interes):
    trans = negociacion.registrar_venta(pub, interes, Decimal('23000'), Decimal('20000'))
    env = Envio(transaccion=trans, metodo='retiro', nombre_opcion='Retiro', costo=Decimal('0'),
                destinatario='X', telefono='8090000000', estado='por_despachar')
    db.session.add(env)
    trans.estado_pago, trans.fecha_pago = 'pagado', ahora_utc()
    assert svc.generar_comisiones(trans) == []           # pagada sin entregar: nada todavía
    envios.despachar(env, True)
    envios.confirmar_recepcion(env, 'comprador')
    db.session.commit()
    return trans


def _comisiones(trans):
    return {c.beneficiario_id: c for c in ComisionReferido.query.filter_by(transaccion_id=trans.id)}


class TestPatrocinioPrimerEnlace:

    def test_gana_el_primero(self, client):
        ana, beto = crear_usuario('ana@test.com'), crear_usuario('beto@test.com')
        ca, cb = _codigo(ana), _codigo(beto)
        client.get(f'/?ref={ca}')
        client.get(f'/catalogo?ref={cb}')
        client.post('/auth/registro', data={'nombre': 'Nuevo Usuario', 'email': 'nuevo@test.com',
                                            'telefono': '809-555-0000', 'password': 'Clave12345',
                                            'password2': 'Clave12345', 'rol': 'cliente'})
        assert Usuario.query.filter_by(email='nuevo@test.com').one().patrocinador_id == ana.id


class TestPromocion:

    def test_comprador_con_cuenta_genera_comision_al_promotor(self, client, app, tmp_path):
        _activar(app)
        v, pub = _articulo(client, app, tmp_path)
        jose = crear_usuario('jose@test.com', nombre='Jose Promotor')
        pedro = crear_usuario('pedro@test.com', nombre='Pedro Comprador')
        it = _me_interesa(client, pedro, pub, ref=_codigo(jose))
        assert it.promotor_id == jose.id
        trans = _vender_y_entregar(pub, it)
        c = _comisiones(trans)[jose.id]
        assert c.nivel == 0 and c.porcentaje == Decimal('10') and c.monto == Decimal('300.00')

    def test_gana_el_primer_enlace_del_articulo(self, client, app, tmp_path):
        _activar(app)
        _, pub = _articulo(client, app, tmp_path)
        jose, ana = crear_usuario('jose@test.com'), crear_usuario('ana@test.com')
        pedro = crear_usuario('pedro@test.com')
        cj, ca = _codigo(jose), _codigo(ana)
        login(client, pedro)
        client.get(f'/catalogo/{pub.id}?ref={cj}')
        client.get(f'/catalogo/{pub.id}?ref={ca}')
        client.post(f'/catalogo/{pub.id}/interes', data={})
        assert Interes.query.one().promotor_id == jose.id

    def test_visitante_que_inicia_sesion_despues(self, client, app, tmp_path):
        _activar(app)
        _, pub = _articulo(client, app, tmp_path)
        jose = crear_usuario('jose@test.com')
        crear_usuario('pedro@test.com')
        codigo = _codigo(jose)
        client.get('/auth/logout')
        client.get(f'/catalogo/{pub.id}?ref={codigo}')
        client.post('/auth/login', data={'email': 'pedro@test.com', 'password': PASSWORD})
        client.post(f'/catalogo/{pub.id}/interes', data={})
        assert Interes.query.one().promotor_id == jose.id

    def test_sin_trampas(self, client, app, tmp_path):
        _activar(app)
        v, pub = _articulo(client, app, tmp_path)
        pedro = crear_usuario('pedro@test.com')
        assert _me_interesa(client, pedro, pub, ref=_codigo(pedro)).promotor_id is None   # su propio enlace
        Interes.query.delete()
        db.session.commit()
        client.get('/auth/logout')
        assert _me_interesa(client, pedro, pub, ref=_codigo(v)).promotor_id is None       # el del vendedor

    def test_enlace_vencido(self, client, app, tmp_path):
        _activar(app)
        _, pub = _articulo(client, app, tmp_path)
        jose, pedro = crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        codigo = _codigo(jose)
        login(client, pedro)
        with client.session_transaction() as s:
            s['promo'] = {str(pub.id): [codigo, int(time.time()) - 31 * 86400]}
        client.post(f'/catalogo/{pub.id}/interes', data={})
        assert Interes.query.one().promotor_id is None

    def test_promotor_que_ademas_es_de_la_red_cobra_una_sola_la_mayor(self, client, app, tmp_path):
        svc.guardar_config({'activo': '1', 'niveles': '10,5,3', 'base': 'comision', 'meta': '0',
                            'meses_arrastre': '2', 'minimo_pago': '500', 'promocion': '20'})
        _, pub = _articulo(client, app, tmp_path)
        jose, pedro = crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        assert svc.asignar_patrocinador(pedro, _codigo(jose))
        db.session.commit()
        trans = _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        de_jose = ComisionReferido.query.filter_by(transaccion_id=trans.id, beneficiario_id=jose.id).all()
        assert len(de_jose) == 1 and de_jose[0].nivel == 0 and de_jose[0].monto == Decimal('600.00')

    def test_red_gana_si_es_mayor(self, client, app, tmp_path):
        _activar(app, niveles='30,5')
        _, pub = _articulo(client, app, tmp_path)
        jose, pedro = crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        svc.asignar_patrocinador(pedro, _codigo(jose))
        db.session.commit()
        trans = _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        c = _comisiones(trans)[jose.id]
        assert c.nivel == 1 and c.monto == Decimal('900.00')

    def test_red_del_comprador_y_promotor_cobran_ambos(self, client, app, tmp_path):
        _activar(app)
        _, pub = _articulo(client, app, tmp_path)
        ana, jose, pedro = crear_usuario('ana@test.com'), crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        svc.asignar_patrocinador(pedro, _codigo(ana))
        db.session.commit()
        trans = _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        cs = _comisiones(trans)
        assert cs[ana.id].nivel == 1 and cs[jose.id].nivel == 0

    def test_promocion_no_necesita_meta(self, client, app, tmp_path):
        _activar(app, meta='5000')
        _, pub = _articulo(client, app, tmp_path)
        jose, pedro = crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        trans = _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        c = _comisiones(trans)[jose.id]
        c.periodo = '2026-01'                       # un mes ya terminado
        db.session.commit()
        svc.cerrar_periodo('2026-01')
        assert c.estado == 'disponible'

    def test_cero_desactiva(self, client, app, tmp_path):
        _activar(app)
        assert svc.guardar_config({'activo': '1', 'niveles': '10', 'promocion': '0'}) is None
        _, pub = _articulo(client, app, tmp_path)
        jose, pedro = crear_usuario('jose@test.com'), crear_usuario('pedro@test.com')
        trans = _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        assert jose.id not in _comisiones(trans)

    def test_tope_de_la_configuracion(self, app):
        assert svc.guardar_config({'niveles': '60,30', 'base': 'comision', 'promocion': '20'})
        assert svc.guardar_config({'niveles': '10,5', 'base': 'precio', 'promocion': '20'})
        assert svc.guardar_config({'niveles': '60,30', 'base': 'comision', 'promocion': '10'}) is None
        assert svc.config()['promocion'] == Decimal('10')

    def test_pantallas(self, client, app, tmp_path, admin_user):
        _activar(app)
        _, pub = _articulo(client, app, tmp_path)
        jose = crear_usuario('jose@test.com', nombre='Jose Promotor')
        pedro = crear_usuario('pedro@test.com')
        _vender_y_entregar(pub, _me_interesa(client, pedro, pub, ref=_codigo(jose)))
        login(client, jose)
        html = client.get('/referidos').get_data(as_text=True)
        assert 'Promoción' in html and 'compras por tu enlace' in html
        login(client, admin_user)
        assert 'Llegó por el enlace de <strong>Jose Promotor' in \
            client.get(f'/admin/publicacion/{pub.id}').get_data(as_text=True)
        assert 'Promoción' in client.get('/admin/referidos').get_data(as_text=True)


class TestCobroDuplicado:

    def test_segundo_pago_de_la_misma_venta_avisa(self, client, app, tmp_path, admin_user):
        from models import Pago
        from services import pagos
        from tests.test_pagos import _venta
        _, comprador, _, trans = _venta(client, app, tmp_path)
        p1 = pagos.crear_pago_venta(trans, comprador, 'transferencia')
        db.session.commit()
        p2 = Pago(concepto='venta', transaccion_id=trans.id, usuario_id=comprador.id, metodo='transferencia',
                  subtotal=p1.subtotal, itbis=p1.itbis, monto=p1.monto, estado='en_revision')
        db.session.add(p2)
        db.session.flush()
        p2.generar_referencia()
        db.session.commit()
        assert pagos.aprobar(p1) is True
        db.session.commit()
        login(client, admin_user)
        client.post(f'/admin/pago/{p2.id}/aprobar')                  # por la ruta real del admin
        assert db.session.get(Pago, p2.id).estado == 'aprobado'       # el dinero entró: queda registrado...
        aviso = AvisoAdmin.query.filter(AvisoAdmin.titulo.like('Cobro duplicado%')).one()
        assert p2.referencia in aviso.titulo and 'Devuelve' in aviso.detalle   # ...y se avisa para devolverlo
