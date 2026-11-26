"""Registro como Profesional desde la página de registro (tercera opción junto a Cliente y Proveedor)."""
from models import Especialidad, Usuario, AvisoAdmin, Provincia
from tests.conftest import crear_usuario, login, PASSWORD


def _plomeria():
    return Especialidad.query.order_by(Especialidad.orden).first()


def _datos(**extra):
    d = {'nombre': 'Pedro Plomero', 'email': 'pedro@test.com', 'telefono': '809-555-3333',
         'password': 'Clave12345', 'password2': 'Clave12345', 'rol': 'profesional',
         'especialidades': [_plomeria().id]}
    d.update(extra)
    return d


class TestRegistroProfesional:

    def test_tres_opciones_en_el_registro(self, client):
        html = client.get('/auth/registro?rol=profesional').get_data(as_text=True)
        assert 'Soy Cliente' in html and 'Soy Proveedor' in html and 'Soy Profesional' in html
        assert '/auth/login?next=/servicios/profesional/registro' in html     # "Inicia sesión" vuelve al perfil

    def test_crea_cuenta_y_perfil_pendiente(self, client):
        prov = Provincia.query.first()
        r = client.post('/auth/registro', data=_datos(provincia_id=prov.id if prov else ''))
        assert r.status_code == 302 and r.headers['Location'].endswith('/servicios/profesional/registro')
        u = Usuario.query.filter_by(email='pedro@test.com').one()
        perfil = u.perfil_profesional
        assert u.rol == 'cliente' and perfil and perfil.estado == 'pendiente'   # ya sale en Pendientes del admin
        assert [e.id for e in perfil.especialidades] == [_plomeria().id] and not perfil.documentos_completos
        if prov:
            assert perfil.provincias == [prov]
        assert AvisoAdmin.query.filter(AvisoAdmin.titulo.contains('faltan documentos')).count() == 1
        # El paso 2 (documentos) sigue abierto y el panel le recuerda que falta
        assert client.get('/servicios/profesional/registro').status_code == 200
        assert 'Completar registro' in client.get('/servicios/profesional').get_data(as_text=True)

    def test_pide_la_profesion(self, client):
        html = client.get('/auth/registro?rol=profesional').get_data(as_text=True)
        assert 'profesión u oficio' in html and f'value="{_plomeria().id}"' in html
        r = client.post('/auth/registro', data=_datos(especialidades=[]))
        assert r.status_code == 400 and 'Elige tu profesión u oficio' in r.get_data(as_text=True)
        assert not Usuario.query.filter_by(email='pedro@test.com').first()

    def test_admin_lo_ve_en_pendientes(self, client, admin_user):
        client.post('/auth/registro', data=_datos())
        client.get('/auth/logout')
        login(client, admin_user)
        html = client.get('/admin/servicios/profesionales?estado=pendiente').get_data(as_text=True)
        assert 'Pedro Plomero' in html and 'Faltan documentos' in html
        pid = Usuario.query.filter_by(email='pedro@test.com').one().perfil_profesional.id
        html = client.get(f'/admin/servicios/profesionales/{pid}').get_data(as_text=True)
        assert 'Recordarle por WhatsApp' in html and 'wa.me/18095553333' in html

    def test_completa_documentos_despues(self, client):
        import io
        client.post('/auth/registro', data=_datos())
        u = Usuario.query.filter_by(email='pedro@test.com').one()
        from tests.test_servicios import PNG_1PX as png
        r = client.post('/servicios/profesional/registro', data={
            'especialidades': [_plomeria().id], 'provincias': [Provincia.query.first().id],
            'experiencia': '5', 'ciudad': 'higüey', 'descripcion': 'Plomero con cinco años de experiencia en casas.',
            'cedula': (io.BytesIO(png), 'cedula.png'), 'antecedentes': (io.BytesIO(png), 'ant.png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 302, r.get_data(as_text=True)[:500]
        assert u.perfil_profesional.documentos_completos and u.perfil_profesional.experiencia == 5
        assert client.get('/servicios/profesional/registro').status_code == 302     # ya no hace falta

    def test_cliente_normal_no_crea_perfil(self, client):
        client.post('/auth/registro', data=_datos(rol='cliente'))
        assert Usuario.query.filter_by(email='pedro@test.com').one().perfil_profesional is None

    def test_portada_tiene_las_tres_opciones(self, client):
        html = client.get('/').get_data(as_text=True)
        assert 'Regístrate como Cliente' in html and 'Soy Proveedor' in html and 'Soy Profesional' in html
        assert '/servicios/profesional/registro' in html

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


class TestNombreDelNegocio:

    def test_panel_proveedor_muestra_el_negocio(self, client):
        client.post('/auth/registro', data={'nombre': 'Alberto Ortiz', 'email': 'neg@test.com',
                                            'telefono': '809-555-4444', 'password': 'Clave12345',
                                            'password2': 'Clave12345', 'rol': 'proveedor',
                                            'empresa': 'Ortiz Studio'})
        html = client.get('/ofertas/mis-ofertas').get_data(as_text=True)
        assert 'Ortiz Studio' in html
