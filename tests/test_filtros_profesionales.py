"""Admin → Profesionales: filtros por estado, provincia, ciudad, profesión, documentos y texto; orden y páginas."""
from extensions import db
from models import Especialidad, Profesional, Provincia
from services import servicios as svc
from tests.conftest import crear_usuario, login


def _prof(nombre, esp, prov, ciudad=None, estado='pendiente'):
    u = crear_usuario(f'{nombre.split()[0].lower()}@test.com', nombre=nombre)
    p = Profesional(usuario_id=u.id, especialidades=[esp], provincias=[prov], ciudad=ciudad, estado=estado)
    db.session.add(p)
    db.session.commit()
    return p


def _nombres(html, *nombres):
    return [n for n in nombres if n in html]


class TestFiltros:

    def _datos(self):
        esps = Especialidad.query.order_by(Especialidad.orden).all()
        provs = Provincia.query.order_by(Provincia.id).all()
        a = _prof('Ana Electricista', esps[0], provs[0], 'Santiago', 'verificado')
        b = _prof('Beto Plomero', esps[1], provs[1], 'Higüey')
        c = _prof('Carla Electricista', esps[0], provs[1], 'Higüey')
        return esps, provs, (a, b, c)

    def _get(self, client, admin_user, **params):
        login(client, admin_user)
        return client.get('/admin/servicios/profesionales', query_string=params).get_data(as_text=True)

    def test_por_profesion(self, client, admin_user):
        esps, _, _ = self._datos()
        html = self._get(client, admin_user, especialidad=esps[0].id)
        assert _nombres(html, 'Ana Electricista', 'Beto Plomero', 'Carla Electricista') == ['Ana Electricista', 'Carla Electricista']

    def test_por_provincia_y_ciudad(self, client, admin_user):
        _, provs, _ = self._datos()
        assert 'Ana Electricista' not in self._get(client, admin_user, provincia=provs[1].id)
        html = self._get(client, admin_user, ciudad='higüey')
        assert _nombres(html, 'Ana Electricista', 'Beto Plomero', 'Carla Electricista') == ['Beto Plomero', 'Carla Electricista']

    def test_combinados_y_estado(self, client, admin_user):
        esps, provs, _ = self._datos()
        html = self._get(client, admin_user, especialidad=esps[0].id, ciudad='Higüey')
        assert _nombres(html, 'Ana Electricista', 'Carla Electricista') == ['Carla Electricista']
        html = self._get(client, admin_user, estado='verificado')
        assert _nombres(html, 'Ana Electricista', 'Beto Plomero') == ['Ana Electricista']

    def test_texto_y_documentos(self, client, admin_user):
        self._datos()
        assert _nombres(self._get(client, admin_user, q='beto'), 'Ana Electricista', 'Beto Plomero') == ['Beto Plomero']
        html = self._get(client, admin_user, docs='faltan')
        assert 'Beto Plomero' in html and 'Faltan documentos' in html
        assert 'Beto Plomero' not in self._get(client, admin_user, docs='completos')

    def test_orden(self, client, admin_user):
        self._datos()
        html = self._get(client, admin_user, orden='nombre')
        assert html.index('Ana Electricista') < html.index('Beto Plomero') < html.index('Carla Electricista')
        html = self._get(client, admin_user, orden='ciudad')
        assert html.index('Beto Plomero') < html.index('Ana Electricista')       # Higüey antes que Santiago
        for orden in ('calificacion', 'trabajos', 'antiguos', 'raro'):
            assert 'Ana Electricista' in self._get(client, admin_user, orden=orden)

    def test_valores_raros_no_rompen(self, client, admin_user):
        self._datos()
        login(client, admin_user)
        r = client.get('/admin/servicios/profesionales?provincia=abc&especialidad=x&estado=<b>&page=99&ciudad=%25')
        assert r.status_code == 200

    def test_paginas(self, client, admin_user):
        esps, provs, _ = self._datos()
        for i in range(30):
            _prof(f'Extra{i:02d} Persona', esps[2], provs[0])
        html = self._get(client, admin_user)
        assert 'Página 1 de 2' in html and 'page=2' in html


class TestCiudad:

    def test_normaliza(self):
        assert svc.normalizar_ciudad('  santiago   DE los caballeros ') == 'Santiago de los Caballeros'
        assert svc.normalizar_ciudad('') == '' and svc.normalizar_ciudad(None) == ''

    def test_admin_la_corrige(self, client, admin_user):
        p = _prof('Ana Electricista', Especialidad.query.first(), Provincia.query.first())
        login(client, admin_user)
        client.post(f'/admin/servicios/profesionales/{p.id}/ciudad', data={'ciudad': 'la romana'})
        assert p.ciudad == 'La Romana'
        assert 'La Romana' in client.get(f'/admin/servicios/profesionales/{p.id}').get_data(as_text=True)

    def test_el_paso_2_la_pide(self, client):
        from tests.test_servicios import _registrar
        u = crear_usuario('pro@test.com')
        r = _registrar(client, u, ciudad='')
        assert r.status_code == 400 and 'ciudad o municipio' in r.get_data(as_text=True)
        assert _registrar(client, u, ciudad='san pedro de macorís').status_code == 302
        assert u.perfil_profesional.ciudad == 'San Pedro de Macorís'
