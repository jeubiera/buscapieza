"""Comisiones de referidos: nacen al entregar y se anulan con la devolución."""
from datetime import datetime
from decimal import Decimal

from extensions import db
from models import ComisionReferido, Envio, AvisoAdmin, ahora_utc
from services import referidos as svc, envios
from tests.test_referidos import _activar, _cadena, _compra


def _con_envio(t, estado='por_despachar'):
    env = Envio(transaccion=t, metodo='retiro', nombre_opcion='Retiro', costo=Decimal('0'),
                destinatario='Dani', telefono='8090000004', estado=estado)
    db.session.add(env)
    db.session.flush()
    return env


def _comisiones(t):
    return ComisionReferido.query.filter_by(transaccion_id=t.id).all()


class TestComisionAlEntregar:

    def test_pagada_sin_entregar_no_genera(self, app):
        _activar(app)
        *_, d = _cadena()
        t = _compra(d)
        _con_envio(t)
        assert svc.generar_comisiones(t) == [] and _comisiones(t) == []

    def test_entrega_genera_con_periodo_de_entrega(self, app):
        _activar(app)
        a, b, c, d = _cadena()
        t = _compra(d, fecha=datetime(2026, 9, 28))
        env = _con_envio(t)
        envios.despachar(env, True)
        envios.confirmar_recepcion(env, 'comprador')
        db.session.commit()
        cs = sorted(_comisiones(t), key=lambda c: c.nivel)
        assert [x.beneficiario_id for x in cs] == [c.id, b.id, a.id]
        assert cs[0].monto == Decimal('300.00')                       # 10 % de 3,000
        assert cs[0].periodo == ahora_utc().strftime('%Y-%m')          # mes de la entrega, no del pago
        envios.confirmar_recepcion(env, 'comprador')                   # idempotente
        assert len(_comisiones(t)) == 3

    def test_sin_envio_genera_al_pagar(self, app):
        _activar(app)
        *_, d = _cadena()
        t = _compra(d)
        assert len(svc.generar_comisiones(t)) == 3

    def test_devolucion_no_genera_y_reversa_las_viejas(self, app):
        _activar(app)
        *_, d = _cadena()
        t = _compra(d)
        svc.generar_comisiones(t)                                      # venta vieja: comisión creada al pagar
        env = _con_envio(t, estado='reclamado')
        envios.resolver_reclamo(env, 'Llegó roto, se devuelve', entregar=False)
        db.session.commit()
        assert env.estado == 'cancelado'
        assert {c.estado for c in _comisiones(t)} == {'reversada'}

    def test_devolucion_con_comision_pagada_avisa(self, app):
        _activar(app)
        *_, d = _cadena()
        t = _compra(d)
        cs = svc.generar_comisiones(t)
        cs[0].estado = 'pagada'
        env = _con_envio(t, estado='reclamado')
        envios.resolver_reclamo(env, 'Devolución', entregar=False)
        db.session.commit()
        assert cs[0].estado == 'pagada' and cs[1].estado == 'reversada'
        aviso = AvisoAdmin.query.order_by(AvisoAdmin.id.desc()).first()
        assert 'ya pagadas' in aviso.titulo and 'RD$300.00' in aviso.detalle

    def test_compra_devuelta_no_cuenta_para_la_meta(self, app):
        _activar(app)
        *_, d = _cadena()
        t1 = _compra(d, precio='23000')
        t2 = _compra(d, precio='5000', costo='4000')
        _con_envio(t2, estado='cancelado')
        assert svc.compras_personales(d.id, '2026-09') == Decimal('23000')
