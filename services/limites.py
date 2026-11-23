"""
Límite de intentos (fuerza bruta en el login, altas masivas de cuentas).

En memoria del proceso: sirve porque el servidor es un solo proceso waitress (servidor.py).
Si algún día hay varios procesos, cada uno lleva su cuenta (el límite real se multiplica);
en ese caso conviene moverlo a Redis.
"""
import threading
import time
from collections import defaultdict, deque

_lock = threading.Lock()
_eventos = defaultdict(deque)        # clave -> marcas de tiempo (monotonic)


def _limpiar(cola, ventana, ahora):
    while cola and ahora - cola[0] > ventana:
        cola.popleft()


def bloqueado(clave: str, maximo: int, ventana: int) -> int:
    """Segundos que faltan para poder intentar de nuevo (0 = puede intentar)."""
    ahora = time.monotonic()
    with _lock:
        cola = _eventos.get(clave)
        if not cola:
            return 0
        _limpiar(cola, ventana, ahora)
        if len(cola) < maximo:
            return 0
        return max(1, int(ventana - (ahora - cola[0])))


def registrar(clave: str, ventana: int):
    ahora = time.monotonic()
    with _lock:
        cola = _eventos[clave]
        _limpiar(cola, ventana, ahora)
        cola.append(ahora)
        if len(_eventos) > 50000:      # que un ataque con miles de claves no se coma la memoria
            for k in [k for k, c in _eventos.items() if not c or ahora - c[-1] > ventana]:
                del _eventos[k]


def olvidar(clave: str):
    with _lock:
        _eventos.pop(clave, None)


def reiniciar():
    """Para tests."""
    with _lock:
        _eventos.clear()


def en_minutos(segundos: int) -> str:
    minutos = max(1, round(segundos / 60))
    return f'{minutos} minuto{"s" if minutos != 1 else ""}'
