"""Registro como Profesional desde la página de registro (tercera opción junto a Cliente y Proveedor)."""
from models import Usuario
from tests.conftest import crear_usuario, login, PASSWORD


def _datos(**extra):
    d = {'nombre': 'Pedro Plomero', 'email': 'pedro@test.com', 'telefono': '809-555-3333',
         'password': 'Clave12345', 'password2': 'Clave12345', 'rol': 'profesional'}
    d.update(extra)
    return d


class TestRegistroProfesional:

    def test_tres_opciones_en_el_registro(self, client):
        html = client.get('/auth/registro?rol=profesional').get_data(as_text=True)
        assert 'Soy Cliente' in html and 'Soy Proveedor' in html and 'Soy Profesional' in html
        assert '/auth/login?next=/servicios/profesional/registro' in html     # "Inicia sesión" vuelve al perfil

    def test_crea_cuenta_y_lleva_al_perfil(self, client):
        r = client.post('/auth/registro', data=_datos())
        assert r.status_code == 302 and r.headers['Location'].endswith('/servicios/profesional/registro')
        u = Usuario.query.filter_by(email='pedro@test.com').one()
        assert u.rol == 'cliente' and u.perfil_profesional is None      # cuenta normal; el perfil viene después
        assert client.get('/servicios/profesional/registro').status_code == 200

    def test_sin_cuenta_el_boton_lleva_al_registro(self, client):
        r = client.get('/servicios/profesional/registro')
        assert r.status_code == 302 and '/auth/registro?rol=profesional' in r.headers['Location']
        assert 'auth/registro?rol=profesional' in client.get('/servicios/').get_data(as_text=True)

    def test_error_conserva_la_opcion(self, client):
        r = client.post('/auth/registro', data=_datos(password2='otra'))
        assert r.status_code == 400 and 'value="cliente"' not in r.get_data(as_text=True).split('id="rolHidden"')[1][:40]

    def test_no_se_puede_crear_admin(self, client):
        client.post('/auth/registro', data=_datos(rol='admin'))
        assert not Usuario.query.filter_by(email='pedro@test.com').first()

    def test_al_iniciar_sesion_va_a_mis_trabajos(self, client):
        from tests.test_servicios import _registrar
        u = crear_usuario('pro@test.com')
        _registrar(client, u)
        client.get('/auth/logout')
        r = client.post('/auth/login', data={'email': 'pro@test.com', 'password': PASSWORD})
        assert r.headers['Location'].endswith('/servicios/profesional')
