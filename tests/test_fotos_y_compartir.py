import io

from extensions import db
from models import Publicacion, Usuario
from services import archivos
from tests.conftest import login, crear_usuario
from tests.test_solicitudes import PNG_1PX
from tests.test_ventas import _datos, _vendedor, _aprobar

JPG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01' + b'\x00' * 50
AVIF = b'\x00\x00\x00\x1cftypavif' + b'\x00' * 50
HEIC = b'\x00\x00\x00\x18ftypheic' + b'\x00' * 50


def _publicar_con(client, contenido, nombre):
    return client.post('/vender/nueva', data={**_datos(), 'fotos': [(io.BytesIO(contenido), nombre)]},
                       content_type='multipart/form-data')


class TestTiposDeFoto:

    def test_jfif_y_sin_extension_se_guardan_como_jpg(self, client, app, tmp_path):
        _vendedor(client, app, tmp_path)
        for nombre in ('foto.jfif', 'IMG_2026'):
            assert _publicar_con(client, JPG, nombre).status_code == 302
        urls = [p.fotos[0].url for p in Publicacion.query.all()]
        assert len(urls) == 2 and all(u.endswith('.jpg') for u in urls)

    def test_avif(self, client, app, tmp_path):
        _vendedor(client, app, tmp_path)
        assert _publicar_con(client, AVIF, 'foto.avif').status_code == 302
        assert Publicacion.query.one().fotos[0].url.endswith('.avif')

    def test_heic_explica_que_hacer(self, client, app, tmp_path):
        _vendedor(client, app, tmp_path)
        r = _publicar_con(client, HEIC, 'IMG_0001.HEIC')
        assert r.status_code == 400 and 'HEIC' in r.get_data(as_text=True)
        assert Publicacion.query.count() == 0

    def test_texto_renombrado_sigue_rechazado(self, client, app, tmp_path):
        _vendedor(client, app, tmp_path)
        r = _publicar_con(client, b'no soy una imagen' * 5, 'virus.jpg')
        assert r.status_code == 400 and 'no es una imagen' in r.get_data(as_text=True)

    def test_vacio(self, client, app, tmp_path):
        _vendedor(client, app, tmp_path)
        r = _publicar_con(client, b'', 'vacia.jpg')
        assert r.status_code == 400

    def test_fallo_al_guardar_no_culpa_a_la_foto(self, client, app, tmp_path, monkeypatch):
        import blueprints.ventas as ventas
        def falla(*a, **k): raise OSError('disco lleno')
        monkeypatch.setattr(ventas, 'subir_imagen', falla)
        _vendedor(client, app, tmp_path)
        html = _publicar_con(client, PNG_1PX, 'bien.png').get_data(as_text=True)
        assert 'no se pudo guardar por un problema nuestro' in html and 'no es una imagen' not in html


class TestCompartir:

    def _publicada(self, client, app, tmp_path, admin_user):
        v = _vendedor(client, app, tmp_path)
        _publicar_con(client, PNG_1PX, 'f.png')
        pub = Publicacion.query.one()
        _aprobar(client, admin_user, pub)
        return v, pub

    def test_enlace_lleva_mi_codigo(self, client, app, tmp_path, admin_user):
        v, pub = self._publicada(client, app, tmp_path, admin_user)
        jose = crear_usuario('jose@test.com', nombre='Jose Patrocinador')
        login(client, jose)
        html = client.get('/catalogo').get_data(as_text=True)
        jose = db.session.get(Usuario, jose.id)
        assert jose.codigo_referido
        assert f'/catalogo/{pub.id}?ref={jose.codigo_referido}' in html
        assert 'data-compartir-texto="Mira esto en' in html and 'Pedro' not in html.split('data-compartir-texto')[1][:200]
        det = client.get(f'/catalogo/{pub.id}').get_data(as_text=True)
        assert det.count('data-compartir-url') == 2
        assert 'og:description" content="Nevera en buen estado' in det

    def test_visitante_y_admin_sin_codigo(self, client, app, tmp_path, admin_user):
        _, pub = self._publicada(client, app, tmp_path, admin_user)
        login(client, admin_user)
        assert '?ref=' not in client.get('/catalogo').get_data(as_text=True)
        client.get('/auth/logout')
        html = client.get('/catalogo').get_data(as_text=True)
        assert f'/catalogo/{pub.id}"' in html and '?ref=' not in html

    def test_quien_entra_por_el_enlace_queda_en_la_red(self, client, app, tmp_path, admin_user):
        _, pub = self._publicada(client, app, tmp_path, admin_user)
        jose = crear_usuario('jose@test.com', nombre='Jose Patrocinador')
        login(client, jose)
        client.get('/catalogo')
        codigo = db.session.get(Usuario, jose.id).codigo_referido
        client.get('/auth/logout')
        client.get(f'/catalogo/{pub.id}?ref={codigo}')
        client.post('/auth/registro', data={'nombre': 'Nueva Compradora', 'email': 'nueva@test.com',
                                            'telefono': '809-555-1111', 'password': 'Clave12345',
                                            'password2': 'Clave12345', 'rol': 'cliente'})
        assert Usuario.query.filter_by(email='nueva@test.com').one().patrocinador_id == jose.id

    def test_mis_publicaciones_tiene_compartir(self, client, app, tmp_path, admin_user):
        v, pub = self._publicada(client, app, tmp_path, admin_user)
        login(client, v)
        assert 'fa-share-alt' in client.get('/vender/mis-publicaciones').get_data(as_text=True)
