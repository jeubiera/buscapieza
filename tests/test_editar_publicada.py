import io
from decimal import Decimal

from models import Publicacion, PublicacionFoto, AvisoAdmin
from tests.conftest import login
from tests.test_solicitudes import PNG_1PX
from tests.test_ventas import _datos, _publicar, _vendedor, _aprobar


def _publicada(client, app, tmp_path, admin_user):
    v = _vendedor(client, app, tmp_path)
    _publicar(client)
    pub = Publicacion.query.one()
    _aprobar(client, admin_user, pub)
    assert pub.estado == 'publicada'
    login(client, v)
    return v, pub


class TestEditarPublicada:

    def test_boton_y_formulario(self, client, app, tmp_path, admin_user):
        _, pub = _publicada(client, app, tmp_path, admin_user)
        assert f'/vender/{pub.id}/editar'.encode() in client.get('/vender/mis-publicaciones').data
        html = client.get(f'/vender/{pub.id}/editar').get_data(as_text=True)
        assert 'El precio ya se acordó' in html and 'name="precio_pedido"' not in html

    def test_cambios_en_vivo_con_aviso(self, client, app, tmp_path, admin_user):
        _, pub = _publicada(client, app, tmp_path, admin_user)
        avisos_antes = AvisoAdmin.query.count()
        foto_vieja, pid_viejo = pub.fotos[0].id, pub.fotos[0].public_id
        r = client.post(f'/vender/{pub.id}/editar', content_type='multipart/form-data', data={
            **_datos(titulo='Nevera Samsung 18 pies como nueva', precio_pedido='99999'),
            'borrar_foto': str(foto_vieja), 'fotos': [(io.BytesIO(PNG_1PX), 'nueva.png')]})
        assert r.status_code == 302
        assert pub.estado == 'publicada'                       # sigue en el catálogo
        assert pub.titulo.endswith('como nueva')
        assert pub.precio_pedido == Decimal('25000.00')         # el precio no cambia aunque lo manden
        assert pub.fotos[0].public_id != pid_viejo and len(pub.fotos) == 1 and pub.fotos[0].es_principal
        aviso = AvisoAdmin.query.order_by(AvisoAdmin.id.desc()).first()
        assert AvisoAdmin.query.count() == avisos_antes + 1
        assert pub.codigo in aviso.titulo and 'título' in aviso.detalle and 'fotos' in aviso.detalle
        assert 'precio' not in aviso.detalle
        assert b'como nueva' in client.get('/catalogo').data

    def test_sin_cambios_no_avisa(self, client, app, tmp_path, admin_user):
        _, pub = _publicada(client, app, tmp_path, admin_user)
        antes = AvisoAdmin.query.count()
        client.post(f'/vender/{pub.id}/editar', data=_datos(), content_type='multipart/form-data')
        assert AvisoAdmin.query.count() == antes and pub.estado == 'publicada'

    def test_no_editable_si_vendida_o_reservada(self, client, app, tmp_path, admin_user):
        _, pub = _publicada(client, app, tmp_path, admin_user)
        for estado in ('reservada', 'vendida', 'retirada'):
            pub.estado = estado
            from extensions import db; db.session.commit()
            r = client.post(f'/vender/{pub.id}/editar', data=_datos(titulo='Cambio'), content_type='multipart/form-data')
            assert r.status_code == 302 and pub.titulo != 'Cambio'
