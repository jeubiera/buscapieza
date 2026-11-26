"""Admin → Clientes: botón "Es profesional" para quien se registró como cliente siendo profesional."""
from models import Especialidad, Usuario
from services import whatsapp_svc
from tests.conftest import crear_usuario, login


def _plomeria():
    return Especialidad.query.order_by(Especialidad.orden).first()


class TestClienteAProfesional:

    def test_boton_y_buscador(self, client, admin_user):
        crear_usuario('eli@test.com', nombre='Elizardo Martinez')
        crear_usuario('otra@test.com', nombre='Otra Persona')
        login(client, admin_user)
        html = client.get('/admin/clientes?q=elizardo').get_data(as_text=True)
        assert 'Elizardo Martinez' in html and 'Otra Persona' not in html and 'Es profesional' in html

    def test_crea_perfil_pendiente_y_avisa_por_whatsapp(self, client, admin_user, monkeypatch):
        enviados = []
        monkeypatch.setattr(whatsapp_svc, '_enviar', lambda n, t: enviados.append((n, t)) or True)
        eli = crear_usuario('eli@test.com', nombre='Elizardo Martinez', whatsapp='18095556666')
        login(client, admin_user)
        r = client.post(f'/admin/clientes/{eli.id}/profesional', data={'especialidades': [_plomeria().id]})
        perfil = eli.perfil_profesional
        assert r.status_code == 302 and r.headers['Location'].endswith(f'/admin/servicios/profesionales/{perfil.id}')
        assert perfil.estado == 'pendiente' and perfil.especialidades == [_plomeria()]
        assert eli.rol == 'cliente'
        assert enviados and enviados[-1][0] == '18095556666' and '/servicios/profesional/registro' in enviados[-1][1]
        html = client.get('/admin/clientes').get_data(as_text=True)
        assert f'/admin/servicios/profesionales/{perfil.id}' in html                 # ya sale como profesional

    def test_sin_oficio_no_hace_nada(self, client, admin_user):
        eli = crear_usuario('eli@test.com')
        login(client, admin_user)
        r = client.post(f'/admin/clientes/{eli.id}/profesional', data={}, follow_redirects=True)
        assert 'Elige la profesión u oficio' in r.get_data(as_text=True) and eli.perfil_profesional is None

    def test_no_se_duplica(self, client, admin_user):
        eli = crear_usuario('eli@test.com')
        login(client, admin_user)
        client.post(f'/admin/clientes/{eli.id}/profesional', data={'especialidades': [_plomeria().id]})
        r = client.post(f'/admin/clientes/{eli.id}/profesional', data={'especialidades': [_plomeria().id]},
                        follow_redirects=True)
        assert 'Ya tiene perfil' in r.get_data(as_text=True)

    def test_solo_admin(self, client):
        eli = crear_usuario('eli@test.com')
        login(client, crear_usuario('otro@test.com'))
        client.post(f'/admin/clientes/{eli.id}/profesional', data={'especialidades': [_plomeria().id]})
        assert Usuario.query.get(eli.id).perfil_profesional is None
