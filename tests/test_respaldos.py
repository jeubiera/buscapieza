import importlib.util
import os
from datetime import timedelta

import pytest

from extensions import db
from models import Configuracion, ahora_utc
from services import respaldos, avisos
from tests.conftest import login

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def script(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('respaldar_db', os.path.join(RAIZ, 'scripts', 'respaldar_db.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, 'RCLONE_CONF', str(tmp_path / 'rclone.conf'))
    monkeypatch.setattr(m, 'RAIZ', str(tmp_path))
    anotado = []
    monkeypatch.setattr(m, '_anotar', lambda ok, det: anotado.append((ok, det)))
    m.anotado = anotado
    return m


class TestSubida:

    def test_sin_configurar_no_falla(self, script, tmp_path):
        assert script.subir_a_la_nube(str(tmp_path / 'x.dump')) is True and script.anotado == []

    def test_sube_respaldo_fotos_y_poda(self, script, tmp_path, monkeypatch):
        (tmp_path / 'rclone.conf').write_text('x')
        (tmp_path / 'static' / 'uploads').mkdir(parents=True)
        llamadas = []
        monkeypatch.setattr(script, 'buscar_rclone', lambda: 'rclone.exe')
        def falso(rclone, *args, timeout=3600):
            llamadas.append(args)
            return 'gdrive:\nbuscatodord-nube:\n' if args[0] == 'listremotes' else ''
        monkeypatch.setattr(script, '_rclone', falso)
        assert script.subir_a_la_nube(str(tmp_path / 'b_1.dump')) is True
        assert [a[0] for a in llamadas] == ['listremotes', 'copy', 'copy', 'delete']
        assert llamadas[1][2] == 'buscatodord-nube:respaldos' and llamadas[2][2] == 'buscatodord-nube:fotos'
        assert llamadas[3][-1] == '60d'
        assert script.anotado == [(True, 'b_1.dump')]

    def test_remoto_inexistente_avisa(self, script, tmp_path, monkeypatch):
        (tmp_path / 'rclone.conf').write_text('x')
        monkeypatch.setattr(script, 'buscar_rclone', lambda: 'rclone.exe')
        monkeypatch.setattr(script, '_rclone', lambda r, *a, timeout=3600: 'gdrive:\n')
        assert script.subir_a_la_nube(str(tmp_path / 'b.dump')) is False
        assert script.anotado[0][0] is False and 'buscatodord-nube' in script.anotado[0][1]

    def test_sin_rclone_avisa(self, script, tmp_path, monkeypatch):
        (tmp_path / 'rclone.conf').write_text('x')
        monkeypatch.setattr(script, 'buscar_rclone', lambda: None)
        assert script.subir_a_la_nube(str(tmp_path / 'b.dump')) is False
        assert 'rclone.exe' in script.anotado[0][1]


class TestEstadoYPanel:

    def _conf(self, app, monkeypatch, existe=True):
        monkeypatch.setattr(respaldos, 'nube_configurada', lambda: existe)

    def test_atrasada(self, app, monkeypatch):
        self._conf(app, monkeypatch)
        assert respaldos.atrasada()                                  # configurada y nunca subió
        db.session.add(Configuracion(clave='respaldo_nube_ok', valor=f'{ahora_utc():%Y-%m-%d %H:%M}|b.dump'))
        db.session.commit()
        assert not respaldos.atrasada()
        fila = Configuracion.query.filter_by(clave='respaldo_nube_ok').one()
        fila.valor = f'{ahora_utc() - timedelta(hours=50):%Y-%m-%d %H:%M}|b.dump'
        db.session.commit()
        assert respaldos.atrasada()
        assert any('Google Drive atrasada' in f[1] for f in avisos.pendientes(confirmar=False))

    def test_no_configurada_no_molesta(self, app, monkeypatch):
        self._conf(app, monkeypatch, existe=False)
        assert not respaldos.atrasada()
        assert not any('Google Drive' in f[1] for f in avisos.pendientes(confirmar=False))

    def test_panel(self, client, app, admin_user, monkeypatch):
        login(client, admin_user)
        self._conf(app, monkeypatch, existe=False)
        assert 'No configurado' in client.get('/admin/configuracion').get_data(as_text=True)
        self._conf(app, monkeypatch)
        db.session.add(Configuracion(clave='respaldo_nube_error', valor=f'{ahora_utc():%Y-%m-%d %H:%M}|token expirado'))
        db.session.commit()
        html = client.get('/admin/configuracion').get_data(as_text=True)
        assert 'falló' in html and 'token expirado' in html
