"""Un proveedor también puede publicar una búsqueda (una pieza que no tiene); no puede ofertar en la suya
ni recibe el aviso de su propia búsqueda."""
from models import Solicitud, Oferta
from services import notificaciones, whatsapp_svc
from tests.conftest import crear_usuario, login
from tests.test_solicitudes import _datos


class TestProveedorBusca:

    def _publicar(self, client, prov):
        login(client, prov)
        r = client.post('/solicitudes/nueva', data=_datos(titulo='Busco bomba de agua Hilux'))
        assert r.status_code == 302
        return Solicitud.query.filter_by(cliente_id=prov.id).one()

    def test_proveedor_puede_publicar(self, client):
        prov = crear_usuario('prov@test.com', rol='proveedor')
        assert self._publicar(client, prov).titulo == 'Busco bomba de agua Hilux'
        assert 'Busco bomba de agua Hilux' in client.get('/solicitudes/mis-solicitudes').get_data(as_text=True)

    def test_no_ve_ni_oferta_en_su_busqueda(self, client):
        prov = crear_usuario('prov@test.com', rol='proveedor')
        sol = self._publicar(client, prov)
        assert 'Busco bomba de agua Hilux' not in client.get('/ofertas/mis-ofertas').get_data(as_text=True)
        r = client.post(f'/ofertas/hacer/{sol.id}', data={'precio': '1000', 'tiempo_entrega': 'inmediato'})
        assert r.status_code == 302 and Oferta.query.count() == 0

    def test_otro_proveedor_si_la_ve(self, client):
        prov = crear_usuario('prov@test.com', rol='proveedor')
        self._publicar(client, prov)
        client.get('/auth/logout')
        login(client, crear_usuario('otro@test.com', rol='proveedor'))
        assert 'Busco bomba de agua Hilux' in client.get('/ofertas/mis-ofertas').get_data(as_text=True)

    def test_no_se_avisa_a_si_mismo(self, client, monkeypatch):
        avisados = []
        monkeypatch.setattr(whatsapp_svc, 'notificar_proveedor_solicitud', lambda p, s: avisados.append(p.id) or True)
        prov = crear_usuario('prov@test.com', rol='proveedor')
        otro = crear_usuario('otro@test.com', rol='proveedor')
        sol = self._publicar(client, prov)
        avisados.clear()
        notificaciones.tarea_notificar_proveedores(sol.id)
        assert otro.id in avisados and prov.id not in avisados

    def test_panel_tiene_el_boton(self, client):
        login(client, crear_usuario('prov@test.com', rol='proveedor'))
        html = client.get('/ofertas/mis-ofertas').get_data(as_text=True)
        assert 'Te falta una pieza' in html and 'Mis Búsquedas' in html
