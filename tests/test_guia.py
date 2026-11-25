"""Página pública /como-funciona (guía para quien llega por anuncios o pide información)."""
from extensions import db
from models import Configuracion, Usuario
from services import referidos as svc
from tests.conftest import crear_usuario, login


def _activar_red(niveles='10,5,3', promocion='10', meta='0'):
    for clave, valor in (('referidos_activo', '1'), ('referidos_niveles', niveles),
                         ('referidos_promocion', promocion), ('referidos_meta', meta)):
        fila = Configuracion.query.filter_by(clave=clave).first()
        if fila:
            fila.valor = valor
        else:
            db.session.add(Configuracion(clave=clave, valor=valor))
    db.session.commit()


class TestGuia:

    def test_publica_y_con_todas_las_secciones(self, client):
        html = client.get('/como-funciona').get_data(as_text=True)
        for texto in ('Qué es', 'Regístrate', 'Cómo usarlo', 'Comparte', 'Preguntas',
                      'Soy Cliente', 'Soy Proveedor', 'Soy Profesional', 'Kit de promoción'):
            assert texto in html, texto

    def test_sin_programa_activo_no_promete_ganancias(self, client):
        html = client.get('/como-funciona').get_data(as_text=True)
        assert 'id="ganar"' not in html and 'Gana con' not in html

    def test_con_programa_activo_muestra_niveles_y_ejemplo(self, client):
        _activar_red()
        html = client.get('/como-funciona').get_data(as_text=True)
        assert 'id="ganar"' in html and 'Nivel 3' in html and 'Nivel 4' not in html
        # Comisión de BuscatodoRD 15 % de RD$10,000 = RD$1,500 → 10 % = 150, 5 % = 75, 3 % = 45
        assert 'RD$1,500' in html and 'RD$150' in html and 'RD$75' in html and 'RD$45' in html
        assert 'Mantente activo' not in html                    # sin meta mensual no se menciona

    def test_meta_mensual_aparece_si_existe(self, client):
        _activar_red(meta='1000')
        assert 'RD$1,000' in client.get('/como-funciona').get_data(as_text=True)

    def test_socio_ve_la_guia_con_su_enlace(self, client):
        ana = crear_usuario('ana@test.com')
        login(client, ana)
        html = client.get('/como-funciona').get_data(as_text=True)
        assert f'/como-funciona?ref={svc.asegurar_codigo(ana)}' in html

    def test_quien_entra_por_la_guia_queda_en_la_red(self, client):
        ana = crear_usuario('ana@test.com')
        codigo = svc.asegurar_codigo(ana)
        db.session.commit()
        client.get(f'/como-funciona?ref={codigo}')
        client.post('/auth/registro', data={'nombre': 'Nuevo Usuario', 'email': 'nuevo@test.com',
                                            'telefono': '809-555-0000', 'password': 'Clave12345',
                                            'password2': 'Clave12345', 'rol': 'cliente'})
        assert Usuario.query.filter_by(email='nuevo@test.com').one().patrocinador_id == ana.id

    def test_atajo_guia(self, client):
        r = client.get('/guia?ref=ABC')
        assert r.status_code == 301 and r.headers['Location'].endswith('/como-funciona?ref=ABC')

    def test_enlace_en_el_menu(self, client):
        assert '/como-funciona' in client.get('/').get_data(as_text=True)
