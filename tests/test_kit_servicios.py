"""Kit de promoción: material de Servicios (para clientes y para profesionales)."""
from extensions import db
from models import Configuracion, PromoPlantilla, Usuario
from services import promo, referidos as svc
from tests.conftest import crear_usuario, login


def _registro(client, email='nuevo@test.com', rol='cliente'):
    from models import Especialidad
    datos = {'nombre': 'Nuevo Usuario', 'email': email, 'telefono': '809-555-0000',
             'password': 'Clave12345', 'password2': 'Clave12345', 'rol': rol}
    if rol == 'profesional':
        datos['especialidades'] = [Especialidad.query.first().id]
    return client.post('/auth/registro', data=datos)


def _material(cat, tipo='imagen'):
    return PromoPlantilla.query.filter_by(categoria=cat, tipo=tipo).order_by(PromoPlantilla.id).first()


class TestSembrar:

    def test_instalacion_nueva_trae_servicios(self, app):
        promo.sembrar()
        db.session.commit()
        assert PromoPlantilla.query.count() == len(promo.FRASES_INICIALES) + len(promo.IMAGENES_INICIALES)
        assert _material('servicios') and _material('profesionales') and _material('profesionales', 'frase')
        promo.sembrar()
        db.session.commit()
        assert PromoPlantilla.query.count() == len(promo.FRASES_INICIALES) + len(promo.IMAGENES_INICIALES)

    def test_kit_existente_recibe_solo_lo_nuevo_una_vez(self, app):
        # Instalación de antes: solo el material original y sin la marca
        PromoPlantilla.query.delete()
        Configuracion.query.filter_by(clave=promo.MARCA_SERVICIOS).delete()
        for cat, texto in promo.FRASES_INICIALES[:promo.SERVICIOS_DESDE]:
            db.session.add(PromoPlantilla(tipo='frase', categoria=cat, texto=texto))
        db.session.commit()
        promo.sembrar()
        db.session.commit()
        nuevas = (len(promo.FRASES_INICIALES) - promo.SERVICIOS_DESDE
                  + len(promo.IMAGENES_INICIALES) - promo.IMAGENES_SERVICIOS_DESDE)
        assert PromoPlantilla.query.count() == promo.SERVICIOS_DESDE + nuevas
        assert not PromoPlantilla.query.filter_by(categoria='ganancias', tipo='imagen').first()
        # Si el admin borra el material de Servicios, no vuelve a aparecer
        PromoPlantilla.query.filter(PromoPlantilla.categoria.in_(['servicios', 'profesionales'])).delete()
        db.session.commit()
        promo.sembrar()
        db.session.commit()
        assert PromoPlantilla.query.count() == promo.SERVICIOS_DESDE
        assert Configuracion.query.filter_by(clave=promo.MARCA_SERVICIOS).count() == 1

    def test_kit_vaciado_con_marca_se_vuelve_a_llenar(self, app):
        promo.sembrar()
        db.session.commit()
        PromoPlantilla.query.delete()
        db.session.commit()
        promo.sembrar()
        db.session.commit()
        assert PromoPlantilla.query.count() == len(promo.FRASES_INICIALES) + len(promo.IMAGENES_INICIALES)

    def test_textos_caben_en_la_base(self):
        for _, titulo, sub, emoji, *_ in promo.IMAGENES_INICIALES:
            assert len(titulo) <= 80 and len(sub) <= 120 and len(emoji) <= 10
        for _, texto in promo.FRASES_INICIALES:
            assert '{link}' in texto


class TestDestino:

    def _ana(self):
        ana = crear_usuario('ana@test.com', nombre='Ana Alfa')
        codigo = svc.asegurar_codigo(ana)
        promo.sembrar()
        db.session.commit()
        return ana, codigo

    def test_material_de_profesionales_abre_soy_profesional(self, client):
        ana, codigo = self._ana()
        m = _material('profesionales')
        r = client.get(f'/r/{codigo}/{m.ref}')
        assert 'rol=profesional' in r.headers['Location'] and f'p={m.ref}' in r.headers['Location']
        client.get(r.headers['Location'])
        r = _registro(client, rol='profesional')
        assert r.headers['Location'].endswith('/servicios/profesional/registro')
        nuevo = Usuario.query.filter_by(email='nuevo@test.com').one()
        assert nuevo.patrocinador_id == ana.id and nuevo.plantilla_ref == m.ref

    def test_material_de_servicios_lleva_a_pedir_un_servicio(self, client):
        _, codigo = self._ana()
        m = _material('servicios', 'frase')
        r = client.get(f'/r/{codigo}/{m.ref}')
        assert 'rol=' not in r.headers['Location']
        client.get(r.headers['Location'])
        r = _registro(client)
        assert r.headers['Location'].endswith('/servicios/solicitar')

    def test_otro_material_sigue_igual(self, client):
        _, codigo = self._ana()
        m = _material('buscar')
        client.get(f'/r/{codigo}/{m.ref}', follow_redirects=True)
        assert _registro(client).headers['Location'].endswith('/solicitudes/nueva')

    def test_categoria_de_ref_rara(self, app):
        assert promo.categoria_de('i99999') is None
        assert promo.categoria_de('<x>') is None
        assert promo.categoria_de(None) is None


class TestKit:

    def test_kit_agrupa_por_tema(self, client):
        ana = crear_usuario('ana@test.com')
        promo.sembrar()
        db.session.commit()
        login(client, ana)
        html = client.get('/referidos/kit').get_data(as_text=True)
        assert promo.CATEGORIAS['servicios'] in html and promo.CATEGORIAS['profesionales'] in html
        assert 'Más clientes para tu oficio' in html and 'dibujarVentajas' in html
        n = len(promo.IMAGENES_INICIALES)
        assert all(f'data-idx="{i}"' in html for i in range(n))
