"""Menú principal: secciones del admin agrupadas en desplegables y menú de la cuenta."""
from tests.conftest import crear_usuario, login


def test_admin_agrupado(client, admin_user):
    login(client, admin_user)
    html = client.get('/admin/servicios/profesionales').get_data(as_text=True)
    for txt in ('Operación', 'Servicios', 'Usuarios', 'Sistema', 'Profesionales', 'Kit de promoción',
                'Configuración', 'Cerrar sesión', 'Verificación en dos pasos'):
        assert txt in html, txt
    menu = html.split('<div class="nav-links">')[1].split('class="campanita"')[0]
    assert menu.count('<details class="nav-drop') == 5                     # 4 secciones + la cuenta
    assert 'class="activo"' in menu                                        # la página actual queda marcada


def test_cliente_tiene_menu_de_cuenta(client):
    login(client, crear_usuario('ana@test.com'))
    html = client.get('/').get_data(as_text=True)
    menu = html.split('<div class="nav-links">')[1].split('</nav>')[0]
    for txt in ('Mis pagos', 'Mis envíos', 'Mi red de referidos', 'Cambiar contraseña', 'Cerrar sesión'):
        assert txt in menu, txt
