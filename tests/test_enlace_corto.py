"""Enlace corto de invitación /r/CODIGO (impreso en las imágenes del kit)."""
from models import Usuario
from services import referidos as svc, promo
from extensions import db
from tests.conftest import crear_usuario, login


class TestEnlaceCorto:

    def _ana(self):
        ana = crear_usuario('ana@test.com', nombre='Ana Alfa')
        codigo = svc.asegurar_codigo(ana)
        db.session.commit()
        return ana, codigo

    def test_redirige_al_registro_con_ref_y_material(self, client):
        _, codigo = self._ana()
        r = client.get(f'/r/{codigo.lower()}/i3')
        assert r.status_code == 302 and r.headers['Location'].endswith(f'/auth/registro?ref={codigo}&p=i3')
        assert client.get(f'/r/{codigo}').headers['Location'].endswith(f'/auth/registro?ref={codigo}')

    def test_quien_entra_por_el_corto_queda_en_la_red(self, client):
        ana, codigo = self._ana()
        client.get(f'/r/{codigo}/i3', follow_redirects=True)
        client.post('/auth/registro', data={'nombre': 'Nuevo Usuario', 'email': 'nuevo@test.com',
                                            'telefono': '809-555-0000', 'password': 'Clave12345',
                                            'password2': 'Clave12345', 'rol': 'cliente'})
        nuevo = Usuario.query.filter_by(email='nuevo@test.com').one()
        assert nuevo.patrocinador_id == ana.id and nuevo.plantilla_ref == 'i3'

    def test_codigo_raro_no_rompe(self, client):
        r = client.get('/r/<script>/x y')
        assert r.status_code in (302, 404)

    def test_textos_del_kit_usan_el_corto(self, client, app):
        ana, codigo = self._ana()
        promo.sembrar()
        db.session.commit()
        login(client, ana)
        html = client.get('/referidos/kit').get_data(as_text=True)
        assert f'/r/{codigo}' in html and 'CORTO' in html and 'pégalo en el mensaje' in html
        assert '/auth/registro?ref=' not in html
